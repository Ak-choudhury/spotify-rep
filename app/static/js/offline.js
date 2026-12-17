/* ============================================================
   OfflineManager — client-side interface for offline audio
   Served at /static/js/offline.js (loaded by base.html head)

   Responsibilities:
   - Maintains a localStorage index of downloaded track metadata
     (name, artist) keyed by trackId string.
   - Coordinates with the Service Worker (sw.js) via postMessage
     to download / delete audio+thumb blobs into IndexedDB.
   - Exposes OfflineManager global used by offline_partial.html
     and playlist_partial.html.
   ============================================================ */

window.OfflineManager = (function() {
  var META_KEY = 'qp_offline_meta';

  /* ── localStorage helpers ── */
  function _getMeta() {
    try { return JSON.parse(localStorage.getItem(META_KEY) || '{}'); }
    catch(e) { return {}; }
  }
  function _saveMeta(m) {
    try { localStorage.setItem(META_KEY, JSON.stringify(m)); } catch(e) {}
  }

  /* ── Open IndexedDB (mirrors schema in sw.js) ── */
  function _openDB() {
    return new Promise(function(resolve, reject) {
      var req = indexedDB.open('quran-offline', 2);   /* keep in step with sw.js DB_VERSION */
      req.onupgradeneeded = function(e) {
        var db = e.target.result;
        if (!db.objectStoreNames.contains('audio'))  db.createObjectStore('audio');
        if (!db.objectStoreNames.contains('thumbs')) db.createObjectStore('thumbs');
        if (!db.objectStoreNames.contains('meta'))   db.createObjectStore('meta');
      };
      req.onsuccess = function(e) {
        var db = e.target.result;
        db.onversionchange = function() { db.close(); };
        resolve(db);
      };
      req.onerror   = function(e) { reject(e.target.error); };
    });
  }

  /* ── getDownloadedTracks() → Promise<{ trackId: {name, artist} }> ──
     Cross-references localStorage meta with what's actually stored in
     IndexedDB so stale entries are excluded.
  ── */
  function getDownloadedTracks() {
    var localMeta = _getMeta();
    return _openDB()
      .then(function(db) {
        return new Promise(function(resolve) {
          if (!db.objectStoreNames.contains('audio')) {
            db.close();
            resolve({});
            return;
          }
          var tx  = db.transaction('audio', 'readonly');
          var req = tx.objectStore('audio').getAllKeys();
          req.onsuccess = function(e) {
            var keys   = (e.target.result || []).map(String);
            var result = {};
            keys.forEach(function(k) {
              result[k] = localMeta[k] || { name: 'Track ' + k, artist: 'Unknown' };
            });
            /* Prune localStorage of entries no longer in IDB */
            var pruned = {};
            keys.forEach(function(k) { pruned[k] = localMeta[k] || result[k]; });
            _saveMeta(pruned);
            db.close();
            resolve(result);
          };
          req.onerror = function() {
            db.close();
            resolve(localMeta);
          };
        });
      })
      .catch(function() { return localMeta; });
  }

  /* ── isDownloaded(trackId) → bool (synchronous, uses localStorage) ── */
  function isDownloaded(trackId) {
    return String(trackId) in _getMeta();
  }

  /* ── download(trackId, audioUrl, thumbUrl, meta, callbacks) ──
     meta      = { name, artist }
     callbacks = { onProgress(pct, received, total), onComplete(), onError(msg) }
  ── */
  function download(trackId, audioUrl, thumbUrl, meta, callbacks) {
    callbacks = callbacks || {};

    if (!navigator.serviceWorker) {
      if (callbacks.onError) callbacks.onError('Service Worker not supported');
      return;
    }
    if (!navigator.serviceWorker.controller) {
      /* SW not yet controlling — try again shortly */
      setTimeout(function() { download(trackId, audioUrl, thumbUrl, meta, callbacks); }, 500);
      return;
    }

    /* Optimistically record meta so isDownloaded() returns true immediately */
    var m = _getMeta();
    m[String(trackId)] = { name: meta.name || '', artist: meta.artist || '' };
    _saveMeta(m);

    /* Listen for progress / completion from SW */
    var tid = String(trackId);
    function onMessage(e) {
      var d = e.data;
      if (!d || String(d.trackId) !== tid) return;

      if (d.type === 'DOWNLOAD_PROGRESS') {
        if (callbacks.onProgress) callbacks.onProgress(d.pct || 0, d.received || 0, d.total || 0);

      } else if (d.type === 'DOWNLOAD_COMPLETE') {
        navigator.serviceWorker.removeEventListener('message', onMessage);
        if (callbacks.onComplete) callbacks.onComplete();

      } else if (d.type === 'DOWNLOAD_ERROR') {
        navigator.serviceWorker.removeEventListener('message', onMessage);
        /* Revert optimistic meta entry on failure */
        var mx = _getMeta();
        delete mx[tid];
        _saveMeta(mx);
        if (callbacks.onError) callbacks.onError(d.error || 'Download failed');
      }
    }
    navigator.serviceWorker.addEventListener('message', onMessage);

    navigator.serviceWorker.controller.postMessage({
      type:     'DOWNLOAD_TRACK',
      trackId:  trackId,
      audioUrl: audioUrl,
      thumbUrl: thumbUrl
    });
  }

  /* ── deleteTrack(trackId) ── */
  function deleteTrack(trackId) {
    /* Remove from localStorage immediately */
    var m = _getMeta();
    delete m[String(trackId)];
    _saveMeta(m);

    /* Tell SW to remove blobs from IndexedDB */
    if (navigator.serviceWorker && navigator.serviceWorker.controller) {
      navigator.serviceWorker.controller.postMessage({
        type:    'DELETE_TRACK',
        trackId: trackId
      });
    } else {
      /* SW not ready: delete directly from IDB */
      _openDB().then(function(db) {
        var tx = db.transaction(['audio', 'thumbs'], 'readwrite');
        tx.objectStore('audio').delete(String(trackId));
        tx.objectStore('thumbs').delete(String(trackId));
        tx.oncomplete = function() { db.close(); };
      }).catch(function(){});
    }
  }

  /* Public API */
  return {
    getDownloadedTracks: getDownloadedTracks,
    isDownloaded:        isDownloaded,
    download:            download,
    deleteTrack:         deleteTrack
  };
})();
