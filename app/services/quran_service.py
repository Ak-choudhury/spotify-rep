"""Qur'an metadata helpers: work out which surah(s) a recording contains
from its title, e.g.
    "Quran 25   Surah Al Furqaan سورة الفرقان   Sheikh Saud Ash Shuraim" -> [25]
    "(Salat Al-Kusuf) Nasser Al-Qatami - Al-Waqiah & Al-Mulk"           -> [56, 67]
    "010 Yunus - Anas Almiman"                                           -> [10]
    "سورة التوبة كاملة ｜｜ صلاة القيام"                                     -> [9]
"""
import json
import os
import re
import unicodedata
from functools import lru_cache

META_PATH = os.getenv("QURAN_META") or os.path.join(os.path.dirname(os.path.dirname(__file__)), "static", "quran", "meta.json")

# Extra spellings people use in titles (normalised form -> surah number)
EXTRA_ALIASES = {
    "fatihah": 1, "fateha": 1, "baqarah": 2, "baqara": 2, "imran": 3, "aliimran": 3, "nisa": 4, "maidah": 5,
    "anam": 6, "araf": 7, "anfal": 8, "tawbah": 9, "taubah": 9, "tauba": 9, "tawba": 9, "baraah": 9,
    "yunus": 10, "yunes": 10, "hud": 11, "yusuf": 12, "yousuf": 12, "yousef": 12, "joseph": 12, "rad": 13,
    "ibrahim": 14, "hijr": 15, "nahl": 16, "isra": 17, "bani israil": 17, "kahf": 18, "kahaf": 18, "cave": 18,
    "maryam": 19, "mariam": 19, "taha": 20, "ta ha": 20, "anbiya": 21, "hajj": 22, "muminun": 23, "muminoon": 23,
    "nur": 24, "noor": 24, "furqan": 25, "shuara": 26, "naml": 27, "qasas": 28, "ankabut": 29, "ankaboot": 29,
    "rum": 30, "room": 30, "luqman": 31, "sajdah": 32, "sajda": 32, "ahzab": 33, "saba": 34, "fatir": 35,
    "yasin": 36, "yaseen": 36, "ya sin": 36, "ya seen": 36, "saffat": 37, "sad": 38, "zumar": 39, "ghafir": 40,
    "fussilat": 41, "shura": 42, "zukhruf": 43, "dukhan": 44, "jathiyah": 45, "ahqaf": 46, "muhammad": 47,
    "fath": 48, "hujurat": 49, "qaf": 50, "dhariyat": 51, "zariyat": 51, "tur": 52, "najm": 53, "qamar": 54,
    "rahman": 55, "rahmaan": 55, "waqiah": 56, "waqia": 56, "waqiaa": 56, "hadid": 57, "mujadilah": 58,
    "hashr": 59, "mumtahanah": 60, "saff": 61, "jumuah": 62, "jumua": 62, "munafiqun": 63, "taghabun": 64,
    "talaq": 65, "tahrim": 66, "mulk": 67, "qalam": 68, "haqqah": 69, "maarij": 70, "nuh": 71, "jinn": 72,
    "muzzammil": 73, "muddaththir": 74, "muddathir": 74, "qiyamah": 75, "qiyamat": 75, "insan": 76, "dahr": 76,
    "mursalat": 77, "naba": 78, "naziat": 79, "abasa": 80, "takwir": 81, "infitar": 82, "mutaffifin": 83,
    "inshiqaq": 84, "buruj": 85, "tariq": 86, "ala": 87, "ghashiyah": 88, "fajr": 89, "balad": 90, "shams": 91,
    "layl": 92, "lail": 92, "duha": 93, "sharh": 94, "inshirah": 94, "tin": 95, "alaq": 96, "qadr": 97,
    "bayyinah": 98, "zalzalah": 99, "zilzal": 99, "adiyat": 100, "qariah": 101, "takathur": 102, "asr": 103,
    "humazah": 104, "fil": 105, "quraysh": 106, "quraish": 106, "maun": 107, "kawthar": 108, "kauthar": 108,
    "kafirun": 109, "kafiroon": 109, "nasr": 110, "masad": 111, "lahab": 111, "ikhlas": 112, "falaq": 113,
    "nas": 114,
}
# Words that look like surah names but usually aren't in a title
AMBIGUOUS = {"joseph", "cave", "imran", "jinn", "nas", "sad", "nur", "tin", "ala", "fil", "asr", "rum", "tur", "qaf", "muhammad", "ibrahim",
             "yusuf", "yousuf", "yousef", "nuh", "hud", "qadr", "saba", "fajr", "maryam", "mariam", "luqman"}

AR_DIACRITICS = re.compile("[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")


def _norm_ar(s):
    s = AR_DIACRITICS.sub("", s)
    s = s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ٱ", "ا").replace("ى", "ي").replace("ة", "ه")
    return re.sub(r"\s+", " ", s).strip()


def _norm_lat(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"['`’]", "", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    # article: al-/an-/ar-/as-/ash-/at-/ad-/az-/adh-/ath- …
    s = re.sub(r"\b(al|el|an|ar|as|ash|at|ad|adh|ath|az|aal|aali)\s+", " ", s)
    s = s.replace("aa", "a").replace("ee", "i").replace("oo", "u").replace("ii", "i").replace("uu", "u")
    return re.sub(r"\s+", " ", s).strip()


@lru_cache(maxsize=1)
def meta():
    with open(META_PATH, encoding="utf-8") as f:
        return json.load(f)


@lru_cache(maxsize=1)
def _tables():
    m = meta()
    lat, ar = {}, {}
    for s in m["surahs"]:
        n = s["n"]
        lat[_norm_lat(s["tr"])] = n
        a = _norm_ar(s["ar"]).replace("سوره ", "").strip()
        ar[a] = n
        if a.startswith("ال"):
            ar[a[2:]] = n
    for k, v in EXTRA_ALIASES.items():
        lat[_norm_lat(k)] = v
    return lat, ar


def detect_surahs(title):
    """Return the surah numbers named in a track title, in order of appearance."""
    if not title:
        return []
    lat_tab, ar_tab = _tables()
    found = []          # (position, surah)

    # 1) Arabic: names after "سورة", then bare names
    t_ar = _norm_ar(title)
    for m in re.finditer(r"سوره\s+([^\s|｜\-–—:()]+(?:\s+[^\s|｜\-–—:()]+)?)", t_ar):
        frag = m.group(1)
        for cand in (frag, frag.split(" ")[0], frag.replace("ال", "", 1)):
            cand = cand.strip()
            if cand in ar_tab:
                found.append((m.start(), ar_tab[cand])); break

    # 2) Latin names (whole words), longest names first
    t_lat = " " + _norm_lat(title) + " "
    for name in sorted(lat_tab, key=len, reverse=True):
        for m in re.finditer(r"(?<= )" + re.escape(name) + r"(?= )", t_lat):
            # Names that are also people's names (Muhammad, Yusuf, Ibrahim…) only
            # count straight after "surah"/"sura"/"surat", or with the surah number.
            if name in AMBIGUOUS:
                before = t_lat[:m.start()].split()[-1:] or [""]
                after = t_lat[m.end():].split()[:1] or [""]
                if before[0] not in ("surah", "surat", "sura", "soorah", "surah al") and after[0] != str(lat_tab[name]):
                    continue
            # "Abdul Rahman", "Abdur Rahman as-Sudais"… are reciters, not Surah ar-Rahman
            if name == "rahman" and (t_lat[:m.start()].split()[-1:] or [""])[0] in ("abdul", "abdur", "abd", "abdel", "abdal", "abdar", "abdu"):
                continue
            found.append((m.start() + 1000, lat_tab[name]))
            t_lat = t_lat[:m.start()] + " " * len(name) + t_lat[m.end():]   # don't re-match inside

    # 3) Explicit numbers: "Surah 25", "Quran 25", "010 Yunus", "Al-Mulk 67", "01. Al-Fatiha"
    nums = [int(x) for x in re.findall(r"\b(?:surah|surat|sura|quran)\s*0*(\d{1,3})\b", title, re.I)]
    lead = re.match(r"^\s*0*(\d{1,3})\s*[.\-–)]?\s+\D", title)
    if lead:
        nums.append(int(lead.group(1)))
    nums = [n for n in nums if 1 <= n <= 114]

    names = []
    for _, n in sorted(found):
        if n not in names:
            names.append(n)
    if not names and nums:
        names = [nums[0]]
    # If a number and a different single name disagree, trust the name.
    return names


def surah_letters(nums):
    """Arabic letter counts per ayah for the given surahs (for estimating position)."""
    m = meta()
    return {n: m["surahs"][n - 1]["letters"] for n in nums if 1 <= n <= 114}
