/* ============================================================
   Read-along: shows the Arabic text + translation of what is
   playing and highlights the ayah being recited.

   Timing sources (best first):
     1. exact sync points saved by an admin      (track.ayah_timings)
     2. your own "reciter is here" taps           (localStorage, per track)
     3. an estimate from the length of each ayah  (letters + a pause)
   Between sync points the position is interpolated, so one or two
   taps are usually enough to keep a whole recitation in step.
   ============================================================ */
window.Reader = (function() {
  var aud = document.getElementById('audio');
  var body, syncEl;
  var LS_TRANS = 'qp_rd_trans', LS_FONT = 'qp_rd_font', LS_ANCH = 'qp_rd_anchors_';
  var st = {
    track: null, surahs: [], units: [], total: 0, server: [], local: [],
    cur: -1, sel: -1, trans: get(LS_TRANS, 'hk'), font: +get(LS_FONT, window.innerWidth <= 700 ? 25 : 30),
    lastUserScroll: 0, loading: null
  };
  var W_PAUSE = 10, W_BASMALA = 29, W_INTRO = 30;   /* weights in "letters" */
  /* Typical recitation pace in those weights per second (a whole murattal Qur'an
     is roughly 20-24 hours). Used so a short clip isn't stretched over a whole surah. */
  var PACE = 4.9;

  function get(k, d) { try { var v = localStorage.getItem(k); return v === null ? d : v; } catch (e) { return d; } }
  function put(k, v) { try { localStorage.setItem(k, v); } catch (e) {} }
  function $(id) { return document.getElementById(id); }

  /* ── Loading ─────────────────────────────────────────────── */
  function loadTrack(t) {
    st.track = t; st.cur = -1; st.sel = -1; st.units = []; st.surahs = [];
    $('rd-title').textContent  = t && t.name   ? t.name   : 'Nothing playing';
    $('rd-artist').textContent = t && t.artist ? t.artist : '';
    $('rd-art').src = (t && t.thumb) || '/static/img/placeholder.png';
    if (!t || !t.id) { renderEmpty('Play a recitation to read along with it.'); return; }
    body.innerHTML = '<div class="rd-loading"><div class="spin"></div></div>';
    var myId = t.id;
    st.loading = fetch('/api/quran/track/' + t.id)
      .then(function(r) { return r.ok ? r.json() : null; })
      .then(function(info) {
        if (!st.track || st.track.id !== myId) return;
        if (!info) { renderEmpty('The text for this recitation is not available.'); return; }
        st.server = (info.timings || []);
        st.source = info.source || null;
        st.words = info.words || null;            /* {'s:a': [seconds per word]} from the aligner */
        st.canEdit = info.can_edit;
        try { st.local = JSON.parse(get(LS_ANCH + myId, '[]')); } catch (e) { st.local = []; }
        var local = get('qp_rd_surahs_' + myId, '');
        var nums = info.surahs.length ? info.surahs : (local ? local.split(',').map(Number) : []);
        if (!nums.length) { renderPicker(); return; }
        return build(nums);
      });
  }

  function build(nums) {
    st.surahs = nums;
    return Promise.all([QuranData.meta()].concat(nums.map(QuranData.surah))).then(function(res) {
      var meta = res[0], list = res.slice(1), html = '', units = [], cum = W_INTRO;
      st.data = {}; list.forEach(function(d) { st.data[d.n] = d; });
      list.forEach(function(d, k) {
        var info = meta.surahs[d.n - 1];
        html += QuranData.surahHeader(info);
        if (d.n !== 1 && d.n !== 9) cum += W_BASMALA;
        d.ar.forEach(function(ar, i) {
          var a = i + 1, w = info.letters[i] + W_PAUSE, idx = units.length;
          units.push({ s: d.n, a: a, start: cum, end: cum + w });
          cum += w;
          var tr = st.trans === 'off' ? '' :
            '<p class="rv-tr" dir="ltr">' + QuranData.esc(d[st.trans][i]) + '</p>';
          var spans = QuranData.wordsHtml(ar, d.tj && d.tj[i]).map(function(w, t) {
            return '<span class="w" data-t="' + t + '">' + w + '</span>';
          }).join(' ');
          html += '<div class="rv" data-i="' + idx + '">' +
                    '<p class="rv-ar"><span class="rv-txt">' + spans + '</span> <span class="rv-num">' + QuranData.ayahMark(a) + '</span></p>' +
                    tr +
                  '</div>';
        });
      });
      st.units = units; st.total = cum;
      st.clipStart = findQuotedAyah(st.track && st.track.name);
      rebuildTimeline();
      body.innerHTML = html + '<div class="rd-end"></div>';
      body.style.setProperty('--rd-font', st.font + 'px');
      updateSyncBar();
      tick(true);
    });
  }

  function renderEmpty(msg) {
    body.innerHTML = '<div class="rd-empty"><p>' + msg + '</p><button class="rd-pill" onclick="closeReader();loadPage(\'/mushaf\')">Open the Mushaf</button></div>';
    syncEl.innerHTML = '';
  }

  function renderPicker() {
    QuranData.meta().then(function(m) {
      var opts = m.surahs.map(function(s) { return '<option value="' + s.n + '">' + s.n + '. ' + s.tr + ' — ' + s.ar + '</option>'; }).join('');
      body.innerHTML = '<div class="rd-empty" dir="ltr"><p>We couldn\'t tell which surah this recitation is from its title.</p>' +
        '<label class="rd-pick">Choose the surah <select id="rd-pick-sel"><option value="">Select…</option>' + opts + '</select></label>' +
        (st.canEdit ? '<p class="rd-small">As an admin, your choice is saved for everyone.</p>' : '') + '</div>';
      syncEl.innerHTML = '';
      $('rd-pick-sel').onchange = function() {
        var n = this.value; if (!n) return;
        put('qp_rd_surahs_' + st.track.id, n);
        if (st.canEdit) fetch('/api/admin/track/' + st.track.id + '/surahs', {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ surahs: n })
        });
        build([+n]);
      };
    });
  }

  /* Clip titles often quote the ayah they start from ("يوم نحشر المتقين الى الرحمن وفدا").
     Find that ayah so a short clip can be followed from the right place. */
  function plainAr(t) {
    return (t || '').replace(/<[^>]+>/g, ' ')
      .replace(/[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]/g, '')
      .replace(/[\u0622\u0623\u0625\u0671]/g, '\u0627').replace(/\u0629/g, '\u0647').replace(/\u0649/g, '\u064A')
      .replace(/[^\u0621-\u064A\s]/g, ' ')
      .replace(/\u0627/g, '')          /* the Mushaf often leaves alif out (الكتب = الكتاب) */
      .replace(/\s+/g, ' ').trim();
  }
  function findQuotedAyah(title) {
    var words = plainAr(title).split(' ').filter(function(w) { return w.length > 1; });
    if (words.length < 3) return -1;
    var best = -1, bestScore = 1;
    st.units.forEach(function(u, i) {
      var d = st.data[u.s]; if (!d) return;
      var ayah = ' ' + plainAr(d.ar[u.a - 1]) + ' ', score = 0;
      for (var k = 0; k + 1 < words.length; k++) {
        if (ayah.indexOf(' ' + words[k] + ' ' + words[k + 1] + ' ') >= 0) score++;
      }
      if (score > bestScore) { bestScore = score; best = i; }
    });
    return best;                      /* needs 3+ words in a row from the same ayah */
  }
  /* A recording much shorter than the surah(s) at a normal pace is a clip, not the whole thing */
  function isClip() {
    var dur = aud.duration || 0;
    return dur > 0 && !st.server.length && !st.local.length && dur < 0.5 * (st.total / PACE);
  }

  /* ── Timing model ────────────────────────────────────────── */
  function unitIndex(s, a) {
    for (var i = 0; i < st.units.length; i++) if (st.units[i].s === s && st.units[i].a === a) return i;
    return -1;
  }
  function anchors() {
    var dur = aud.duration || 0, pts = [[0, 0]];
    if (isClip() && st.clipStart >= 0) {      /* follow from the quoted ayah at a normal pace */
      var from = st.units[st.clipStart].start;
      return [[0, from], [dur, Math.min(st.total, from + dur * PACE)]];
    }
    st.server.concat(st.local).forEach(function(x) {
      var i = unitIndex(x[0], x[1]);
      if (i >= 0) pts.push([x[2], st.units[i].start]);
    });
    pts.sort(function(p, q) { return p[0] - q[0]; });
    /* keep the sequence increasing in both time and position */
    var clean = [];
    pts.forEach(function(p) {
      var last = clean[clean.length - 1];
      if (!last || (p[0] > last[0] && p[1] > last[1])) clean.push(p);
    });
    if (dur) {
      var last = clean[clean.length - 1];
      if (dur > last[0]) clean.push([dur, Math.max(st.total, last[1] + 1)]);
    }
    return clean;
  }
  function posAt(t) {           /* time → weighted position */
    var a = anchors();
    for (var i = 1; i < a.length; i++) {
      if (t <= a[i][0]) {
        var f = (t - a[i - 1][0]) / ((a[i][0] - a[i - 1][0]) || 1);
        return a[i - 1][1] + f * (a[i][1] - a[i - 1][1]);
      }
    }
    return a.length ? a[a.length - 1][1] : 0;
  }
  function timeAt(pos) {        /* weighted position → time */
    var a = anchors();
    for (var i = 1; i < a.length; i++) {
      if (pos <= a[i][1]) {
        var f = (pos - a[i - 1][1]) / ((a[i][1] - a[i - 1][1]) || 1);
        return a[i - 1][0] + f * (a[i][0] - a[i - 1][0]);
      }
    }
    return 0;
  }
  /* Automatically synced recordings: follow the measured timeline directly,
     including jumps (Al-Fatihah before each rak'ah, repeats, other surahs). */
  /* Timeline = measured points + your own "reciter is here" taps, with the
     per-word times kept beside the measured points they belong to. */
  function rebuildTimeline() {
    var pts = st.server.map(function(x, i) { return { p: x, w: st.words ? st.words[i] : null }; });
    st.local.forEach(function(x) { pts.push({ p: x, w: null }); });
    pts.sort(function(a, b) { return a.p[2] - b.p[2]; });
    st.tl = pts.map(function(x) { return x.p; });
    st.tlw = pts.map(function(x) { return x.w; });
  }
  function serverIndexAt(t) {
    var tl = st.tl || [], lo = 0, hi = tl.length - 1, k = -1;
    while (lo <= hi) { var mid = (lo + hi) >> 1; if (tl[mid][2] <= t) { k = mid; lo = mid + 1; } else hi = mid - 1; }
    return k;
  }
  function directIndexAt(t) {
    var k = serverIndexAt(t);
    if (k < 0) return -1;
    var cur = unitIndex(st.tl[k][0], st.tl[k][1]);
    var nx = st.tl[k + 1];
    if (cur >= 0 && nx) {
      var ni = unitIndex(nx[0], nx[1]);
      if (ni > cur + 1 && ni <= cur + 20) {          /* ayat in between weren't measured: interpolate */
        var f = (t - st.tl[k][2]) / ((nx[2] - st.tl[k][2]) || 1);
        var p = st.units[cur].start + f * (st.units[ni].start - st.units[cur].start);
        for (var j = cur; j < ni; j++) if (st.units[j + 1].start > p) return j;
      }
    }
    return cur;
  }
  function direct() { return st.source === 'auto' && st.server.length > 1; }

  function indexAt(t) {
    if (direct()) return directIndexAt(t);
    if (isClip() && st.clipStart < 0) return -1;      /* short clip, start unknown: don't guess */
    var p = posAt(t), u = st.units;
    if (!u.length || p < u[0].start) return -1;
    var lo = 0, hi = u.length - 1;
    while (lo < hi) { var mid = (lo + hi + 1) >> 1; if (u[mid].start <= p) lo = mid; else hi = mid - 1; }
    return lo;
  }

  function updateSyncBar() {
    rebuildTimeline();
    if (!st.units.length) { syncEl.innerHTML = ''; return; }
    var exact = direct() || st.server.length >= Math.max(2, Math.floor(st.units.length * 0.6));
    var mode = exact ? '<span class="sync-dot ok"></span>' + (st.source === 'auto' ? 'Synced automatically' : 'Synced to the recitation')
             : (st.server.length || st.local.length) ? '<span class="sync-dot mid"></span>Partly synced — estimated between sync points'
             : isClip() ? (st.clipStart >= 0
                 ? '<span class="sync-dot"></span>Short clip — estimated from the ayah in its title'
                 : '<span class="sync-dot"></span>Short clip — not synced yet, tap the ayah being recited')
             : '<span class="sync-dot"></span>Estimated position';
    syncEl.innerHTML = '<span class="sync-mode">' + mode + '</span>' +
      '<span class="sync-help">Tap an ayah for options</span>' +
      ((st.local.length) ? '<button class="rd-link" onclick="Reader.clearLocal()">Reset my sync</button>' : '') +
      ((st.canEdit && st.server.length) ? '<button class="rd-link" onclick="Reader.clearServer()">Clear saved sync</button>' : '');
  }

  /* ── Highlight + follow ─────────────────────────────────── */
  var lastTick = 0;
  function tick(force) {
    if (!st.units.length) return;
    var now = Date.now();
    if (!force && now - lastTick < 250) return;
    lastTick = now;
    var i = indexAt(aud.currentTime || 0);
    glowWord(i);
    if (i === st.cur && !force) return;
    var prev = body.querySelector('.rv.now'); if (prev) prev.classList.remove('now');
    st.cur = i;
    if (i < 0) return;
    var el = body.querySelector('.rv[data-i="' + i + '"]');
    if (!el) return;
    el.classList.add('now');
    if (document.body.classList.contains('reader-open') && Date.now() - st.lastUserScroll > 4000) {
      el.scrollIntoView({ block: 'center', behavior: force ? 'auto' : 'smooth' });
    }
  }

  /* Word glow — only where the aligner measured real word times */
  var lastWordEl = null;
  function glowWord(i) {
    var u = st.units[i], el = null;
    if (u && direct()) {
      var k = serverIndexAt(aud.currentTime || 0);
      var times = (k >= 0 && st.tl[k][0] === u.s && st.tl[k][1] === u.a) ? st.tlw[k] : null;
      if (times && times.length) {
        var t = aud.currentTime || 0, k = -1;
        for (var j = 0; j < times.length; j++) if (times[j] !== null && times[j] <= t) k = j;
        if (k >= 0) {
          var rv = body.querySelector('.rv[data-i="' + i + '"]');
          if (rv) { rv.classList.add('has-words'); el = rv.querySelectorAll('.w')[k] || null; }
        }
      }
    }
    if (el === lastWordEl) return;
    if (lastWordEl) lastWordEl.classList.remove('now');
    if (el) el.classList.add('now');
    lastWordEl = el;
  }

  function toggleWbw(i) {
    var rv = body.querySelector('.rv[data-i="' + i + '"]'), u = st.units[i];
    if (!rv || !u) return;
    var old = rv.querySelector('.rv-wbw');
    if (old) { old.remove(); return; }
    var d = st.data[u.s], toks = QuranData.wordsHtml(d.ar[u.a - 1], d.tj && d.tj[u.a - 1]), w = (d.w && d.w[u.a - 1]) || [];
    var box = document.createElement('div');
    box.className = 'rv-wbw';
    box.innerHTML = toks.map(function(t, k) {
      var e = w[k] || ['', ''];
      return '<div class="wb" data-k="' + k + '"><span class="wb-ar">' + t + '</span><span class="wb-tl">' + QuranData.esc(e[1]) +
             '</span><span class="wb-tr">' + QuranData.esc(e[0]) + '</span></div>';
    }).join('');
    box.addEventListener('click', function(ev) {
      ev.stopPropagation();
      var wb = ev.target.closest('.wb'); if (!wb) return;
      QuranData.playWord(u.s, u.a, +wb.dataset.k, w[+wb.dataset.k]);
    });
    rv.appendChild(box);
  }

  /* ── Ayah actions ───────────────────────────────────────── */
  function onBodyClick(e) {
    var act = e.target.closest('[data-act]');
    if (act) { e.stopPropagation(); return doAction(act.dataset.act); }
    var rv = e.target.closest('.rv');
    if (!rv) return;
    var i = +rv.dataset.i;
    var old = body.querySelector('.rv-actions'); if (old) old.remove();
    if (st.sel === i) { st.sel = -1; return; }
    st.sel = i;
    var bar = document.createElement('div');
    bar.className = 'rv-actions'; bar.dir = 'ltr';
    bar.innerHTML = '<button data-act="here">⟲ The reciter is here now</button>' +
                    '<button data-act="play">▶ Play from this ayah</button>' +
                    '<button data-act="wbw">Word by word</button>';
    rv.appendChild(bar);
  }
  function doAction(kind) {
    var u = st.units[st.sel]; if (!u) return;
    if (kind === 'wbw') {
      var sel = st.sel, bar0 = body.querySelector('.rv-actions'); if (bar0) bar0.remove();
      st.sel = -1; toggleWbw(sel); return;
    }
    if (kind === 'play') {
      aud.currentTime = Math.max(0, timeAt(u.start));
      if (aud.paused) togglePlay();
    } else if (kind === 'here') {
      var t = +(aud.currentTime || 0).toFixed(2);
      var pt = [u.s, u.a, t];
      st.local = st.local.filter(function(x) { return Math.abs(x[2] - t) > 1 && !(x[0] === u.s && x[1] === u.a); });
      st.local.push(pt);
      put(LS_ANCH + st.track.id, JSON.stringify(st.local));
      if (st.canEdit) {
        fetch('/api/admin/track/' + st.track.id + '/anchor', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ surah: u.s, ayah: u.a, t: t })
        }).then(function(r) { return r.json(); }).then(function(d) {
          if (!d.timings) return;
          return fetch('/api/quran/track/' + st.track.id).then(function(r) { return r.json(); }).then(function(info) {
            st.server = info.timings || []; st.words = info.words || null; st.source = info.source || null;
            st.local = []; put(LS_ANCH + st.track.id, '[]');
            updateSyncBar(); tick(true);
          });
        });
      }
      if (typeof showToast === 'function') showToast(st.canEdit ? 'Sync point saved for everyone' : 'Synced — thanks!', 'ok');
    }
    var bar = body.querySelector('.rv-actions'); if (bar) bar.remove();
    st.sel = -1; st.lastUserScroll = 0;
    updateSyncBar(); tick(true);
  }

  /* ── Public API ─────────────────────────────────────────── */
  function open() {
    document.body.classList.add('reader-open');
    $('reader').setAttribute('aria-hidden', 'false');
    var t = window.currentTrack || null;
    if (!st.track || !t || st.track.id !== t.id) loadTrack(t);
    st.lastUserScroll = 0;
    setTimeout(function() { tick(true); }, 60);
  }
  function close() {
    document.body.classList.remove('reader-open');
    $('reader').setAttribute('aria-hidden', 'true');
  }

  function init() {
    body = $('rd-body'); syncEl = $('rd-sync');
    if (!body) return;
    $('rd-trans').value = st.trans;
    body.style.setProperty('--rd-font', st.font + 'px');
    body.addEventListener('click', onBodyClick);
    ['wheel', 'touchmove'].forEach(function(ev) {
      body.addEventListener(ev, function() { st.lastUserScroll = Date.now(); }, { passive: true });
    });
    aud.addEventListener('timeupdate', function() { tick(false); });
    aud.addEventListener('seeked', function() { tick(true); });
    aud.addEventListener('loadedmetadata', function() { if (st.units.length) updateSyncBar(); tick(true); });
    document.addEventListener('qp:track', function(e) {
      if (document.body.classList.contains('reader-open')) loadTrack(e.detail);
      else st.track = null;            /* reload lazily on open */
    });
    renderEmpty('Play a recitation to read along with it.');
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();

  return {
    open: open, close: close,
    setTranslation: function(v) { st.trans = v; put(LS_TRANS, v); if (st.surahs.length) build(st.surahs); },
    fontStep: function(d) {
      st.font = Math.max(20, Math.min(52, st.font + d * 3)); put(LS_FONT, st.font);
      body.style.setProperty('--rd-font', st.font + 'px');
    },
    clearLocal: function() { st.local = []; put(LS_ANCH + st.track.id, '[]'); updateSyncBar(); tick(true); },
    clearServer: function() {
      if (!confirm('Remove all saved sync points for this recitation?')) return;
      fetch('/api/admin/track/' + st.track.id + '/anchor', { method: 'DELETE' }).then(function() {
        st.server = []; updateSyncBar(); tick(true);
      });
    }
  };
})();
window.openReader  = function() { Reader.open(); };
window.closeReader = function() { Reader.close(); };
