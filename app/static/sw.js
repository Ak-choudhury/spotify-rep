/* ============================================================
   Quran Player — Service Worker v2
   - Caches app shell for full offline support
   - Serves downloaded audio/thumbnails from IndexedDB
   ============================================================ */

const SW_VERSION  = 'v2';
const CACHE_NAME  = 'quran-shell-v3';   /* bump on deploy so old cached JS/HTML is dropped */
const DB_NAME     = 'quran-offline';
const DB_VERSION  = 2;   /* keep in step with openQuranDB() in base.html and offline.js */
const STORE_AUDIO = 'audio';
const STORE_THUMBS= 'thumbs';
const STORE_META  = 'meta';

/* Pages and assets to cache for offline app shell */
const SHELL_URLS = [
  '/static/js/offline.js',
  '/static/img/placeholder.png',
  '/static/manifest.json',
];

/* ── IndexedDB helpers ── */
function openDB() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = e => {
      const db = e.target.result;
      if (!db.objectStoreNames.contains(STORE_AUDIO))  db.createObjectStore(STORE_AUDIO);
      if (!db.objectStoreNames.contains(STORE_THUMBS)) db.createObjectStore(STORE_THUMBS);
      if (!db.objectStoreNames.contains(STORE_META))   db.createObjectStore(STORE_META);
    };
    req.onsuccess = e => {
      const db = e.target.result;
      db.onversionchange = () => db.close();
      resolve(db);
    };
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

/* ── Install: cache app shell ── */
self.addEventListener('install', e => {
  e.waitUntil(
    caches.open(CACHE_NAME).then(cache => {
      return Promise.allSettled(
        SHELL_URLS.map(url => cache.add(url).catch(err => console.warn('Cache miss:', url, err)))
      );
    }).then(() => self.skipWaiting())
  );
});

/* ── Activate: clean old caches ── */
self.addEventListener('activate', e => {
  e.waitUntil(
    caches.keys().then(keys =>
      Promise.all(keys.filter(k => k !== CACHE_NAME).map(k => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

/* ── Fetch: serve from IDB or cache or network ── */
self.addEventListener('fetch', event => {
  const url = event.request.url;
  if (event.request.method !== 'GET') return;
  const path = new URL(url).pathname;

  /* Real routes are /stream/<id> and /thumbnail/<id>; the old
     /stream/stream/<id> and /stream/thumbnail/<id> forms are still accepted. */
  const audioMatch = path.match(/^\/stream\/(?:stream\/|audio\/)?(\d+)$/);
  const thumbMatch = path.match(/^\/(?:stream\/)?thumbnail\/(\d+)$/);
  const isAudio = !!audioMatch;
  const isThumb = !!thumbMatch;

  /* Audio/thumbnail — check IndexedDB first */
  if (isAudio || isThumb) {
    const trackId = (audioMatch || thumbMatch)[1];
    const store   = isAudio ? STORE_AUDIO : STORE_THUMBS;

    event.respondWith(
      openDB().then(db => dbGet(db, store, trackId)).then(blob => {
        if (blob) {
          return new Response(blob, {
            headers: {
              'Content-Type': isAudio ? 'audio/mpeg' : 'image/jpeg',
              'Content-Length': blob.size,
              'X-Served-By': 'ServiceWorker'
            }
          });
        }
        return fetch(event.request);
      }).catch(() => fetch(event.request))
    );
    return;
  }

  /* HTML pages — network first, fall back to cache */
  if (event.request.mode === 'navigate' || event.request.headers.get('accept')?.includes('text/html')) {
    event.respondWith(
      fetch(event.request)
        .then(res => {
          const clone = res.clone();
          caches.open(CACHE_NAME).then(cache => cache.put(event.request, clone));
          return res;
        })
        .catch(() => caches.match(event.request).then(r => r || caches.match('/')))
    );
    return;
  }

  /* Static assets — serve cached copy instantly, refresh it in the background
     (stale-while-revalidate) so a deploy is picked up on the next visit */
  if (path.startsWith('/static/')) {
    event.respondWith(
      caches.open(CACHE_NAME).then(cache =>
        cache.match(event.request).then(cached => {
          const net = fetch(event.request).then(res => {
            if (res.ok) cache.put(event.request, res.clone());
            return res;
          });
          return cached || net;
        })
      )
    );
    return;
  }
});

/* ── Message handler ── */
self.addEventListener('message', async event => {
  const { type, trackId, audioUrl, thumbUrl } = event.data;

  if (type === 'DOWNLOAD_TRACK') {
    try {
      const db = await openDB();
      const audioRes = await fetch(audioUrl, { credentials: 'include' });
      if (!audioRes.ok) throw new Error('Audio fetch failed: HTTP ' + audioRes.status);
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
      let thumbBlob   = null;
      try {
        const tr = await fetch(thumbUrl, { credentials: 'include' });
        if (tr.ok) thumbBlob = await tr.blob();
      } catch(e) {}

      await new Promise((res, rej) => {
        const stores = ['audio', 'thumbs', 'meta'];
        const tx = db.transaction(stores, 'readwrite');
        tx.objectStore('audio').put(audioBlob, String(trackId));
        if (thumbBlob) tx.objectStore('thumbs').put(thumbBlob, String(trackId));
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
        const tx = db.transaction(['audio', 'thumbs'], 'readwrite');
        tx.objectStore('audio').delete(String(trackId));
        tx.objectStore('thumbs').delete(String(trackId));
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
        const tx  = db.transaction('audio', 'readonly');
        const req = tx.objectStore('audio').getAllKeys();
        req.onsuccess = e => res(e.target.result);
        req.onerror   = e => rej(e.target.error);
      });
      event.source.postMessage({ type: 'DOWNLOADED_LIST', keys });
    } catch(err) {
      event.source.postMessage({ type: 'DOWNLOADED_LIST', keys: [] });
    }
  }
});
