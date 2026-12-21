"""One small file per Mushaf page: app/static/quran/pg/<page>.json

The Mushaf used to download the layout of all 604 pages plus whole surah files
(al-Baqarah alone is ~470 KB) to show a single page. Each page file holds just
what that page needs:
  {"l": its 15 lines (same format as pages.json),
   "v": {"s:a": [arabic, tajweed spans, hilali-khan, saheeh, juz, sajda?]}}

Run from the repo root after build_quran_data.py and build_tajweed.py:
  python3 tools/build_pages.py
"""
import json
import os

Q = "app/static/quran"


def main():
    meta = json.load(open(f"{Q}/meta.json", encoding="utf-8"))
    layout = json.load(open(f"{Q}/pages.json", encoding="utf-8"))
    surahs = {}

    def surah(n):
        if n not in surahs:
            surahs[n] = json.load(open(f"{Q}/s/{n}.json", encoding="utf-8"))
        return surahs[n]

    os.makedirs(f"{Q}/pg", exist_ok=True)
    total = 0
    for p in range(1, 605):
        s1, a1, s2, a2 = meta["pages"][p - 1]
        verses = {}
        for s in range(s1, s2 + 1):
            d = surah(s)
            lo = a1 if s == s1 else 1
            hi = a2 if s == s2 else len(d["ar"])
            for a in range(lo, hi + 1):
                verses[f"{s}:{a}"] = [d["ar"][a - 1], d.get("tj", [[]] * len(d["ar"]))[a - 1],
                                      d["hk"][a - 1], d["si"][a - 1], d["juz"][a - 1],
                                      1 if a in d.get("sajda", []) else 0]
        out = json.dumps({"l": layout[p - 1], "v": verses}, ensure_ascii=False, separators=(",", ":"))
        with open(f"{Q}/pg/{p}.json", "w", encoding="utf-8") as f:
            f.write(out)
        total += len(out.encode())
    print(f"604 page files, average {total / 604 / 1024:.1f} KB")


if __name__ == "__main__":
    main()
