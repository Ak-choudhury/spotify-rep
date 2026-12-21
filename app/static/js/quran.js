/* ============================================================
   Qur'an data helpers (shared by the Mushaf page and the reader)
   Data: /static/quran/meta.json, /static/quran/s/<n>.json and /static/quran/pg/<page>.json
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
  /* One small file per Mushaf page (tools/build_pages.py); neighbours are fetched ahead */
  var pageP = {};
  function page(p) {
    if (p < 1 || p > 604) return Promise.resolve(null);
    if (!pageP[p]) pageP[p] = fetch('/static/quran/pg/' + p + '.json').then(function(r) {
      if (!r.ok) throw new Error('page ' + p); return r.json();
    }).catch(function(e) { delete pageP[p]; throw e; });
    return pageP[p];
  }
  function prefetchPages(p) {
    [p + 1, p - 1, p + 2].forEach(function(n) { if (n >= 1 && n <= 604 && !pageP[n]) page(n).catch(function() {}); });
  }

  /* ── Tajweed ──────────────────────────────────────────────────────
     Rule codes as built by tools/build_tajweed.py (index = class tj-<n>). */
  var RULES = [
    ['h', 'Hamzat al-wasl', 'همزة الوصل', 'Joining alif: not pronounced when continuing from the word before.'],
    ['s', 'Silent', 'لا يُلفظ', 'Written but not pronounced.'],
    ['n', 'Madd (2)', 'مد طبيعي', 'Natural lengthening: hold for 2 counts.'],
    ['p', 'Madd (2, 4 or 6)', 'مد جائز', 'Permissible lengthening: 2, 4 or 6 counts (e.g. stopping at the end of an ayah).'],
    ['m', 'Madd lazim (6)', 'مد لازم', 'Necessary lengthening: always 6 counts.'],
    ['o', 'Madd (4 or 5)', 'مد واجب', 'Obligatory lengthening: 4 or 5 counts (hamza after the madd letter).'],
    ['q', 'Qalqalah', 'قلقلة', 'Echoing bounce on ق ط ب ج د when they have sukun.'],
    ['f', 'Ikhfa\u2019', 'إخفاء', 'Hidden noon: nasal sound held for 2 counts before certain letters.'],
    ['c', 'Ikhfa\u2019 shafawi', 'إخفاء شفوي', 'Hidden meem before ب, with ghunnah.'],
    ['w', 'Idgham shafawi', 'إدغام شفوي', 'Meem merged into a following meem, with ghunnah.'],
    ['i', 'Iqlab', 'إقلاب', 'Noon or tanween turns into a meem sound before ب.'],
    ['a', 'Idgham with ghunnah', 'إدغام بغنة', 'Noon or tanween merges into ي ن م و, with nasal sound.'],
    ['u', 'Idgham without ghunnah', 'إدغام بلا غنة', 'Noon or tanween merges fully into ل or ر.'],
    ['d', 'Idgham mutajanisayn', 'إدغام متجانسين', 'Merging two letters from the same place of articulation.'],
    ['b', 'Idgham mutaqaribayn', 'إدغام متقاربين', 'Merging two letters from nearby places of articulation.'],
    ['g', 'Ghunnah', 'غنة', 'Nasal sound on a doubled noon or meem: hold for 2 counts.'],
    ['l', 'Lam shamsiyyah', 'لام شمسية', 'The lam of "al-" is silent before a sun letter.']
  ];
  function tajweedOn() {
    try { var s = JSON.parse(localStorage.getItem('qp_s') || '{}'); return s.tajweed !== false; } catch (e) { return true; }
  }
  /* HTML for each word of an ayah (same split as tokens()), with tajweed letters
     wrapped in <i class="tj tj-N">. spans = [[start, end, code], …] over `text`. */
  function wordsHtml(text, spans) {
    var marks = [];                                   /* char index -> code */
    (spans || []).forEach(function(sp) { for (var i = sp[0]; i < sp[1]; i++) marks[i] = sp[2]; });
    var out = [], re = /\S+/g, m;
    while ((m = re.exec(text))) {
      var w = m[0], from = m.index, html = '', cur = null;
      for (var i = 0; i < w.length; i++) {
        var code = marks[from + i];
        if (code !== cur) {
          if (cur != null) html += '</i>';
          if (code != null) html += '<i class="tj tj-' + code + '">';
          cur = code;
        }
        html += w[i] === '<' ? '&lt;' : w[i] === '&' ? '&amp;' : w[i];
      }
      if (cur != null) html += '</i>';
      if (LETTER.test(w) || !out.length) out.push(html); else out[out.length - 1] += ' ' + html;
    }
    return out;
  }
  /* Legend: which colour is which rule (rules that appear in `used`, or all) */
  function tajweedLegend(used) {
    return '<div class="tj-legend" dir="ltr">' + RULES.map(function(r, k) {
      if (used && !used[k]) return '';
      return '<span class="tj-key" title="' + esc(r[3]) + '"><i class="tj tj-' + k + '">' + r[2] + '</i> ' + esc(r[1]) + '</span>';
    }).join('') + '</div>';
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
        '<div class="wc-ar" dir="rtl" lang="ar">' + (wordsHtml(d.ar[a - 1], d.tj && d.tj[a - 1])[tok] || toks[tok]) + '</div>' +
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
           pageVerses: pageVerses, surahHeader: surahHeader, esc: esc, showWord: showWord, playWord: playWord,
           page: page, prefetchPages: prefetchPages, wordsHtml: wordsHtml, RULES: RULES,
           tajweedOn: tajweedOn, tajweedLegend: tajweedLegend };
})();
