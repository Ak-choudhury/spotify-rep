/* ============================================================
   Quran Player — Service Worker
   Handles offline audio + thumbnail caching via IndexedDB
   ============================================================ */

const SW_VERSION = 'v1';
const DB_NAME    = 'quran-offline';
const DB_VERSION = 1;
const STORE_AUDIO  = 'audio';
const STORE_THUMBS = 'thumbs';
const STORE_META   = 'meta';

/* ── Open IndexedDB ── */
function openDB() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = e => {
      const db = e.target.result;
      if (!db.objectStoreNames.contains(STORE_AUDIO))  db.createObjectStore(STORE_AUDIO);
      if (!db.objectStoreNames.contains(STORE_THUMBS)) db.createObjectStore(STORE_THUMBS);
      if (!db.objectStoreNames.contains(STORE_META))   db.createObjectStore(STORE_META);
    };
    req.onsuccess = e => resolve(e.target.result);
    req.onerror   = e => reject(e.target.error);
  });
}

function dbGet(db, store, key) {
  return new Promise((resolve, reject) => {
    const tx  = db.transaction(store, 'readonly');
    const req = tx.objectStore(store).get(key);
    req.onsuccess = e => resolve(e.target.result);
    req.onerror   = e => reject(e.target.error);
  });
}

/* ── Intercept fetch ── */
self.addEventListener('fetch', event => {
  const url = event.request.url;

  // Only intercept stream and thumbnail requests
  const isAudio = url.includes('/stream/audio/') || url.includes('/stream/stream/');
  const isThumb = url.includes('/stream/thumbnail/');

  if (!isAudio && !isThumb) return;

  // Extract track ID from URL
  const parts   = url.split('/');
  const trackId = parts[parts.length - 1].split('?')[0];
  const store   = isAudio ? STORE_AUDIO : STORE_THUMBS;

  event.respondWith(
    openDB().then(db => dbGet(db, store, trackId)).then(blob => {
      if (blob) {
        // Serve from IndexedDB
        return new Response(blob, {
          headers: {
            'Content-Type': isAudio ? 'audio/mpeg' : 'image/jpeg',
            'Content-Length': blob.size,
            'X-Served-By': 'ServiceWorker'
          }
        });
      }
      // Not cached — fetch from network
      return fetch(event.request);
    }).catch(() => fetch(event.request))
  );
});

/* ── Message handler (download commands from page) ── */
self.addEventListener('message', async event => {
  const { type, trackId, audioUrl, thumbUrl } = event.data;

  if (type === 'DOWNLOAD_TRACK') {
    try {
      const db = await openDB();

      // Fetch audio with progress reporting
      const audioRes = await fetch(audioUrl);
      const total    = parseInt(audioRes.headers.get('Content-Length') || '0');
      const reader   = audioRes.body.getReader();
      const chunks   = [];
      let received   = 0;

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        chunks.push(value);
        received += value.length;
        const pct = total ? Math.round((received / total) * 100) : 0;
        event.source.postMessage({ type: 'DOWNLOAD_PROGRESS', trackId, pct, received, total });
      }

      const audioBlob = new Blob(chunks, { type: 'audio/mpeg' });

      // Fetch thumbnail
      let thumbBlob = null;
      try {
        const thumbRes = await fetch(thumbUrl);
        thumbBlob = await thumbRes.blob();
      } catch(e) {}

      // Store in IndexedDB
      await new Promise((res, rej) => {
        const tx = db.transaction([STORE_AUDIO, STORE_THUMBS, STORE_META], 'readwrite');
        tx.objectStore(STORE_AUDIO).put(audioBlob, String(trackId));
        if (thumbBlob) tx.objectStore(STORE_THUMBS).put(thumbBlob, String(trackId));
        tx.oncomplete = res;
        tx.onerror    = rej;
      });

      event.source.postMessage({ type: 'DOWNLOAD_COMPLETE', trackId });

    } catch(err) {
      event.source.postMessage({ type: 'DOWNLOAD_ERROR', trackId, error: err.message });
    }
  }

  if (type === 'DELETE_TRACK') {
    try {
      const db = await openDB();
      await new Promise((res, rej) => {
        const tx = db.transaction([STORE_AUDIO, STORE_THUMBS], 'readwrite');
        tx.objectStore(STORE_AUDIO).delete(String(trackId));
        tx.objectStore(STORE_THUMBS).delete(String(trackId));
        tx.oncomplete = res;
        tx.onerror    = rej;
      });
      event.source.postMessage({ type: 'DELETE_COMPLETE', trackId });
    } catch(err) {
      event.source.postMessage({ type: 'DELETE_ERROR', trackId });
    }
  }

  if (type === 'GET_DOWNLOADED') {
    try {
      const db   = await openDB();
      const keys = await new Promise((res, rej) => {
        const tx  = db.transaction(STORE_AUDIO, 'readonly');
        const req = tx.objectStore(STORE_AUDIO).getAllKeys();
        req.onsuccess = e => res(e.target.result);
        req.onerror   = e => rej(e.target.error);
      });
      event.source.postMessage({ type: 'DOWNLOADED_LIST', keys });
    } catch(err) {
      event.source.postMessage({ type: 'DOWNLOADED_LIST', keys: [] });
    }
  }
});

self.addEventListener('install',  () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
