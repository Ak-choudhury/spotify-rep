"""Builds app/static/quran/ from:
   - Tanzil Uthmani text (via fawazahmed0/quran-api) + Hilali-Khan + Saheeh Intl
   - Quran.com word-by-word data and Madani 15-line layout (npm @kmaslesa/holy-quran-word-by-word-full-data)
"""
import json, re, os, collections
OUT = os.path.join(os.path.dirname(__file__), '..', 'app', 'static', 'quran')
LET = re.compile('[\u0621-\u064A\u0671-\u06D3]')
# The source text has a stray space after open tanween before the silent alif/alif-maqsura
FIX = re.compile('([\u08F0\u08F1]) ([\u0627\u0649][\u0610-\u061A\u064B-\u065F\u06D6-\u06ED]*)(?=\\s|$)')

def fix(t):
    return FIX.sub('\\1\\2', t).replace('\u200f', '').strip()

def tokens(t):
    """Words = whitespace tokens; a token with no letters (a pause mark) joins the previous word."""
    out = []
    for w in t.split():
        if LET.search(w) or not out:
            out.append(w)
        else:
            out[-1] += ' ' + w
    return out

# Tanzil spelling vs Quran.com word boundaries (token index -> quran.com word span)
#   merge: two Tanzil tokens are one Quran.com word;  split: one Tanzil token is two Quran.com words
OVERRIDES = {(2,181): ('merge', 2), (8,6): ('merge', 3), (13,37): ('merge', 7), (37,130): ('merge', 2),
             (15,7): ('split', 0), (27,20): ('split', 3), (36,22): ('split', 0)}

def qmap(key, n_tok):
    """For each Tanzil token: list of Quran.com word positions (1-based)."""
    m = [[i + 1] for i in range(n_tok)]
    if key in OVERRIDES:
        kind, a = OVERRIDES[key]
        if kind == 'merge':
            m = [[i + 1] for i in range(a)] + [[a + 1], [a + 1]] + [[i] for i in range(a + 2, n_tok)]
        else:
            m = [[i + 1] for i in range(a)] + [[a + 1, a + 2]] + [[i + 2] for i in range(a + 1, n_tok)]
    return m

wb = json.load(open('wbw/package/data.json'))
qc = collections.defaultdict(dict)     # (s,a) -> pos -> word
for pg in wb:
    for ay in pg['ayahs']:
        for w in ay['words']:
            k = tuple(map(int, w['parentAyahVerseKey'].split(':')))
            qc[k][(w['char_type_name'], w['position'])] = w

surahs = {}
bad = []
for n in range(1, 115):
    p = f'{OUT}/s/{n}.json'
    d = json.load(open(p))
    d['ar'] = [fix(t) for t in d['ar']]
    words = []
    for i, t in enumerate(d['ar']):
        key = (n, i + 1)
        toks = tokens(t)
        qwords = sorted([w for (ct, _), w in qc[key].items() if ct == 'word'], key=lambda w: w['position'])
        mp = qmap(key, len(toks))
        if max(x for xs in mp for x in xs) != len(qwords):
            bad.append((key, len(toks), len(qwords)))
        row = []
        for j, ps in enumerate(mp):
            ws = [qwords[x - 1] for x in ps if 0 < x <= len(qwords)]
            tr = ' '.join(w['translation']['text'] for w in ws if w.get('translation'))
            tl = ' '.join(w['transliteration']['text'] for w in ws if w.get('transliteration'))
            entry = [tr, tl]
            if ps != [j + 1]:
                entry.append(ps[0])           # quran.com word position for word audio
            row.append(entry)
        words.append(row)
    d['w'] = words
    surahs[n] = d
    json.dump(d, open(p, 'w'), ensure_ascii=False, separators=(',', ':'))
print('word-count problems:', bad)

# ── 15-line page layout ──
def tok_index(key, qpos):
    """quran.com word position -> Tanzil token index (0-based)."""
    n_tok = len(surahs[key[0]]['w'][key[1] - 1])
    for j, ps in enumerate(qmap(key, n_tok)):
        if qpos in ps:
            return j
    return n_tok - 1

pages = []
for pg in wb:
    items = []            # in reading order: ('sura', s) / ('basmala', s) / (line, s, a, tok, is_end)
    for ay in pg['ayahs']:
        md = ay['metaData']
        if md.get('lineType') == 'start_sura':
            s = int(md['suraName'].split(' - ')[0] and 0) or None
            items.append(['sura', md['suraName']])
        elif md.get('lineType') == 'besmellah':
            items.append(['basmala'])
        for w in ay['words']:
            k = tuple(map(int, w['parentAyahVerseKey'].split(':')))
            if w['char_type_name'] == 'word':
                items.append([w['line_number'], k[0], k[1], tok_index(k, w['position']), False])
            else:
                items.append([w['line_number'], k[0], k[1], None, True])
    lines = {}
    last = 0
    pending = []
    for it in items:
        if it[0] in ('sura', 'basmala'):
            pending.append(it)
            continue
        ln = it[0]
        if pending:
            # header lines occupy the free lines right before this text line
            for off, h in enumerate(pending):
                hl = ln - len(pending) + off
                lines[hl] = {'t': h[0]}
            pending = []
        L = lines.setdefault(ln, {'t': 'text', 'seg': []})
        _, s, a, tok, is_end = it
        seg = L['seg']
        if is_end:
            if seg and seg[-1][0] == s and seg[-1][1] == a:
                seg[-1][4] = 1
            else:
                seg.append([s, a, None, None, 1])
            continue
        if seg and seg[-1][0] == s and seg[-1][1] == a and seg[-1][4] == 0 and seg[-1][3] in (tok, tok - 1):
            seg[-1][3] = tok
        else:
            seg.append([s, a, tok, tok, 0])
        last = ln
    for i, h in enumerate(pending):          # header at the very bottom of a page
        lines[last + 1 + i] = {'t': h[0]}
    # surah number for header lines = surah of the next text line
    order = sorted(lines)
    for i, ln in enumerate(order):
        if lines[ln]['t'] in ('sura', 'basmala'):
            nxt = next((lines[l2]['seg'][0][0] for l2 in order[i + 1:] if lines[l2]['t'] == 'text'), None)
            if nxt is None:  # header at page bottom: next surah
                prev = next((lines[l2]['seg'][-1][0] for l2 in reversed(order[:i]) if lines[l2]['t'] == 'text'), 0)
                nxt = prev + 1
            lines[ln]['s'] = nxt
    pages.append([[ln, lines[ln]['t'], lines[ln].get('s'), lines[ln].get('seg')] for ln in order])
json.dump(pages, open(f'{OUT}/pages.json', 'w'), ensure_ascii=False, separators=(',', ':'))
print('pages', len(pages), 'lines on p1', len(pages[0]), 'p2', len(pages[1]), 'p3', len(pages[2]))
print(json.dumps(pages[1], ensure_ascii=False)[:600])
print('max lines', max(len(p) for p in pages), 'min', min(len(p) for p in pages), [i+1 for i,p in enumerate(pages) if len(p) != 15][:20])
