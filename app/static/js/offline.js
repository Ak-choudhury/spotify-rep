/* ============================================================
   Quran Player — Offline Manager (offline.js)
   Registers SW, manages downloads, drives offline playlist UI
   ============================================================ */

window.OfflineManager = (function() {

  let _sw = null;  // ServiceWorkerRegistration
  let _downloadedIds = new Set();
  let _pendingCallbacks = {};  // trackId -> { onProgress, onComplete, onError }

  /* ── IndexedDB meta store (track info for offline playlist) ── */
  const DB_NAME    = 'quran-offline';
  const DB_VERSION = 1;

  function openDB() {
    return new Promise((resolve, reject) => {
      const req = indexedDB.open(DB_NAME, DB_VERSION);
      req.onupgradeneeded = e => {
        const db = e.target.result;
        if (!db.objectStoreNames.contains('audio'))  db.createObjectStore('audio');
        if (!db.objectStoreNames.contains('thumbs')) db.createObjectStore('thumbs');
        if (!db.objectStoreNames.contains('meta'))   db.createObjectStore('meta');
      };
      req.onsuccess = e => resolve(e.target.result);
      req.onerror   = e => reject(e.target.error);
    });
  }

  async function saveMeta(trackId, meta) {
    const db = await openDB();
    return new Promise((res, rej) => {
      const tx  = db.transaction('meta', 'readwrite');
      tx.objectStore('meta').put(meta, String(trackId));
      tx.oncomplete = res;
      tx.onerror    = rej;
    });
  }

  async function getAllMeta() {
    const db = await openDB();
    return new Promise((res, rej) => {
      const tx      = db.transaction('meta', 'readonly');
      const store   = tx.objectStore('meta');
      const results = {};
      const req     = store.openCursor();
      req.onsuccess = e => {
        const cursor = e.target.result;
        if (cursor) { results[cursor.key] = cursor.value; cursor.continue(); }
        else res(results);
      };
      req.onerror = e => rej(e.target.error);
    });
  }

  async function deleteMeta(trackId) {
    const db = await openDB();
    return new Promise((res, rej) => {
      const tx = db.transaction('meta', 'readwrite');
      tx.objectStore('meta').delete(String(trackId));
      tx.oncomplete = res;
      tx.onerror    = rej;
    });
  }

  /* ── Register Service Worker ── */
  async function init() {
    if (!('serviceWorker' in navigator)) {
      console.warn('Service Workers not supported');
      return;
    }
    try {
      _sw = await navigator.serviceWorker.register('/sw.js', { scope: '/' });
      await navigator.serviceWorker.ready;
      console.log('SW registered');

      // Listen for SW messages
      navigator.serviceWorker.addEventListener('message', _handleSWMessage);

      // Load downloaded IDs
      await _refreshDownloadedList();
      _updateSidebarBadge();

    } catch(err) {
      console.error('SW registration failed:', err);
    }
  }

  function _getSW() {
    // controller is null on first load until SW activates
    return navigator.serviceWorker.controller || null;
  }

  function _handleSWMessage(event) {
    const { type, trackId, pct, received, total } = event.data;
    const cb = _pendingCallbacks[trackId];

    if (type === 'DOWNLOAD_PROGRESS' && cb?.onProgress) {
      cb.onProgress(pct, received, total);
    }
    if (type === 'DOWNLOAD_COMPLETE') {
      _downloadedIds.add(String(trackId));
      _updateSidebarBadge();
      if (cb?.onComplete) cb.onComplete();
      delete _pendingCallbacks[trackId];
    }
    if (type === 'DOWNLOAD_ERROR' && cb?.onError) {
      cb.onError(event.data.error);
      delete _pendingCallbacks[trackId];
    }
    if (type === 'DELETE_COMPLETE') {
      _downloadedIds.delete(String(trackId));
      _updateSidebarBadge();
    }
    if (type === 'DOWNLOADED_LIST') {
      _downloadedIds = new Set(event.data.keys.map(String));
      _updateSidebarBadge();
    }
  }

  async function _refreshDownloadedList() {
    const sw = _getSW();
    if (sw) sw.postMessage({ type: 'GET_DOWNLOADED' });
  }

  function _updateSidebarBadge() {
    const badge = document.getElementById('offline-badge');
    if (badge) {
      badge.textContent = _downloadedIds.size;
      badge.style.display = _downloadedIds.size > 0 ? 'inline-block' : 'none';
    }
  }

  /* ── Public: download a track ── */
  async function download(trackId, audioUrl, thumbUrl, meta, callbacks) {
    // Wait up to 3s for SW controller to become available
    let sw = _getSW();
    if (!sw) {
      await new Promise(res => setTimeout(res, 1500));
      sw = _getSW();
    }
    if (!sw) {
      // SW not yet controlling — fall back to blob preload in memory
      console.warn('SW not ready, falling back to in-memory preload');
      _fallbackPreload(trackId, audioUrl, thumbUrl, meta, callbacks);
      return;
    }

    _pendingCallbacks[trackId] = callbacks || {};

    // Save metadata immediately so offline playlist can show it
    saveMeta(trackId, { ...meta, downloadedAt: Date.now() });

    sw.postMessage({ type: 'DOWNLOAD_TRACK', trackId: String(trackId), audioUrl, thumbUrl });
  }

  /* ── Public: delete a downloaded track ── */
  function deleteTrack(trackId) {
    const sw = _getSW();
    if (sw) sw.postMessage({ type: 'DELETE_TRACK', trackId: String(trackId) });
    deleteMeta(trackId);
    _downloadedIds.delete(String(trackId));
    _updateSidebarBadge();
  }

  /* ── Public: is track downloaded? ── */
  function isDownloaded(trackId) {
    return _downloadedIds.has(String(trackId));
  }

  /* ── Public: get all downloaded track metadata ── */
  async function getDownloadedTracks() {
    return await getAllMeta();
  }

  /* Fallback: in-memory blob (used on first load before SW activates) */
  async function _fallbackPreload(trackId, audioUrl, thumbUrl, meta, callbacks) {
    try {
      const res    = await fetch(audioUrl);
      const total  = parseInt(res.headers.get('Content-Length') || '0');
      const reader = res.body.getReader();
      const chunks = [];
      let received = 0;
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        chunks.push(value);
        received += value.length;
        const pct = total ? Math.round((received / total) * 100) : 0;
        callbacks?.onProgress?.(pct, received, total);
      }
      // Store audio + thumbnail in IDB directly from page context
      const db = await openDB();
      const audioBlob = new Blob(chunks, { type: 'audio/mpeg' });

      // Fetch thumbnail
      let thumbBlob = null;
      try {
        const tr = await fetch(thumbUrl);
        if (tr.ok) thumbBlob = await tr.blob();
      } catch(e) {}

      await new Promise((res, rej) => {
        const stores = thumbBlob ? ['audio', 'thumbs', 'meta'] : ['audio', 'meta'];
        const tx = db.transaction(stores, 'readwrite');
        tx.objectStore('audio').put(audioBlob, String(trackId));
        if (thumbBlob) tx.objectStore('thumbs').put(thumbBlob, String(trackId));
        tx.objectStore('meta').put({ ...meta, downloadedAt: Date.now() }, String(trackId));
        tx.oncomplete = res; tx.onerror = rej;
      });
      _downloadedIds.add(String(trackId));
      _updateSidebarBadge();
      callbacks?.onComplete?.();
    } catch(err) {
      callbacks?.onError?.(err.message);
    }
  }

  return { init, download, deleteTrack, isDownloaded, getDownloadedTracks, refresh: _refreshDownloadedList };

})();

/* Auto-init when script loads */
document.addEventListener('DOMContentLoaded', () => OfflineManager.init());
