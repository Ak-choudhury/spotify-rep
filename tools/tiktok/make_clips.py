#!/usr/bin/env python3
"""Make vertical (9:16) TikTok clips from recitations that are synced word by word.

Each clip: a few ayat (about 1:00–1:15) of one reciter, over footage of that reciter or over
scenery, with the Arabic highlighted word by word as it is recited, the English meaning,
surah / ayah / reciter, and the website at the top. Finished clips go into the "bank"
(table tiktok_clip) where the admin panel shows them for posting.

Runs inside the quran-app container (it has ffmpeg and the library mounted):
    docker exec quran-app python -m tools.tiktok.make_clips --count 5
Options: --style reciter|scenery|any  --reciter NAME  --surah N  --track ID  --dry-run
Scenery: put portrait or landscape .mp4 files in data/tiktok/scenery/, or run with
--get-scenery (needs PIXABAY_API_KEY in .env) to download a small set of free-licence footage.
"""
import argparse
import hashlib
import json
import os
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "fetch"))
from reciters import known_reciter  # noqa: E402  (the same reciter list the downloader uses)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
STATIC = os.path.join(ROOT, "app", "static")
DATA = os.environ.get("DATA_PATH", os.path.join(ROOT, "data"))
DB_PATH = os.environ.get("DB_PATH", os.path.join(DATA, "music.db"))
OUT = os.path.join(DATA, "tiktok")
CLIPS = os.path.join(OUT, "clips")
SCENERY = os.path.join(OUT, "scenery")
FONTS = os.path.join(OUT, "fonts")
SITE_URL = os.environ.get("SITE_URL", "https://quran.akdev.uk").rstrip("/")
SITE_HOST = urllib.parse.urlparse(SITE_URL).hostname or SITE_URL

W, H = 1920, 1080                 # 16:9, the reciter on the right and the text on the left
TEXT_W = 1500                     # text runs along the bottom, centred
BOTTOM = 96                       # space under it for the reciter / surah line
EN_FONT = os.environ.get("CLIP_EN_FONT", "cinzel")      # or "cormorant"
MIN_SECS, MAX_SECS, TARGET = 50, 78, 75   # clips of about 1:00 to 1:15
IDEAL = 67
MAX_PAUSE = 12                    # seconds from the last word to the next ayah
ARABIC = re.compile(r"[\u0621-\u064A\u0671-\u06D3]")
MAX_LOOKS = 15                    # videos to check for a clean one before using scenery
GOLD, WHITE = (226, 190, 118, 255), (255, 255, 255, 255)
CREAM = (238, 224, 194, 255)

SCHEMA = """CREATE TABLE IF NOT EXISTS tiktok_clip (
    id INTEGER PRIMARY KEY, created_at DATETIME NOT NULL, track_id INTEGER NOT NULL,
    surah INTEGER NOT NULL, ayah_from INTEGER NOT NULL, ayah_to INTEGER NOT NULL,
    reciter VARCHAR(150), style VARCHAR(20), file VARCHAR(200) NOT NULL, thumb VARCHAR(200),
    duration FLOAT, caption TEXT, status VARCHAR(20) NOT NULL DEFAULT 'bank',
    sent_at DATETIME, posted_at DATETIME, publish_id VARCHAR(80), tiktok_id VARCHAR(40),
    tiktok_url VARCHAR(200), stats TEXT, stats_at DATETIME, note VARCHAR(300))"""


# ── data ────────────────────────────────────────────────────────────────
_meta = None
_surah = {}


def meta(n):
    global _meta
    if _meta is None:
        with open(os.path.join(STATIC, "quran", "meta.json"), encoding="utf-8") as f:
            _meta = {s["n"]: s for s in json.load(f)["surahs"]}
    return _meta[n]


def surah(n):
    if n not in _surah:
        with open(os.path.join(STATIC, "quran", "s", f"{n}.json"), encoding="utf-8") as f:
            _surah[n] = json.load(f)
    return _surah[n]


def db():
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA busy_timeout=30000")
    c.execute(SCHEMA)
    c.commit()
    return c


def probe_duration(path):
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                              "default=nw=1:nk=1", path], capture_output=True, text=True, timeout=60).stdout
        return float(out.strip())
    except (ValueError, subprocess.SubprocessError, OSError):
        return 0.0


def candidates(conn, args):
    q = """SELECT id, name, artist, file_path, thumbnail_path, ayah_timings, word_timings, share_id
           FROM track WHERE (media_type IS NULL OR media_type != 'video')
           AND timings_source IN ('auto', 'admin') AND ayah_timings IS NOT NULL AND ayah_timings != ''"""
    p = []
    if args.track:
        q += " AND id = ?"; p.append(args.track)
    if args.reciter:
        q += " AND artist LIKE ?"; p.append(f"%{args.reciter}%")
    # only reciters on the list, recognised by the artist or the title
    return [r for r in conn.execute(q, p).fetchall() if known_reciter(r["artist"] or "") or known_reciter(r["name"] or "")]


def segments(row, args):
    """Runs of consecutive ayat in one surah lasting MIN..MAX seconds: (start, end, [entries]).
    Only ayat whose timing is reliable: confirmed by more than one method (or tapped by an
    admin), with word times, and without a long pause (a ruku') before the next ayah."""
    try:
        tl = json.loads(row["ayah_timings"])
        wt = json.loads(row["word_timings"]) if row["word_timings"] else []
    except ValueError:
        return []
    if not isinstance(wt, list) or len(wt) != len(tl):
        wt = [None] * len(tl)

    def usable(j):
        # an entry is [surah, ayah, seconds] or [surah, ayah, seconds, 1 if confirmed else 0]
        s, a, t = tl[j][:3]
        if len(tl[j]) > 3 and not tl[j][3]:
            return False
        words = [x for x in (wt[j] or []) if x is not None]
        if len(wt[j] or []) != len(ayah_words(s, a)) or len(words) < 0.7 * len(wt[j]):
            return False
        end = tl[j + 1][2]
        return end > t and end - max(words) < MAX_PAUSE

    out = []
    for i in range(len(tl) - 1):
        s, a, t = tl[i][:3]
        if args.surah and s != args.surah:
            continue
        run = []
        for j in range(i, len(tl) - 1):
            sj, aj, tj = tl[j][:3]
            if sj != s or aj != a + (j - i) or not usable(j):
                break
            end = tl[j + 1][2]
            run.append((sj, aj, tj, end, wt[j]))
            dur = end - t
            if dur > MAX_SECS:
                break
            if dur >= MIN_SECS:
                out.append((t, end, list(run)))
            if dur >= TARGET:
                break
    return out


# ── fonts and drawing ───────────────────────────────────────────────────
def font_file(name):
    """The site's own fonts (woff2) converted once to TTF for Pillow."""
    os.makedirs(FONTS, exist_ok=True)
    ttf = os.path.join(FONTS, name + ".ttf")
    if not os.path.exists(ttf):
        from fontTools.ttLib import TTFont
        f = TTFont(os.path.join(STATIC, "fonts", name + ".woff2"))
        f.flavor = None
        f.save(ttf)
    return ttf


_fonts = {}


WEIGHTS = {"inter-light": 340, "inter-medium": 520}   # weights of the variable Inter


def font(name, size):
    k = (name, size)
    if k not in _fonts:
        file = "inter-var" if name in WEIGHTS else name
        f = ImageFont.truetype(font_file(file), size, layout_engine=ImageFont.Layout.RAQM)
        if name in WEIGHTS:
            try:
                f.set_variation_by_axes([WEIGHTS[name]])
            except Exception:
                pass
        _fonts[k] = f
    return _fonts[k]


def ar_len(f, text):
    return f.getlength(text, direction="rtl", language="ar")


def ar_digits(n):
    return "".join("٠١٢٣٤٥٦٧٨٩"[int(c)] for c in str(n))


def ayah_words(s, a):
    words = [w for w in surah(s)["ar"][a - 1].split() if ARABIC.search(w)]
    return words


def wrap_ar(words, f, width):
    lines, cur, cw = [], [], 0
    sp = ar_len(f, " ")
    for i, w in enumerate(words):
        lw = ar_len(f, w)
        if cur and cw + sp + lw > width:
            lines.append(cur); cur, cw = [], 0
        cw += (sp if cur else 0) + lw
        cur.append(i)
    if cur:
        lines.append(cur)
    return lines


def wrap_en(text, f, width):
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if cur and f.getlength(t) > width:
            lines.append(cur); cur = w
        else:
            cur = t
    if cur:
        lines.append(cur)
    return lines


def clean_en(t):
    t = re.sub(r"\s*\[[^\]]*\]", "", t)
    return re.sub(r"\s+", " ", t).strip()


class Layout:
    """Sizes for one ayah, chosen so the Arabic and English fit along the bottom."""

    def __init__(self, s, a):
        self.words = ayah_words(s, a) + ["\u06DD" + ar_digits(a)]
        self.en = clean_en(surah(s)["si"][a - 1])
        for size in (74, 68, 62, 56, 52, 48, 44, 40):
            f = font("amiri-quran", size)
            lines = wrap_ar(self.words, f, TEXT_W)
            if len(lines) <= 2 or (size <= 52 and len(lines) <= 3):
                break
        self.af, self.alines, self.asize = f, lines, size
        for es in (38, 35, 32, 30, 28, 26):
            ef = font(EN_FONT, es)
            el = wrap_en(self.en, ef, TEXT_W - 100)
            if len(el) <= 3:
                break
        self.ef, self.elines, self.esize = ef, el, es
        self.lh = int(self.asize * 1.8)
        self.eh = int(self.esize * 1.5)
        self.height = len(self.alines) * self.lh + 50 + len(self.elines) * self.eh

    def top(self):
        return H - BOTTOM - self.height


def static_layer(s, a_from, a_to, reciter):
    """Full-screen footage: just a soft dark fade behind the text at the bottom, and the site name."""
    img = Image.new("RGBA", (W, H), (6, 5, 4, 0))
    shade = Image.new("L", (1, H), 0)
    for y in range(H):
        v = 0.0
        if y < 140:
            v = 0.40 * (1 - y / 140)
        if y > H * 0.42:
            v = max(v, 0.86 * min(1, (y - H * 0.42) / (H * 0.40)) ** 1.3)
        shade.putpixel((0, y), int(255 * v))
    img.putalpha(shade.resize((W, H)))
    d = ImageDraw.Draw(img)
    d.text((W - 56, 46), " ".join(SITE_HOST.upper()), font=font("cinzel", 22), fill=(255, 255, 255, 160), anchor="ra")
    m = meta(s)
    ref = f"{s}:{a_from}" + (f"\u2013{a_to}" if a_to != a_from else "")
    d.text((W // 2, H - 48), f"{reciter}   \u00b7   S\u016brah {m['tr']} {ref}", font=font("cormorant-italic", 30),
           fill=(236, 222, 190, 185), anchor="mm")
    return img


def ayah_layer(base, lay, hi, done_all=False, s=None, reciter=""):
    """The ayah with the word being recited glowing gold, and its meaning underneath."""
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    txt = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(txt)
    y = lay.top()
    f, sp = lay.af, ar_len(lay.af, " ")
    last = len(lay.words) - 1
    for line in lay.alines:
        widths = [ar_len(f, lay.words[i]) for i in line]
        total = sum(widths) + sp * (len(line) - 1)
        x = W / 2 + total / 2
        for i, w in zip(line, widths):
            if i == last:
                col = GOLD                                  # the ayah number
            elif not done_all and i == hi:
                gd.text((x - w, y), lay.words[i], font=f, fill=(236, 186, 86, 235), direction="rtl", language="ar",
                        stroke_width=max(4, int(lay.asize * 0.13)), stroke_fill=(236, 186, 86, 235))
                col = (255, 247, 228, 255)
            elif done_all or i < hi:
                col = (255, 255, 255, 240)
            else:
                col = (255, 255, 255, 110)
            d.text((x - w, y), lay.words[i], font=f, fill=col, direction="rtl", language="ar")
            x -= w + sp
        y += lay.lh
    y += 50
    for line in lay.elines:
        d.text((W // 2, y), line, font=lay.ef, fill=(246, 238, 222, 240), anchor="ma")
        y += lay.eh
    img = base.copy()
    img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(9)))
    sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sh.putalpha(txt.getchannel("A").point(lambda v: int(v * 0.65)).filter(ImageFilter.GaussianBlur(6)))
    img.alpha_composite(sh)
    img.alpha_composite(txt)
    return img



def surah_ar(n):
    m = meta(n)
    return m.get("ar") or m.get("name") or ""



def norm_name(s):
    s = re.split(r"\s+[l|]\s+|\|", s or "")[0]          # "Name l الاسم" → "Name"
    return re.sub(r"[^a-z\u0621-\u064A]", "", s.lower())


def reciter_videos(conn, artist):
    key = norm_name(artist)
    rows = conn.execute("SELECT id, artist, file_path FROM track WHERE media_type = 'video'").fetchall()
    return [r["file_path"] for r in rows if key and norm_name(r["artist"]) == key and os.path.exists(r["file_path"])]


def scenery_files():
    if not os.path.isdir(SCENERY):
        return []
    return [os.path.join(SCENERY, f) for f in os.listdir(SCENERY) if f.lower().endswith((".mp4", ".mov", ".webm"))]


PEXELS_QUERIES = ["kaaba mecca", "masjid al haram", "mecca night", "madinah mosque", "mosque", "mosque night",
                  "london skyline night", "new york skyline night", "dubai skyline night", "istanbul mosque",
                  "city night aerial", "mosque sunset"]


def fetch_pexels(n=24):
    key = os.environ.get("PEXELS_API_KEY")
    if not key:
        print("Set PEXELS_API_KEY in .env (free from pexels.com/api) to download scenery.")
        return
    os.makedirs(SCENERY, exist_ok=True)
    have = {f.split("_")[1] for f in os.listdir(SCENERY) if f.startswith("pexels_")}
    got = 0
    for q in random.sample(PEXELS_QUERIES, len(PEXELS_QUERIES)):
        url = "https://api.pexels.com/videos/search?" + urllib.parse.urlencode(
            {"query": q, "orientation": "landscape", "size": "medium", "per_page": 15})
        try:
            req = urllib.request.Request(url, headers={"Authorization": key, "User-Agent": "quran-clips"})
            data = json.load(urllib.request.urlopen(req, timeout=30))
        except Exception as e:
            print("Pexels:", e); continue
        taken = 0
        for v in data.get("videos", []):
            if str(v["id"]) in have or v.get("duration", 0) < 12:
                continue
            files = [f for f in v["video_files"] if 1280 <= (f.get("width") or 0) <= 1920 and f["width"] > (f.get("height") or 0)]
            if not files:
                continue
            f = max(files, key=lambda x: x["width"])
            dest = os.path.join(SCENERY, f"pexels_{v['id']}_{re.sub(r'[^a-z]+', '-', q)}.mp4")
            try:
                req = urllib.request.Request(f["link"], headers={"User-Agent": "quran-clips"})
                with urllib.request.urlopen(req, timeout=120) as r, open(dest + ".part", "wb") as o:
                    shutil.copyfileobj(r, o)
                os.replace(dest + ".part", dest)
                have.add(str(v["id"])); got += 1
                print(f"  scenery: {os.path.basename(dest)}")
            except Exception as e:
                print("  download failed:", e)
            if got >= n:
                return
            taken += 1
            if taken >= 2:                           # two per search, for variety
                break


# (search, words that must be in the video's tags for it to count)
PIXABAY_QUERIES = [
    ("kaaba", "kaaba mecca makkah"), ("mecca", "kaaba mecca makkah haram"), ("medina mosque", "medina madinah mosque"),
    ("mosque night", "mosque"), ("mosque sunset", "mosque"), ("istanbul mosque", "mosque istanbul"),
    ("london night", "london"), ("new york skyline night", "york manhattan skyline"),
    ("dubai night", "dubai"), ("city skyline night", "skyline city")]
UNWANTED = re.compile(r"\b(woman|women|girl|girls|model|couple|dance|dancing|party|bikini|bar|club|alcohol|beer|wine|"
                      r"church|cathedral|christmas|temple|buddha|cartoon|animation|animated|3d|render|ai generated|"
                      r"ai-generated|logo|text)\b", re.I)


def fetch_pixabay(n=16):
    """A small, varied set of shots. Pixabay doesn't allow mass downloading, so this runs only
    when asked, takes at most two per search, and keeps search results for 24 hours."""
    key = os.environ["PIXABAY_API_KEY"]
    os.makedirs(SCENERY, exist_ok=True)
    cache_file = os.path.join(OUT, "pixabay_cache.json")
    try:
        cache = json.load(open(cache_file))
    except Exception:
        cache = {}
    have = {f.split("_")[1] for f in os.listdir(SCENERY) if f.startswith("pixabay_")}
    got = 0
    for q, need in PIXABAY_QUERIES:                  # Makkah, Madinah and mosques first
        if got >= n:
            break
        hit = cache.get(q)
        if not hit or time.time() - hit[0] > 24 * 3600:
            url = "https://pixabay.com/api/videos/?" + urllib.parse.urlencode(
                {"key": key, "q": q, "video_type": "film", "safesearch": "true", "min_width": 1280, "per_page": 30})
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "quran-clips"})
                hits = json.load(urllib.request.urlopen(req, timeout=30)).get("hits", [])
            except urllib.error.HTTPError as e:
                # never print the address: it has the key in it
                print(f"  Pixabay refused the search ({e.code}): {e.read().decode(errors='replace')[:120]}")
                if e.code in (400, 401, 403):
                    print("  Check PIXABAY_API_KEY in .env."); return
                if e.code == 429:
                    return
                continue
            except Exception as e:
                print(f"  Pixabay search failed: {type(e).__name__}"); continue
            hit = cache[q] = [time.time(), [{k: v.get(k) for k in ("id", "tags", "duration", "videos", "isAiGenerated")} for v in hits]]
            json.dump(cache, open(cache_file, "w"))
        taken = 0
        for v in hit[1]:
            tags = (v.get("tags") or "").lower()
            if (str(v["id"]) in have or (v.get("duration") or 0) < 8 or v.get("isAiGenerated") or UNWANTED.search(tags)
                    or not any(w in tags for w in need.split())):
                continue
            files = [f for f in (v.get("videos") or {}).values() if f.get("url") and f.get("height")
                     and 1280 <= f["width"] <= 1920 and f["width"] > f["height"]]
            if not files:
                continue
            f = max(files, key=lambda x: x["width"])
            dest = os.path.join(SCENERY, f"pixabay_{v['id']}_{re.sub(r'[^a-z]+', '-', q)}.mp4")
            try:
                req = urllib.request.Request(f["url"], headers={"User-Agent": "quran-clips"})
                with urllib.request.urlopen(req, timeout=180) as r, open(dest + ".part", "wb") as o:
                    shutil.copyfileobj(r, o)
                os.replace(dest + ".part", dest)
            except Exception as e:
                print("  download failed:", type(e).__name__); continue
            have.add(str(v["id"])); got += 1; taken += 1
            print(f"  scenery: {os.path.basename(dest)}", flush=True)
            if taken >= 2 or got >= n:
                break
    print(f"Downloaded {got} scenery clips (from Pixabay).", flush=True)


def fetch_scenery():
    if os.environ.get("PIXABAY_API_KEY"):
        fetch_pixabay()
    elif os.environ.get("PEXELS_API_KEY"):
        fetch_pexels()
    else:
        print("To download scenery, add PIXABAY_API_KEY to .env (free: sign up, then pixabay.com/api/docs).")


_sources = None


def source_of(path):
    """The download's source id (yt:…, mp3quran:…) stored in the file's tags, cached."""
    global _sources
    cache = os.path.join(OUT, "sources.json")
    if _sources is None:
        try:
            _sources = json.load(open(cache))
        except Exception:
            _sources = {}
        try:                                         # the downloader has already read most of them
            for p, e in json.load(open(os.path.join(DATA, "fetch", "library_index.json"))).items():
                _sources.setdefault(p, [e["mtime"], e.get("src")])
        except Exception:
            pass
    try:
        mt = int(os.path.getmtime(path))
    except OSError:
        return None
    hit = _sources.get(path)
    if hit and hit[0] == mt:
        return hit[1]
    src = None
    try:
        from mutagen import File
        f = File(path)
        if f is not None and f.tags is not None:
            if path.lower().endswith(".mp3"):
                vals = [" ".join(map(str, fr.text)) for fr in f.tags.getall("COMM")]
            else:
                v = f.tags.get("\xa9cmt") or []
                vals = [str(x) for x in (v if isinstance(v, list) else [v])]
            for v in vals:
                m = re.search(r"\b((?:yt|mp3quran|ia|url):\S+)", v)
                if m:
                    src = m.group(1); break
    except Exception:
        pass
    _sources[path] = [mt, src]
    return src


def save_sources():
    if _sources is not None:
        try:
            json.dump(_sources, open(os.path.join(OUT, "sources.json"), "w"))
        except OSError:
            pass


_video_by_source = None


def paired_video(conn, row):
    """The video of this very recording (same YouTube upload), so its picture is in sync with the
    audio's ayah timings: the reciter on screen, lips matching the highlighted words."""
    global _video_by_source
    if _video_by_source is None:
        _video_by_source = {}
        for r in conn.execute("SELECT file_path FROM track WHERE media_type = 'video'"):
            if os.path.exists(r["file_path"]):
                src = source_of(r["file_path"])
                if src:
                    _video_by_source[src] = r["file_path"]
        save_sources()
    src = source_of(row["file_path"])
    return _video_by_source.get(src) if src else None


def really_moves(path, start, end):
    """True if the video shows real footage in this part: not a still picture, slideshow or black screen."""
    size = 160 * 90
    moving = 0
    for f in (0.15, 0.5, 0.85):
        r = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", f"{start + (end - start) * f:.2f}", "-i", path,
                            "-t", "0.7", "-vf", "fps=5,scale=160:90,format=gray", "-f", "rawvideo", "-"],
                           capture_output=True)
        fr = [r.stdout[i:i + size] for i in range(0, len(r.stdout) - size + 1, size)]
        if len(fr) < 2 or sum(fr[0]) / size < 14:     # unreadable or black
            continue
        changed = sum(1 for a, b in zip(fr[0], fr[-1]) if abs(a - b) > 12) / size
        moving += changed >= 0.0025
    return moving >= 2


_marked = None


def has_marks(path, start, end):
    """True if this part of the video has writing or a logo burned in (subtitles, a channel's
    name). Such videos are somebody's finished edit, so they are left alone, not covered up."""
    global _marked
    cache = os.path.join(OUT, "marked.json")
    if _marked is None:
        try:
            _marked = json.load(open(cache))
        except Exception:
            _marked = {}
    mt = int(os.path.getmtime(path))
    if _marked.get(path) == mt:
        return True
    import numpy as np
    work = tempfile.mkdtemp(prefix="marks-")
    try:
        shots, reads = [], []
        for k in range(6):
            f = os.path.join(work, f"{k}.png")
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", f"{start + (end - start) * (k + .5) / 6:.2f}",
                            "-i", path, "-frames:v", "1", "-vf", "scale=1600:-2", f], capture_output=True)
            if not os.path.exists(f):
                continue
            shots.append(np.asarray(Image.open(f).convert("L").resize((480, 270)), dtype=np.int16))
            words = set()
            for lang in ("eng", "ara"):
                r = subprocess.run(["tesseract", f, "-", "-l", lang, "--psm", "11", "tsv"],
                                   capture_output=True, text=True)
                if r.returncode:
                    raise RuntimeError("tesseract: " + r.stderr[-200:])
                for line in r.stdout.splitlines()[1:]:
                    c = line.split("\t")
                    w = re.sub(r"[^A-Za-z\u0621-\u064A]", "", c[-1]) if len(c) == 12 else ""
                    if len(w) >= 3 and float(c[10]) >= 60:
                        words.add(w.lower())
            reads.append(words)
        if len(shots) < 3:
            return True                                  # unreadable: don't use it
        seen = [w for r in reads for w in r]
        text = sum(1 for r in reads if len(r) >= 2) >= 2 or any(seen.count(w) >= 3 for w in set(seen))
        # a logo without readable writing: a small patch that never changes while the scene does
        a = np.stack(shots)
        still = (a.max(0) - a.min(0)) < 16
        m = a.mean(0)
        edge = np.maximum(np.abs(np.diff(m, axis=0, prepend=m[:1])), np.abs(np.diff(m, axis=1, prepend=m[:, :1]))) > 22
        logo = still.mean() < 0.35 and (still & edge)[:, :].sum() > 60
        if text or logo:
            _marked[path] = mt
            json.dump(_marked, open(cache, "w"))
        return bool(text or logo)
    finally:
        shutil.rmtree(work, ignore_errors=True)


SHOT = 11.0                       # seconds of each scenery shot


def background_input(video, dur, start=0.0):
    """(ffmpeg inputs, how many, filter ending in [bg], style name). `video` is the recording's
    own clean footage; without it, a sequence of scenery shots that dissolve into each other."""
    grade = (f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,fps=30,"
             f"eq=saturation=0.78:contrast=1.06:brightness=-0.02,"
             f"colorbalance=rs=0.06:gs=0.02:bs=-0.06:rm=0.05:gm=0.01:bm=-0.05")
    if video:
        return (["-ss", f"{max(0, start - 0.15):.3f}", "-t", f"{dur:.3f}", "-i", video], 1,
                f"[0:v]{grade},vignette=PI/5[bg]", "reciter")
    files = scenery_files()
    if not files:
        return None
    n = max(1, int(-(-(dur - 1) // (SHOT - 1))))      # shots needed, with 1 s dissolves
    order = []
    while len(order) < n:
        more = random.sample(files, len(files))
        if order and len(more) > 1 and more[0] == order[-1]:
            more.append(more.pop(0))
        order += more
    inputs, graph = [], []
    for k, f in enumerate(order[:n]):
        total = probe_duration(f)
        if total > SHOT + 1:
            inputs += ["-ss", f"{random.uniform(0, total - SHOT - 0.5):.2f}", "-t", str(SHOT), "-i", f]
        else:
            inputs += ["-stream_loop", "-1", "-t", str(SHOT), "-i", f]
        graph.append(f"[{k}:v]{grade},settb=AVTB,setpts=PTS-STARTPTS,format=yuv420p[s{k}]")
    last = "s0"
    for k in range(1, n):
        graph.append(f"[{last}][s{k}]xfade=transition=fade:duration=1:offset={k * (SHOT - 1):.2f}[x{k}]")
        last = f"x{k}"
    graph.append(f"[{last}]vignette=PI/5[bg]")
    return inputs, n, ";".join(graph), "scenery"


# ── one clip ────────────────────────────────────────────────────────────
def hashtags(s, reciter):
    m = meta(s)
    name = re.sub(r"[^A-Za-z]", "", m["tr"])
    rtag = re.sub(r"[^A-Za-z]", "", reciter.split(" l ")[0].split("|")[0].title())
    tags = ["#quran", "#quranrecitation", f"#surah{name.lower()}", "#islam", "#muslim", "#quranverses"]
    if rtag and 3 < len(rtag) < 30:
        tags.insert(2, "#" + rtag.lower())
    tags += random.sample(["#islamicreminders", "#beautifulrecitation", "#qurantranslation",
                           "#allah", "#deen", "#tilawah"], 2)
    return " ".join(tags)


def caption(s, a_from, a_to, reciter, share_id):
    m = meta(s)
    en = clean_en(surah(s)["si"][a_from - 1])
    hook = en if len(en) <= 110 else en[:107].rsplit(" ", 1)[0] + "…"
    ref = f"{s}:{a_from}" + (f"-{a_to}" if a_to != a_from else "")
    link = f"{SITE_URL}/t/{share_id}" if share_id else SITE_URL
    return (f"“{hook}”\n\nSurah {m['tr']} ({m['en']}) {ref} — {reciter}\n"
            f"Full recitation with read-along: {link}\n\n{hashtags(s, reciter)}")


def blend_frames(work, a, b, n0, base, steps=4, step=0.05):
    """Between two ayat: the old one fades out, then the new one fades in."""
    ia, ib = Image.open(a), Image.open(b)
    out = []
    for k, (x, y, f) in enumerate([(ia, base, (i + 1) / (steps + 1)) for i in range(steps)] +
                                  [(base, ib, (i + 1) / (steps + 1)) for i in range(steps)]):
        p = os.path.join(work, f"x{n0:04d}_{k}.png")
        Image.blend(x, y, f).save(p, compress_level=1)
        out.append((p, step))
    return out


def make_clip(conn, row, seg, video, dry=False, sample=False):
    start, end, run = seg
    s, a_from, a_to = run[0][0], run[0][1], run[-1][1]
    reciter = known_reciter(row["artist"] or "") or known_reciter(row["name"] or "")   # proper spelling
    dur = end - start + 0.6
    ref = f"{s}:{a_from}-{a_to}"
    print(f"#{row['id']} {reciter}: {ref} ({dur:.0f}s)", flush=True)
    if dry:
        return None
    os.makedirs(CLIPS, exist_ok=True)
    work = tempfile.mkdtemp(prefix="clip-")
    try:
        base = static_layer(s, a_from, a_to, reciter)
        reciter_title = reciter if re.match(r"(?i)(shaykh|sheikh|imam|qari)\b", reciter) else "Shaykh " + reciter
        # one overlay picture per highlighted word, each shown until the next word starts
        frames = []                                  # (path, seconds)
        n = 0
        for (sj, aj, tj, tend, wtimes) in run:
            lay = Layout(sj, aj)
            first_of_ayah = len(frames)
            nw = len(lay.words) - 1                  # without the ayah number
            times = None
            if wtimes and len(wtimes) == nw and sum(1 for x in wtimes if x is not None) >= nw * 0.6:
                times, last = [], tj
                for x in wtimes:                     # fill gaps, keep increasing
                    last = max(last, x if x is not None else last)
                    times.append(last)
            states = [(tj, -1, False)] if not times or times[0] > tj + 0.05 else []
            if times:
                states += [(t, i, False) for i, t in enumerate(times)]
            else:
                states = [(tj, -1, True)]
            for k, (t, hi, all_) in enumerate(states):
                t_next = states[k + 1][0] if k + 1 < len(states) else tend
                secs = max(0.04, t_next - t)
                img = ayah_layer(base, lay, hi, all_, sj, reciter_title)
                p = os.path.join(work, f"f{n:04d}.png")
                img.save(p, compress_level=1)
                frames.append((p, secs)); n += 1
            if first_of_ayah > 0 and frames[first_of_ayah - 1][1] > 0.6:
                # fade from the last ayah into this one, taken out of the previous ayah's tail
                prev, ps = frames[first_of_ayah - 1]
                fade = blend_frames(work, prev, frames[first_of_ayah][0], n, base)
                frames[first_of_ayah - 1] = (prev, ps - sum(x[1] for x in fade))
                frames[first_of_ayah:first_of_ayah] = fade
        # a short tail so the last word stays a moment
        frames[-1] = (frames[-1][0], frames[-1][1] + 0.6)
        with open(os.path.join(work, "ov.txt"), "w") as fo:
            fo.write("ffconcat version 1.0\n")
            for p, secs in frames:
                fo.write(f"file '{p}'\nduration {secs:.3f}\n")
            fo.write(f"file '{frames[-1][0]}'\n")

        bg_in, n_bg, bg_graph, used = background_input(video, dur, start)
        audio_in = [] if video else ["-ss", f"{max(0, start - 0.15):.3f}", "-t", f"{dur:.3f}", "-i", row["file_path"]]
        a_map = "0:a" if video else f"{n_bg + 1}:a"
        fade_out = max(0, dur - 0.7)
        cid = hashlib.sha1(f"{row['id']}-{ref}-{time.time()}".encode()).hexdigest()[:10]
        out = os.path.join(OUT, "sample.mp4") if sample else os.path.join(CLIPS, f"{cid}.mp4")
        cmd = (["nice", "-n", "15", "ffmpeg", "-hide_banner", "-loglevel", "error", "-y"] + bg_in +
               ["-f", "concat", "-safe", "0", "-i", os.path.join(work, "ov.txt")] + audio_in +
               ["-filter_complex",
                f"{bg_graph};[{n_bg}:v]fps=30,format=rgba[ov];[bg][ov]overlay=0:0:format=auto,"
                f"fade=t=in:st=0:d=0.4,fade=t=out:st={fade_out:.2f}:d=0.6,format=yuv420p[v];"
                f"[{a_map}]afade=t=in:st=0:d=0.25,afade=t=out:st={fade_out:.2f}:d=0.6,"
                f"loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100[a]",
                "-map", "[v]", "-map", "[a]", "-t", f"{dur:.3f}",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-maxrate", "5M", "-bufsize", "10M", "-profile:v", "high",
                "-threads", "2", "-r", "30", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", out])
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0 or not os.path.exists(out):
            print("  ffmpeg failed:", r.stderr[-800:])
            return None
        thumb = out[:-4] + ".jpg"
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{min(4.0, dur / 3):.2f}",
                        "-i", out, "-frames:v", "1"] + ([] if sample else ["-vf", "scale=360:-2"]) + ["-q:v", "3", thumb])
        cap = caption(s, a_from, a_to, reciter, row["share_id"])
        if sample:
            print(f"  → sample: {out} and sample.jpg ({used} background)\n\n{cap}", flush=True)
            return out
        conn.execute("""INSERT INTO tiktok_clip (created_at, track_id, surah, ayah_from, ayah_to, reciter, style,
                        file, thumb, duration, caption, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,'bank')""",
                     (datetime.now(timezone.utc).replace(tzinfo=None).isoformat(" "), row["id"], s, a_from, a_to, reciter, used,
                      os.path.basename(out), os.path.basename(thumb) if os.path.exists(thumb) else None,
                      round(dur, 2), cap))
        conn.commit()
        print(f"  → {os.path.basename(out)} ({used} background)", flush=True)
        return out
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--count", type=int, default=3)
    ap.add_argument("--style", choices=["reciter", "scenery", "any"], default="any")
    ap.add_argument("--reciter")
    ap.add_argument("--surah", type=int)
    ap.add_argument("--track", type=int)
    ap.add_argument("--get-scenery", "--pexels", dest="get_scenery", action="store_true",
                    help="download a small set of free scenery first (PIXABAY_API_KEY)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--sample", action="store_true",
                    help="make one clip to data/tiktok/sample.mp4 (+ sample.jpg) to check the look; not added to the bank")
    args = ap.parse_args()
    if args.sample:
        args.count = 1

    lock = os.path.join(OUT, ".making")
    os.makedirs(OUT, exist_ok=True)
    if os.path.exists(lock) and time.time() - os.path.getmtime(lock) < 3 * 3600:
        print("Clips are already being made."); return 1
    open(lock, "w").write(str(os.getpid()))
    try:
        if args.get_scenery:
            fetch_scenery()
        conn = db()
        used = {(r["track_id"], r["surah"], r["ayah_from"]) for r in conn.execute("SELECT track_id, surah, ayah_from FROM tiktok_clip")}
        recent = [r["reciter"] for r in conn.execute("SELECT reciter FROM tiktok_clip ORDER BY id DESC LIMIT 10")]
        pool = []
        for row in candidates(conn, args):
            segs = [sg for sg in segments(row, args) if (row["id"], sg[2][0][0], sg[2][0][1]) not in used]
            if segs and os.path.exists(row["file_path"]):
                pool.append((row, segs))
        if not pool:
            print("No reliably synced recitations by reciters on the list yet (the aligner fills these in)."); return 2 if args.sample else 0
        made = 0
        random.shuffle(pool)
        # different reciters first, ones not used lately before the rest
        pool.sort(key=lambda p: recent.count(re.split(r"\s+[l|]\s+", p[0]["artist"] or "")[0].strip()))
        if args.style != "scenery":                  # recordings we have the video of come first
            pool.sort(key=lambda p: paired_video(conn, p[0]) is None)
            if args.style == "reciter":
                pool = [p for p in pool if paired_video(conn, p[0])] or pool
        seen, looked = set(), 0
        passes = {"reciter": ["video"], "scenery": ["scenery"], "any": ["video", "scenery"]}[args.style]
        for kind in passes:                          # clean footage of the reciter first, then scenery
            if kind == "scenery" and not scenery_files():
                break
            for row, segs in pool:
                if made >= args.count or (kind == "video" and looked >= MAX_LOOKS):
                    break
                if row["artist"] in seen and len(pool) > args.count:
                    continue
                seg = min(random.sample(segs, min(12, len(segs))), key=lambda sg: abs((sg[1] - sg[0]) - IDEAL))
                video = None
                if kind == "video":
                    video = paired_video(conn, row)
                    if not video:
                        continue
                    looked += 1
                    why = ("still picture" if not really_moves(video, seg[0], seg[1]) else
                           "has subtitles or a logo" if has_marks(video, seg[0], seg[1]) else None)
                    if why:
                        print(f"  not used, {why}: {os.path.basename(video)}", flush=True)
                        continue
                if make_clip(conn, row, seg, video, args.dry_run, args.sample) or args.dry_run:
                    made += 1; seen.add(row["artist"])
        print(f"Made {made} clip(s).")
        if not made:
            print("No clean footage of a reciter was found (moving, with no subtitles or logos)."
                  if args.style != "scenery" else "No scenery to use.")
            if not scenery_files():
                print("For scenery backgrounds, add PIXABAY_API_KEY to .env (free, pixabay.com/api/docs), "
                      "or put .mp4 files in data/tiktok/scenery, and run this again.")
            return 2
        return 0
    finally:
        try:
            os.remove(lock)
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())
