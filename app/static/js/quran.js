/* ============================================================
   Qur'an data helpers (shared by the Mushaf page and the reader)
   Data: /static/quran/meta.json and /static/quran/s/<n>.json
   ============================================================ */
window.QuranData = (function() {
  var metaP = null, surahP = {};
  var AR_DIGITS = '٠١٢٣٤٥٦٧٨٩';

  function meta() {
    if (!metaP) metaP = fetch('/static/quran/meta.json').then(function(r) { return r.json(); });
    return metaP;
  }
  function surah(n) {
    if (!surahP[n]) surahP[n] = fetch('/static/quran/s/' + n + '.json').then(function(r) { return r.json(); });
    return surahP[n];
  }
  function arNum(n) {
    return String(n).replace(/\d/g, function(d) { return AR_DIGITS[+d]; });
  }
  /* End-of-ayah mark with the number inside (U+06DD + Arabic-Indic digits) */
  function ayahMark(n) { return '\u06DD' + arNum(n); }

  /* All verses on a Madani mushaf page: [{s, a, ar, hk, si, juz}] */
  function pageVerses(page) {
    return meta().then(function(m) {
      var p = m.pages[page - 1];                 /* [s1, a1, s2, a2] */
      var nums = [];
      for (var s = p[0]; s <= p[2]; s++) nums.push(s);
      return Promise.all(nums.map(surah)).then(function(list) {
        var out = [];
        list.forEach(function(d) {
          var from = d.n === p[0] ? p[1] : 1;
          var to   = d.n === p[2] ? p[3] : d.ar.length;
          for (var a = from; a <= to; a++) {
            out.push({ s: d.n, a: a, ar: d.ar[a - 1], hk: d.hk[a - 1], si: d.si[a - 1], juz: d.juz[a - 1],
                       sajda: d.sajda.indexOf(a) >= 0 });
          }
        });
        return { verses: out, meta: m };
      });
    });
  }

  function surahHeader(info) {
    var basmala = (info.n !== 1 && info.n !== 9)
      ? '<div class="q-basmala">بِسۡمِ ٱللَّهِ ٱلرَّحۡمَٰنِ ٱلرَّحِيمِ</div>' : '';
    return '<div class="q-surah-hd">' +
             '<div class="q-surah-frame"><span class="q-surah-ar">' + info.ar + '</span></div>' +
             '<div class="q-surah-en">' + info.n + '. ' + info.tr + ' · ' + info.en + ' · ' + info.v + ' ayat</div>' +
           '</div>' + basmala;
  }

  var pagesP = null;
  function pages() {
    if (!pagesP) pagesP = fetch('/static/quran/pages.json').then(function(r) { return r.json(); });
    return pagesP;
  }

  /* Words of an ayah: whitespace tokens, with lone pause marks joined to the word before.
     Must match tokens() in build_quran_data.py and the aligner. */
  var LETTER = /[\u0621-\u064A\u0671-\u06D3]/;
  function tokens(text) {
    var out = [];
    text.split(/\s+/).forEach(function(w) {
      if (!w) return;
      if (LETTER.test(w) || !out.length) out.push(w); else out[out.length - 1] += ' ' + w;
    });
    return out;
  }

  /* Word pronunciation audio (Quran.com word-by-word recordings) */
  function wordAudioUrl(s, a, tok, entry) {
    var pos = (entry && entry[2]) || (tok + 1);
    function p3(n) { return ('00' + n).slice(-3); }
    return 'wbw/' + p3(s) + '_' + p3(a) + '_' + p3(pos) + '.mp3';
  }
  var WBW_HOSTS = ['https://audio.qurancdn.com/', 'https://verses.quran.com/'];
  var wordAudio = null;
  function playWord(s, a, tok, entry) {
    var path = wordAudioUrl(s, a, tok, entry), i = 0;
    if (!wordAudio) wordAudio = new Audio();
    function tryHost() {
      if (i >= WBW_HOSTS.length) return;
      wordAudio.src = WBW_HOSTS[i++] + path;
      wordAudio.play().catch(function() {});
    }
    wordAudio.onerror = tryHost;
    tryHost();
  }

  /* Small card with a word's meaning, transliteration and pronunciation */
  function showWord(s, a, tok) {
    Promise.all([meta(), surah(s)]).then(function(r) {
      var m = r[0], d = r[1];
      var toks = tokens(d.ar[a - 1]);
      var e = (d.w && d.w[a - 1] && d.w[a - 1][tok]) || ['', ''];
      var card = document.getElementById('word-card');
      if (!card) {
        card = document.createElement('div');
        card.id = 'word-card';
        card.setAttribute('role', 'dialog');
        document.body.appendChild(card);
        document.addEventListener('keydown', function(ev) { if (ev.key === 'Escape') card.classList.remove('on'); });
      }
      card.innerHTML =
        '<button class="wc-x" aria-label="Close" onclick="this.parentNode.classList.remove(\'on\')">✕</button>' +
        '<div class="wc-ar" dir="rtl" lang="ar">' + toks[tok] + '</div>' +
        '<div class="wc-tl">' + esc(e[1]) + '</div>' +
        '<div class="wc-tr">' + esc(e[0]) + '</div>' +
        '<div class="wc-ref">' + m.surahs[s - 1].tr + ' ' + s + ':' + a + ' · word ' + (tok + 1) + '</div>' +
        '<button class="wc-play">▶ Hear word</button>';
      card.querySelector('.wc-play').onclick = function() { playWord(s, a, tok, e); };
      card.classList.add('on');
    });
  }

  function esc(s) {
    return String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }

  return { meta: meta, surah: surah, pages: pages, tokens: tokens, arNum: arNum, ayahMark: ayahMark,
           pageVerses: pageVerses, surahHeader: surahHeader, esc: esc, showWord: showWord, playWord: playWord };
})();
