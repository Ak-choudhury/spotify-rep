/* ============================================================
   Quran Player — Service Worker v2
   - Caches app shell for full offline support
   - Serves downloaded audio/thumbnails from IndexedDB
   ============================================================ */

const SW_VERSION  = 'v2';
const CACHE_NAME  = 'quran-shell-v11';   /* bump on deploy so old cached JS/HTML is dropped */
const DB_NAME     = 'quran-offline';
const DB_VERSION  = 2;   /* keep in step with openQuranDB() in base.html and offline.js */
const STORE_AUDIO = 'audio';
const STORE_THUMBS= 'thumbs';
const STORE_META  = 'meta';

/* Pages and assets to cache for offline app shell */
const SHELL_URLS = [
  '/static/js/offline.js',
  '/static/img/placeholder.png',
  '/manifest.webmanifest',
  '/static/img/icon.svg',
  '/static/fonts/inter-var.woff2',
  '/static/fonts/amiri-quran.woff2',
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

/* ── Downloaded-track index (kept in memory so most requests skip the SW) ── */
let downloadedIds = null;          /* Set of track id strings, null until loaded */
let downloadedIdsP = null;
function loadDownloadedIds() {
  if (downloadedIds) return Promise.resolve(downloadedIds);
  if (!downloadedIdsP) {
    downloadedIdsP = openDB().then(db => new Promise(res => {
      const req = db.transaction(STORE_AUDIO, 'readonly').objectStore(STORE_AUDIO).getAllKeys();
      req.onsuccess = e => res(new Set((e.target.result || []).map(String)));
      req.onerror   = () => res(new Set());
    })).catch(() => new Set()).then(set => { downloadedIds = set; return set; });
  }
  return downloadedIdsP;
}
loadDownloadedIds();

/* Serve a stored blob, honouring Range requests so offline tracks can seek */
function blobResponse(blob, type, range) {
  const size = blob.size;
  const m = range && /bytes=(\d*)-(\d*)/.exec(range);
  if (m && (m[1] || m[2])) {
    let start = m[1] ? parseInt(m[1], 10) : Math.max(0, size - parseInt(m[2], 10));
    let end   = (m[1] && m[2]) ? Math.min(parseInt(m[2], 10), size - 1) : size - 1;
    if (start >= size || start > end) {
      return new Response(null, { status: 416, headers: { 'Content-Range': 'bytes */' + size } });
    }
    return new Response(blob.slice(start, end + 1, type), {
      status: 206,
      headers: {
        'Content-Type': type, 'Accept-Ranges': 'bytes',
        'Content-Length': String(end - start + 1),
        'Content-Range': 'bytes ' + start + '-' + end + '/' + size,
        'X-Served-By': 'ServiceWorker'
      }
    });
  }
  return new Response(blob, {
    headers: { 'Content-Type': type, 'Accept-Ranges': 'bytes', 'Content-Length': String(size), 'X-Served-By': 'ServiceWorker' }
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

  /* Audio/thumbnail — only intercept tracks that are actually downloaded.
     Everything else goes straight to the network WITHOUT passing through the
     service worker: piping every streaming/range request through the SW made
     normal playback stutter. */
  if (isAudio || isThumb) {
    const trackId = (audioMatch || thumbMatch)[1];
    const store   = isAudio ? STORE_AUDIO : STORE_THUMBS;
    if (downloadedIds && !downloadedIds.has(trackId)) return;   /* fast path: native network */

    event.respondWith(
      loadDownloadedIds().then(ids => {
        if (!ids.has(trackId)) return fetch(event.request);
        return openDB().then(db => dbGet(db, store, trackId)).then(blob => {
          if (!blob) return fetch(event.request);
          return blobResponse(blob, isAudio ? 'audio/mpeg' : 'image/jpeg', event.request.headers.get('range'));
        });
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

      if (downloadedIds) downloadedIds.add(String(trackId));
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
      if (downloadedIds) downloadedIds.delete(String(trackId));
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
