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

  function esc(s) {
    return String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }

  return { meta: meta, surah: surah, arNum: arNum, ayahMark: ayahMark, pageVerses: pageVerses,
           surahHeader: surahHeader, esc: esc };
})();
