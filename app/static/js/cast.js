/* Play on TVs and speakers.
   - Google Cast (Chrome, Edge, the Android app): Chromecast, Google TV, Android/Google TVs,
     Google Home / Nest speakers and displays, many soundbars and Sony/Philips/TCL/Hisense TVs.
   - AirPlay (Safari on iPhone, iPad, Mac): Apple TV, HomePod and AirPlay TVs (Samsung, LG, Sony…).
   The TV fetches the recitation itself, so it gets a signed link from /api/cast/<id>.
   While casting, the player bar controls the TV. */
(function () {
  'use strict';
  var aud = document.getElementById('audio');
  if (!aud) return;

  var C = window.CAST = { active: false, video: false, available: false };
  var ctx = null, rp = null, rpc = null, media = null, lastTime = 0, wasPlaying = false;

  function buttons() { return document.querySelectorAll('.cast-btn'); }
  /* The button shows wherever casting can work (Chrome/Edge, Safari); it's dimmed until
     a TV or speaker is found on the network, so the feature is never invisible. */
  function showButtons(on) {
    C.available = on;
    buttons().forEach(function (b) {
      b.hidden = !C.supported;
      b.classList.toggle('none', !on);
      if (!C.active) b.title = on ? 'Play on TV or speaker' : 'No TVs or speakers found on your network';
    });
  }
  function markConnected(on) {
    buttons().forEach(function (b) {
      b.classList.toggle('on', on);
      b.title = on ? 'Playing on ' + deviceName() + ' — tap to stop' : 'Play on TV or speaker';
    });
    document.documentElement.classList.toggle('casting', on);
  }
  function deviceName() {
    try { return ctx.getCurrentSession().getCastDevice().friendlyName; } catch (e) { return 'TV'; }
  }
  function fmtT(s) {
    s = Math.max(0, Math.floor(s || 0));
    return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
  }
  function icons(paused) {
    var p = document.getElementById('ico-play'), q = document.getElementById('ico-pause');
    if (p && q) { p.style.display = paused ? '' : 'none'; q.style.display = paused ? 'none' : ''; }
  }

  /* ── Google Cast ─────────────────────────────────────────────── */
  function castLoad(trackId, startAt) {
    var s = ctx && ctx.getCurrentSession();
    if (!s || !trackId) return;
    fetch('/api/cast/' + trackId).then(function (r) {
      if (r.status === 401) { if (window.showGuestWall) showGuestWall('play'); throw new Error('guest'); }
      if (!r.ok) throw new Error(r.status);
      return r.json();
    }).then(function (d) {
      var mi = new chrome.cast.media.MediaInfo(d.url, d.type);
      mi.streamType = chrome.cast.media.StreamType.BUFFERED;
      var md = d.video ? new chrome.cast.media.GenericMediaMetadata() : new chrome.cast.media.MusicTrackMediaMetadata();
      md.title = d.title;
      if (d.video) md.subtitle = d.artist; else { md.artist = d.artist; md.albumName = d.site; }
      if (d.thumb) md.images = [new chrome.cast.Image(d.thumb)];
      mi.metadata = md;
      var req = new chrome.cast.media.LoadRequest(mi);
      req.autoplay = true;
      req.currentTime = startAt || 0;
      C.video = !!d.video;
      return s.loadMedia(req).then(function () {
        media = s.getMediaSession();
        if (media) media.addUpdateListener(function (alive) {
          if (!media) return;
          var finished = media.playerState === chrome.cast.media.PlayerState.IDLE &&
                         media.idleReason === chrome.cast.media.IdleReason.FINISHED;
          if (finished && !C.video) {
            media = null;
            if (window.repeatMode === 'one') castLoad(trackId, 0);
            else if (window.playNext) playNext();
          }
        });
      });
    }).catch(function (e) {
      if (String(e && e.message) !== 'guest' && window.showToast) showToast("Couldn't play that on the TV", 'err');
    });
  }

  function startCasting() {
    C.active = true;
    markConnected(true);
    var modal = document.getElementById('vlib-modal'), v = document.getElementById('vlib-video');
    if (modal && modal.classList.contains('on') && v && window.vlibVideos) {
      var cur = vlibVideos[window.vlibIdx] || {};
      var t = v.currentTime; v.pause();
      castLoad(cur.id, t);
      return;
    }
    var cur = window.currentTrack;
    if (cur && cur.id) {
      wasPlaying = !aud.paused;
      var t = aud.currentTime || 0;
      aud.muted = true; aud.pause();
      castLoad(cur.id, t);
    }
  }

  function stopCasting() {
    if (!C.active) return;
    C.active = false; media = null;
    markConnected(false);
    aud.muted = false;
    if (!C.video && aud.src) {
      try { aud.currentTime = lastTime; } catch (e) {}
      if (wasPlaying) aud.play().catch(function () {});
    }
    C.video = false;
  }

  function initCast() {
    ctx = cast.framework.CastContext.getInstance();
    ctx.setOptions({
      receiverApplicationId: chrome.cast.media.DEFAULT_MEDIA_RECEIVER_APP_ID,
      autoJoinPolicy: chrome.cast.AutoJoinPolicy.ORIGIN_SCOPED
    });
    var CS = cast.framework.CastState, SS = cast.framework.SessionState;
    ctx.addEventListener(cast.framework.CastContextEventType.CAST_STATE_CHANGED, function (e) {
      showButtons(e.castState !== CS.NO_DEVICES_AVAILABLE);
    });
    ctx.addEventListener(cast.framework.CastContextEventType.SESSION_STATE_CHANGED, function (e) {
      if (e.sessionState === SS.SESSION_STARTED) startCasting();
      else if (e.sessionState === SS.SESSION_RESUMED) { C.active = true; markConnected(true); aud.muted = true; aud.pause(); }
      else if (e.sessionState === SS.SESSION_ENDED) stopCasting();
    });
    showButtons(ctx.getCastState() !== CS.NO_DEVICES_AVAILABLE);

    rp = new cast.framework.RemotePlayer();
    rpc = new cast.framework.RemotePlayerController(rp);
    var ET = cast.framework.RemotePlayerEventType;
    rpc.addEventListener(ET.CURRENT_TIME_CHANGED, function () {
      if (!C.active || C.video) return;
      lastTime = rp.currentTime;
      var d = rp.duration || 0;
      var seek = document.getElementById('player-seek');
      if (seek && d) seek.value = (rp.currentTime / d) * 100;
      var a = document.getElementById('time-cur'), b = document.getElementById('time-tot');
      if (a) a.textContent = fmtT(rp.currentTime);
      if (b && d) b.textContent = fmtT(d);
    });
    rpc.addEventListener(ET.IS_PAUSED_CHANGED, function () {
      if (C.active && !C.video) { icons(rp.isPaused); wasPlaying = !rp.isPaused; }
    });
  }

  /* Player controls drive the TV while casting */
  function wrap(name, fn) {
    var orig = window[name];
    if (typeof orig !== 'function') return;
    window[name] = function () { return fn.call(this, orig, arguments); };
  }
  wrap('playTrack', function (orig, args) {
    var before = window.currentTrack;
    var r = orig.apply(this, args);
    if (C.active && ctx && window.currentTrack !== before) {   // unchanged = blocked (e.g. guest limit)
      aud.muted = true; aud.pause();
      var cur = window.currentTrack;
      if (cur && cur.id) castLoad(cur.id, 0);
    }
    return r;
  });
  wrap('togglePlay', function (orig, args) {
    if (C.active && rpc && !C.video) { rpc.playOrPause(); return; }
    return orig.apply(this, args);
  });
  wrap('playPrev', function (orig, args) {
    if (C.active && rp && !C.video && rp.currentTime > 3) { rp.currentTime = 0; rpc.seek(); return; }
    return orig.apply(this, args);
  });
  document.addEventListener('input', function (e) {
    if (!C.active || C.video || !rpc || e.target.id !== 'player-seek') return;
    e.stopImmediatePropagation();
    if (rp.duration) { rp.currentTime = (e.target.value / 100) * rp.duration; rpc.seek(); }
  }, true);
  /* A video opened while casting goes to the TV too (called by the video page) */
  window.castVideoHook = function (idx) {
    showButtons(C.available); markConnected(C.active);     // the video page's own button
    if (!C.active || !window.vlibVideos) return;
    var v = document.getElementById('vlib-video'); if (v) v.pause();
    castLoad((vlibVideos[idx] || {}).id, 0);
  };

  /* ── AirPlay (Safari) ────────────────────────────────────────── */
  var airplay = !!window.WebKitPlaybackTargetAvailabilityEvent;
  function airplayTarget() {
    var modal = document.getElementById('vlib-modal'), v = document.getElementById('vlib-video');
    return (modal && modal.classList.contains('on') && v) ? v : aud;
  }
  function watchAirplay(el) {
    if (!el || el._airplay) return;
    el._airplay = true;
    el.setAttribute('x-webkit-airplay', 'allow');
    el.addEventListener('webkitplaybacktargetavailabilitychanged', function (e) {
      if (e.availability === 'available') showButtons(true);
    });
    el.addEventListener('webkitcurrentplaybacktargetiswirelesschanged', function () {
      markConnected(!!el.webkitCurrentPlaybackTargetIsWireless);
    });
  }
  if (airplay) {
    watchAirplay(aud);
    new MutationObserver(function () { watchAirplay(document.getElementById('vlib-video')); })
      .observe(document.body, { childList: true, subtree: true });
  }

  /* ── The button ──────────────────────────────────────────────── */
  window.castClick = function () {
    if (!C.available && !C.active) {
      if (window.showToast) showToast('No TVs or speakers found. Make sure the TV, Chromecast or speaker is on and on the same Wi-Fi as this device.');
      if (!ctx && !airplay) return;
    }
    if (ctx) {
      if (C.active) { ctx.endCurrentSession(true); return; }
      ctx.requestSession().catch(function () {});
      return;
    }
    if (airplay) {
      var el = airplayTarget();
      if (el.webkitShowPlaybackTargetPicker) el.webkitShowPlaybackTargetPicker();
    }
  };

  /* Load Google's Cast library only where it can work (Chromium browsers, not iPhone) */
  var chromium = /Chrome\/|Chromium\/|Edg\//.test(navigator.userAgent) && !/iPhone|iPad|iPod|SamsungBrowser/.test(navigator.userAgent);
  C.supported = chromium || airplay;
  showButtons(false);
  if (chromium) {
    window.__onGCastApiAvailable = function (ok) { if (ok) try { initCast(); } catch (e) {} };
    var s = document.createElement('script');
    s.src = 'https://www.gstatic.com/cv/js/sender/v1/cast_sender.js?loadCastFramework=1';
    s.async = true;
    document.head.appendChild(s);
  }
})();
