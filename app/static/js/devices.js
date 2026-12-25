/* Devices: play on another device (your phones, computers, TV browsers, the app),
   pick a speaker on this computer (Bluetooth included), or cast to a TV.
   Other devices check in through your own server every few seconds. */
(function () {
  'use strict';
  var aud = document.getElementById('audio');
  if (!aud) return;
  var guest = !!window.IS_GUEST;

  /* ── This device ─────────────────────────────────────────────── */
  function store(k, v) { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) { return null; } }
  var myId = store('deviceId');
  if (!myId) {
    myId = 'd' + Math.random().toString(36).slice(2, 10) + Date.now().toString(36);
    store('deviceId', myId);
  }
  function kind() {
    var ua = navigator.userAgent;
    if (store('inAndroidApp') === '1') return 'app';
    if (/SmartTV|SMART-TV|Tizen|Web0S|webOS|BRAVIA|GoogleTV|Android TV|AFT[A-Z]/i.test(ua)) return 'tv';
    if (/iPad|Tablet/i.test(ua) || (/Android/i.test(ua) && !/Mobile/i.test(ua))) return 'tablet';
    if (/Mobi|iPhone|Android/i.test(ua)) return 'phone';
    return 'computer';
  }
  function autoName() {
    var ua = navigator.userAgent, k = kind();
    var b = /Edg\//.test(ua) ? 'Edge' : /OPR\//.test(ua) ? 'Opera' : /Firefox\//.test(ua) ? 'Firefox'
          : /SamsungBrowser/.test(ua) ? 'Samsung Internet' : /Chrome\//.test(ua) ? 'Chrome' : /Safari\//.test(ua) ? 'Safari' : 'Browser';
    if (k === 'app') return 'Android app';
    if (k === 'tv') return 'TV';
    if (/iPhone/.test(ua)) return 'iPhone';
    if (/iPad/.test(ua)) return 'iPad';
    if (/Android/.test(ua)) return k === 'tablet' ? 'Android tablet' : 'Android phone';
    var os = /Windows/.test(ua) ? 'Windows' : /Mac OS/.test(ua) ? 'Mac' : /CrOS/.test(ua) ? 'Chromebook' : /Linux/.test(ua) ? 'Linux' : '';
    return b + (os ? ' on ' + os : '');
  }
  function myName() { return store('deviceName') || autoName(); }
  window.renameDevice = function () {
    var n = window.prompt('Name this device (shown on your other devices):', myName());
    if (n && n.trim()) { store('deviceName', n.trim().slice(0, 60)); render(); beat(); }
  };

  function state() {
    var t = window.currentTrack || {};
    var C = window.CAST || {};
    return {
      track_id: t.id || null, title: t.name || '', artist: t.artist || '', thumb: t.thumbUrl || '',
      position: Math.round((aud.currentTime || 0) * 10) / 10, duration: aud.duration || 0,
      playing: C.active ? true : (!aud.paused && !!aud.src), volume: aud.volume
    };
  }

  /* ── Check in and run commands ───────────────────────────────── */
  var devices = [], beating = false;
  function beat() {
    if (guest || beating) return;
    beating = true;
    fetch('/api/connect/heartbeat', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ device_id: myId, name: myName(), kind: kind(), state: state() })
    }).then(function (r) { return r.ok ? r.json() : { commands: [] }; })
      .then(function (d) { (d.commands || []).forEach(run); })
      .catch(function () {})
      .finally(function () { beating = false; });
  }
  function loop() {
    beat();
    var busy = panelOpen || (!aud.paused) || document.visibilityState === 'visible';
    setTimeout(loop, busy ? 4000 : 15000);
  }

  function run(c) {
    var who = c.from ? ' (from ' + c.from + ')' : '';
    if (c.cmd === 'play') {
      var ids = (c.queue && c.queue.length) ? c.queue : [c.track_id];
      fetch('/api/connect/tracks?ids=' + ids.join(',')).then(function (r) { return r.json(); }).then(function (d) {
        var q = d.tracks || [];
        if (!q.length) return;
        var i = Math.max(0, Math.min(q.length - 1, q.findIndex(function (t) { return t.id === c.track_id; })));
        window.queue = q; window.qIdx = i;
        var t = q[i];
        playTrack(t.id, t.name, t.artist, t.audioUrl, t.thumbUrl);
        var pos = c.position || 0;
        if (pos > 1) aud.addEventListener('loadedmetadata', function once() {
          aud.removeEventListener('loadedmetadata', once);
          try { aud.currentTime = pos; } catch (e) {}
        });
        setTimeout(function () {
          if (aud.paused) tapToPlay(t.name + who);        // the browser blocked playing without a tap
        }, 1500);
        if (window.showToast) showToast('Playing ' + t.name + who);
      });
    } else if (c.cmd === 'pause' || c.cmd === 'stop' || c.cmd === 'resume') {
      if (window.CAST && CAST.active && window.togglePlay) togglePlay();      // the TV is playing it
      else if (c.cmd === 'resume') aud.play().catch(function () { tapToPlay((window.currentTrack || {}).name || 'recitation'); });
      else aud.pause();
    } else if (c.cmd === 'next' && window.playNext) { playNext(); }
    else if (c.cmd === 'prev' && window.playPrev) { playPrev(); }
    else if (c.cmd === 'seek') { try { aud.currentTime = c.position || 0; } catch (e) {} }
    setTimeout(beat, 400);
  }

  function tapToPlay(label) {
    var old = document.getElementById('tap-to-play');
    if (old) old.remove();
    var b = document.createElement('button');
    b.id = 'tap-to-play';
    b.className = 'tap-to-play';
    b.textContent = '▶ Tap to play ' + label;
    b.onclick = function () { aud.play().catch(function () {}); b.remove(); };
    document.body.appendChild(b);
    setTimeout(function () { if (b.parentNode) b.remove(); }, 60000);
  }

  function send(target, cmd, extra) {
    return fetch('/api/connect/command', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(Object.assign({ target: target, cmd: cmd, sender: myName() }, extra || {}))
    }).then(function (r) { return r.json().then(function (d) { if (!r.ok) throw new Error(d.error || r.status); return d; }); });
  }

  /* Move what's playing here to another device */
  function transfer(dev) {
    var t = window.currentTrack;
    if (!t || !t.id) { if (window.showToast) showToast('Play something first, then send it to ' + dev.name); return; }
    var q = (window.queue || []).map(function (x) { return x.id; }).filter(Boolean);
    send(dev.id, 'play', { track_id: t.id, position: aud.currentTime || 0, queue: q, index: window.qIdx || 0 })
      .then(function () {
        aud.pause();
        if (window.showToast) showToast('Now playing on ' + dev.name);
        closePanel();
      }).catch(function (e) { if (window.showToast) showToast(String(e.message || e), 'err'); });
  }

  /* ── Speakers on this computer (Bluetooth too) ───────────────── */
  var canPickSpeaker = typeof aud.setSinkId === 'function' && !!(navigator.mediaDevices && navigator.mediaDevices.enumerateDevices);
  var savedSink = store('sinkId');
  if (canPickSpeaker && savedSink) aud.setSinkId(savedSink).catch(function () {});
  function setSpeaker(id, label) {
    aud.setSinkId(id).then(function () {
      store('sinkId', id);
      if (window.showToast) showToast('Playing through ' + (label || 'the selected speaker'));
      render();
    }).catch(function () { if (window.showToast) showToast("Couldn't switch to that speaker", 'err'); });
  }
  function speakers() {
    if (!canPickSpeaker) return Promise.resolve(null);
    return navigator.mediaDevices.enumerateDevices().then(function (all) {
      return all.filter(function (d) { return d.kind === 'audiooutput' && d.deviceId !== 'communications'; });
    });
  }
  function unlockSpeakers() {
    // browsers only show speaker names after access to a microphone has been allowed once;
    // nothing is recorded - the microphone is closed straight away
    if (navigator.mediaDevices.selectAudioOutput) {
      navigator.mediaDevices.selectAudioOutput().then(function (d) { setSpeaker(d.deviceId, d.label); }).catch(function () {});
      return;
    }
    navigator.mediaDevices.getUserMedia({ audio: true }).then(function (s) {
      s.getTracks().forEach(function (t) { t.stop(); });
      render();
    }).catch(function () { if (window.showToast) showToast('Speaker list needs that permission', 'err'); });
  }

  /* ── Panel ────────────────────────────────────────────────────── */
  var panel = null, panelOpen = false;
  var ICON = {
    phone: '<rect x="7" y="2" width="10" height="20" rx="2"/><path d="M11 18h2"/>',
    tablet: '<rect x="4" y="2" width="16" height="20" rx="2"/><path d="M11 18h2"/>',
    computer: '<rect x="2" y="4" width="20" height="13" rx="2"/><path d="M8 21h8M12 17v4"/>',
    tv: '<rect x="2" y="5" width="20" height="13" rx="2"/><path d="m8 2 4 3 4-3"/>',
    app: '<rect x="7" y="2" width="10" height="20" rx="2"/><path d="M11 18h2"/>',
    speaker: '<rect x="5" y="2" width="14" height="20" rx="2"/><circle cx="12" cy="14" r="4"/><path d="M12 6h.01"/>',
    cast: '<path d="M2 16.1A5 5 0 0 1 5.9 20"/><path d="M2 12.05A9 9 0 0 1 9.95 20"/><path d="M2 8V6a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-6"/>'
  };
  function ico(k) { return '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' + (ICON[k] || ICON.computer) + '</svg>'; }
  function esc(s) { var d = document.createElement('div'); d.textContent = s || ''; return d.innerHTML; }

  function render() {
    if (!panel || !panelOpen) return;
    var h = '<div class="dv-head"><strong>Devices</strong><button class="dv-x" aria-label="Close">&times;</button></div>';
    h += '<div class="dv-sec">This device</div><div class="dv-row me">' + ico(kind()) +
         '<div class="dv-meta"><b>' + esc(myName()) + '</b><span>Listening here</span></div>' +
         (guest ? '' : '<button class="dv-btn dv-rename">Rename</button>') + '</div>';
    if (guest) {
      h += '<div class="dv-note">Sign in to play on your other phones, computers and TVs.</div>';
    } else {
      var others = devices.filter(function (d) { return !d.me; });
      h += '<div class="dv-sec">Your other devices</div>';
      if (!others.length) h += '<div class="dv-note">Open the site on another phone, computer or TV browser, signed in as you, and it appears here.</div>';
      others.forEach(function (d, i) {
        var st = d.state || {};
        var now = st.title ? (st.playing ? '▶ ' : '❚❚ ') + esc(st.title) : 'Not playing';
        h += '<div class="dv-row" data-i="' + i + '">' + ico(d.kind) +
             '<div class="dv-meta"><b>' + esc(d.name) + '</b><span>' + now + '</span></div>' +
             (st.title ? '<button class="dv-btn dv-prev" title="Previous">⏮</button><button class="dv-btn dv-pp" title="' + (st.playing ? 'Pause' : 'Play') + '">' + (st.playing ? '❚❚' : '▶') + '</button><button class="dv-btn dv-next" title="Next">⏭</button>' : '') +
             '<button class="dv-btn dv-send" title="Play what\'s playing here on this device">Play here</button></div>';
      });
    }
    var C = window.CAST || {};
    if (C.supported) {
      h += '<div class="dv-sec">TVs and speakers on your Wi-Fi</div><div class="dv-row dv-cast">' + ico('cast') +
           '<div class="dv-meta"><b>' + (C.active ? 'Casting — tap to stop' : 'Cast to TV or speaker') + '</b><span>' +
           (C.available ? 'Chromecast, Google TV, Nest' + (window.WebKitPlaybackTargetAvailabilityEvent ? ', AirPlay' : '') : 'None found on this network') + '</span></div></div>';
    }
    panel.innerHTML = h + '<div class="dv-spk"></div>';
    if (canPickSpeaker) speakers().then(function (list) {
      var box = panel.querySelector('.dv-spk');
      if (!box || !list) return;
      var named = list.filter(function (d) { return d.label; });
      var cur = aud.sinkId || '';
      var s = '<div class="dv-sec">Speakers on this computer</div>';
      if (!named.length) {
        s += '<div class="dv-row dv-unlock">' + ico('speaker') + '<div class="dv-meta"><b>Choose a speaker…</b><span>Bluetooth, headphones, HDMI — your browser will ask permission once</span></div></div>';
      } else {
        named.forEach(function (d) {
          var on = (cur || 'default') === d.deviceId || (!cur && d.deviceId === 'default');
          s += '<div class="dv-row dv-spkrow' + (on ? ' on' : '') + '" data-id="' + esc(d.deviceId) + '">' + ico('speaker') +
               '<div class="dv-meta"><b>' + esc(d.label.replace(/^Default - /, '')) + '</b><span>' + (on ? 'Playing here' : (d.deviceId === 'default' ? 'System default' : '')) + '</span></div></div>';
        });
      }
      box.innerHTML = s;
      box.querySelectorAll('.dv-spkrow').forEach(function (row) {
        row.onclick = function () { setSpeaker(row.dataset.id, row.querySelector('b').textContent); };
      });
      var u = box.querySelector('.dv-unlock'); if (u) u.onclick = unlockSpeakers;
    });
    panel.querySelector('.dv-x').onclick = closePanel;
    var rn = panel.querySelector('.dv-rename'); if (rn) rn.onclick = renameDevice;
    var cr = panel.querySelector('.dv-cast'); if (cr) cr.onclick = function () { closePanel(); if (window.castClick) castClick(); };
    var others = devices.filter(function (d) { return !d.me; });
    panel.querySelectorAll('.dv-row[data-i]').forEach(function (row) {
      var d = others[+row.dataset.i];
      row.querySelector('.dv-send').onclick = function (e) { e.stopPropagation(); transfer(d); };
      var pp = row.querySelector('.dv-pp'), nx = row.querySelector('.dv-next'), pv = row.querySelector('.dv-prev');
      if (pp) pp.onclick = function (e) { e.stopPropagation(); send(d.id, (d.state || {}).playing ? 'pause' : 'resume').then(refreshSoon); };
      if (nx) nx.onclick = function (e) { e.stopPropagation(); send(d.id, 'next').then(refreshSoon); };
      if (pv) pv.onclick = function (e) { e.stopPropagation(); send(d.id, 'prev').then(refreshSoon); };
    });
  }
  function refresh() {
    if (guest) { render(); return; }
    fetch('/api/connect/devices?me=' + encodeURIComponent(myId)).then(function (r) { return r.ok ? r.json() : { devices: [] }; })
      .then(function (d) { devices = d.devices || []; render(); }).catch(function () {});
  }
  function refreshSoon() { setTimeout(refresh, 3500); }
  var poll = null;
  function closePanel() {
    panelOpen = false;
    if (panel) panel.remove();
    panel = null;
    clearInterval(poll);
    document.removeEventListener('click', outside, true);
  }
  function outside(e) {
    if (panel && !panel.contains(e.target) && !e.target.closest('.devices-btn')) closePanel();
  }
  window.openDevices = function () {
    if (panelOpen) { closePanel(); return; }
    panelOpen = true;
    panel = document.createElement('div');
    panel.className = 'devices-panel';
    document.body.appendChild(panel);
    render(); refresh(); beat();
    poll = setInterval(refresh, 4000);
    setTimeout(function () { document.addEventListener('click', outside, true); }, 0);
  };

  if (!guest) loop();
  document.addEventListener('visibilitychange', function () { if (document.visibilityState === 'visible') beat(); });
})();
