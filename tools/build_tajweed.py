"""Tajweed colour spans for app/static/quran/s/<n>.json ("tj").

Source: the alquran.cloud-style tajweed text in npm @kmaslesa/tajweed (data.json,
one string per ayah with markers like "[h:4[ٱ]" ), whose rules come from the
Quran.com / alquran.cloud tajweed edition. That text spells some marks differently
from our Tanzil Uthmani text, so each ayah is aligned character by character and
every rule is carried over to our own characters.

Run from the repo root:  python3 tools/build_tajweed.py /path/to/@kmaslesa/tajweed/data.json
Output per ayah: [[start, end, code], ...] as character offsets into our "ar" text.
"""
import difflib
import json
import re
import sys
import unicodedata as ud

CODES = "hsnpmoqfcwiaudbgl"     # see RULES in app/static/js/quran.js
MARK = re.compile(r"\[([a-z])(?::\d+)?\[([^\]]*)\]")
SAME = {"\u0652": "\u06E1",          # sukun forms
        "\u06DF": "\u06E1",
        "\u0649": "\u064A",          # alif maqsura / ya
        "\u0671": "\u0627"}          # alif wasla / alif
SKIP = {"\u0640"}                    # tatweel


def parse(tj):
    """Plain text + a rule code (or None) for each of its characters."""
    plain, rule, pos = [], [], 0
    for m in MARK.finditer(tj):
        for ch in tj[pos:m.start()]:
            plain.append(ch); rule.append(None)
        for ch in m.group(2):
            plain.append(ch); rule.append(m.group(1))
        pos = m.end()
    for ch in tj[pos:]:
        plain.append(ch); rule.append(None)
    return plain, rule


def keyed(chars):
    """Comparable form: NFC-decomposed letters, equivalent marks merged, tatweel dropped.
    Returns (keys, index of the original char for each key)."""
    keys, idx = [], []
    for i, ch in enumerate(chars):
        for c in ud.normalize("NFD", ch):
            c = SAME.get(c, c)
            if c in SKIP:
                continue
            keys.append(c); idx.append(i)
    return keys, idx


def map_ayah(ours, tj):
    plain, rule = parse(tj)
    a_keys, a_idx = keyed(plain)
    b_keys, b_idx = keyed(list(ours))
    labels = [None] * len(ours)
    sm = difflib.SequenceMatcher(None, a_keys, b_keys, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):
            for k in range(i2 - i1):
                r = rule[a_idx[i1 + k]]
                if r:
                    labels[b_idx[j1 + k]] = r
    # spans of consecutive same rule; a mark joins its letter's rule
    spans, start = [], None
    for i, r in enumerate(labels + [None]):
        if start is not None and (r != labels[start]):
            spans.append([start, i, labels[start]])
            start = None
        if r and start is None:
            start = i
    matched = sum(b - a for tag, a, b, _, _ in sm.get_opcodes() if tag == "equal")
    return spans, matched / max(1, len(a_keys))


def main(src):
    tj = json.load(open(src, encoding="utf-8"))
    n_ayah, low, k = 0, [], 0
    for s in range(1, 115):
        path = f"app/static/quran/s/{s}.json"
        d = json.load(open(path, encoding="utf-8"))
        out = []
        for a, ours in enumerate(d["ar"], 1):
            spans, q = map_ayah(ours, tj[k])
            k += 1
            if q < 0.9:
                low.append((s, a, round(q, 2)))
            out.append([[x, y, CODES.index(c)] for x, y, c in spans if c in CODES])
            n_ayah += 1
        d["tj"] = out
        with open(path, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, separators=(",", ":"))
    print(f"{n_ayah} ayat; text match below 90%: {len(low)}", low[:10])
    weight_letters()


# Extra length (in "letters") a reciter spends on held sounds, for the read-along's
# estimated positions: madd 2 / 2-6 / 4-5 / 6 counts, ghunnah, ikhfa', idgham, iqlab.
HOLD = {"n": 1, "p": 2, "o": 2, "m": 4, "g": 1, "f": 1, "c": 1, "a": 1, "w": 1, "i": 1}


def weight_letters():
    path = "app/static/quran/meta.json"
    meta = json.load(open(path, encoding="utf-8"))
    for sm in meta["surahs"]:
        base = sm.setdefault("letters_base", sm["letters"])     # keep the plain count, so re-runs don't add twice
        tj = json.load(open(f"app/static/quran/s/{sm['n']}.json", encoding="utf-8"))["tj"]
        sm["letters"] = [b + sum(HOLD.get(CODES[c], 0) for _, _, c in spans) for b, spans in zip(base, tj)]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, separators=(",", ":"))
    print("ayah lengths weighted for held sounds")


if __name__ == "__main__":
    main(sys.argv[1])
