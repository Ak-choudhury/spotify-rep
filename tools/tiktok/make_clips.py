#!/usr/bin/env python3
"""Make vertical (9:16) TikTok clips from recitations that are synced word by word.

Each clip: a few ayat (10–58 s) of one reciter, over footage of that reciter or over
scenery, with the Arabic highlighted word by word as it is recited, the English meaning,
surah / ayah / reciter, and the website at the top. Finished clips go into the "bank"
(table tiktok_clip) where the admin panel shows them for posting.

Runs inside the quran-app container (it has ffmpeg and the library mounted):
    docker exec quran-app python -m tools.tiktok.make_clips --count 5
Options: --style reciter|scenery|any  --reciter NAME  --surah N  --track ID  --dry-run
Scenery: put portrait or landscape .mp4 files in data/tiktok/scenery/, or run with
--pexels (needs PEXELS_API_KEY in .env) to download free-licence nature footage.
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
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from PIL import Image, ImageDraw, ImageFilter, ImageFont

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

W, H = 1080, 1920
SAFE_X = 90                     # TikTok's buttons sit on the right, caption at the bottom
TEXT_W = W - 2 * SAFE_X - 40
MIN_SECS, MAX_SECS, TARGET = 10, 58, 35
ARABIC = re.compile(r"[\u0621-\u064A\u0671-\u06D3]")
GOLD, WHITE = (255, 212, 96, 255), (255, 255, 255, 255)
DIM = (255, 255, 255, 150)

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
           AND timings_source IN ('auto', 'manual') AND ayah_timings IS NOT NULL AND ayah_timings != ''"""
    p = []
    if args.track:
        q += " AND id = ?"; p.append(args.track)
    if args.reciter:
        q += " AND artist LIKE ?"; p.append(f"%{args.reciter}%")
    return conn.execute(q, p).fetchall()


def segments(row, args):
    """Runs of consecutive ayat in one surah lasting MIN..MAX seconds: (start, end, [entries])."""
    try:
        tl = json.loads(row["ayah_timings"])
        wt = json.loads(row["word_timings"]) if row["word_timings"] else [None] * len(tl)
    except ValueError:
        return []
    if len(wt) != len(tl):
        wt = [None] * len(tl)
    out = []
    for i in range(len(tl) - 1):
        s, a, t = tl[i]
        if args.surah and s != args.surah:
            continue
        run = []
        for j in range(i, len(tl) - 1):
            sj, aj, tj = tl[j]
            if sj != s or aj != a + (j - i) or tl[j + 1][2] <= tj:
                break
            run.append((sj, aj, tj, tl[j + 1][2], wt[j]))
            dur = tl[j + 1][2] - t
            if dur > MAX_SECS:
                run.pop()
                break
            if dur >= MIN_SECS:
                out.append((t, tl[j + 1][2], list(run)))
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


def font(name, size):
    k = (name, size)
    if k not in _fonts:
        f = ImageFont.truetype(font_file(name), size, layout_engine=ImageFont.Layout.RAQM)
        if name == "inter-var":
            try:
                f.set_variation_by_axes([650 if size >= 44 else 500])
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
    """Sizes for one ayah, chosen so the Arabic and English both fit."""

    def __init__(self, s, a):
        self.words = ayah_words(s, a) + ["\u06DD" + ar_digits(a)]
        self.en = clean_en(surah(s)["si"][a - 1])
        for size in (88, 80, 72, 64, 58, 52, 46, 42, 38):
            f = font("amiri-quran", size)
            lines = wrap_ar(self.words, f, TEXT_W)
            if len(lines) <= 6:
                break
        self.af, self.alines, self.asize = f, lines, size
        for es in (44, 40, 36, 33, 30, 27, 24):
            ef = font("inter-var", es)
            el = wrap_en(self.en, ef, TEXT_W)
            if len(el) <= 6:
                break
        self.ef, self.elines, self.esize = ef, el, es


def static_layer(s, a_from, a_to, reciter):
    """Shade, site at the top, surah and reciter: the parts that don't change."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    shade = Image.new("L", (1, H))
    for y in range(H):                       # darker behind the text, lighter in the middle third
        v = 0.50 + 0.28 * (1 - min(1, abs(y - H * 0.47) / (H * 0.5)))
        if y < 360:
            v = max(v, 0.62 - y / 360 * 0.2)
        if y > H - 520:
            v = max(v, 0.5 + (y - (H - 520)) / 520 * 0.3)
        shade.putpixel((0, y), int(255 * min(0.86, v)))
    img.putalpha(shade.resize((W, H)))
    d = ImageDraw.Draw(img)

    # the website, at the top
    f = font("inter-var", 46)
    tw = f.getlength(SITE_HOST)
    icon = Image.open(os.path.join(STATIC, "img", "icon-192.png")).convert("RGBA").resize((60, 60), Image.LANCZOS)
    pill_w = int(tw + 60 + 28 + 64)
    x0, y0 = (W - pill_w) // 2, 170
    d.rounded_rectangle((x0, y0, x0 + pill_w, y0 + 92), radius=46, fill=(10, 30, 24, 210),
                        outline=(47, 185, 138, 255), width=3)
    img.alpha_composite(icon, (x0 + 26, y0 + 16))
    d.text((x0 + 26 + 60 + 18, y0 + 46), SITE_HOST, font=f, fill=WHITE, anchor="lm")
    sf = font("inter-var", 30)
    d.text((W // 2, y0 + 126), "Full recitation & read-along on the website", font=sf, fill=(255, 255, 255, 200), anchor="mm")

    # surah, ayat and reciter, above TikTok's caption area
    m = meta(s)
    ref = f"{s}:{a_from}" + (f"-{a_to}" if a_to != a_from else "")
    f1, f2 = font("inter-var", 44), font("inter-var", 34)
    d.text((W // 2, H - 560), f"Surah {m['tr']} · {ref}", font=f1, fill=WHITE, anchor="mm")
    d.text((W // 2, H - 505), reciter, font=f2, fill=(255, 255, 255, 215), anchor="mm")
    return img


def ayah_layer(base, lay, hi, done_all=False):
    """The ayah with word `hi` highlighted (-1: none yet). Words before it are white,
    after it dimmed; done_all lights everything (ayah-level timing only)."""
    img = base.copy()
    d = ImageDraw.Draw(img)
    f = lay.af
    lh = int(lay.asize * 1.75)
    eh = int(lay.esize * 1.35)
    block = len(lay.alines) * lh + 90 + len(lay.elines) * eh
    top = int(H * 0.50 - block / 2)
    sp = ar_len(f, " ")
    y = top
    for line in lay.alines:
        widths = [ar_len(f, lay.words[i]) for i in line]
        total = sum(widths) + sp * (len(line) - 1)
        x = W / 2 + total / 2                         # right to left
        for i, w in zip(line, widths):
            if done_all:
                col = WHITE
            elif i == hi:
                col = GOLD
            elif i < hi:
                col = WHITE
            else:
                col = DIM
            if i == len(lay.words) - 1:               # the ayah number
                col = (231, 199, 122, 220)
            d.text((x - w, y), lay.words[i], font=f, fill=col, direction="rtl", language="ar",
                   stroke_width=2, stroke_fill=(0, 0, 0, 110))
            x -= w + sp
        y += lh
    y += 90
    for line in lay.elines:
        d.text((W // 2, y), line, font=lay.ef, fill=(255, 255, 255, 230), anchor="ma",
               stroke_width=1, stroke_fill=(0, 0, 0, 120))
        y += eh
    return img


def progress(img, frac):
    d = ImageDraw.Draw(img)
    y = H - 450
    d.rounded_rectangle((SAFE_X + 60, y, W - SAFE_X - 60, y + 8), radius=4, fill=(255, 255, 255, 70))
    x1 = SAFE_X + 60 + int((W - 2 * SAFE_X - 120) * max(0, min(1, frac)))
    if x1 > SAFE_X + 64:
        d.rounded_rectangle((SAFE_X + 60, y, x1, y + 8), radius=4, fill=(47, 185, 138, 255))


# ── backgrounds ─────────────────────────────────────────────────────────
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


PEXELS_QUERIES = ["clouds sky", "mountains", "ocean waves", "rain window", "desert dunes", "forest mist",
                  "night sky stars", "sunset", "waterfall", "snow mountains", "river", "fog trees"]


def fetch_pexels(n=12):
    key = os.environ.get("PEXELS_API_KEY")
    if not key:
        print("Set PEXELS_API_KEY in .env (free from pexels.com/api) to download scenery.")
        return
    os.makedirs(SCENERY, exist_ok=True)
    have = {f.split("_")[1] for f in os.listdir(SCENERY) if f.startswith("pexels_")}
    got = 0
    for q in random.sample(PEXELS_QUERIES, len(PEXELS_QUERIES)):
        url = "https://api.pexels.com/videos/search?" + urllib.parse.urlencode(
            {"query": q, "orientation": "portrait", "size": "medium", "per_page": 10})
        try:
            req = urllib.request.Request(url, headers={"Authorization": key, "User-Agent": "quran-clips"})
            data = json.load(urllib.request.urlopen(req, timeout=30))
        except Exception as e:
            print("Pexels:", e); continue
        for v in data.get("videos", []):
            if str(v["id"]) in have or v.get("duration", 0) < 12:
                continue
            files = [f for f in v["video_files"] if f.get("width") and f["width"] <= 1440 and f.get("height", 0) > f["width"]]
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
            break                                    # one per search, for variety


def background_input(conn, row, style, dur):
    """ffmpeg input args + filter for the background, and the style actually used."""
    cover = (f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
             f"setsar=1,fps=30,eq=saturation=0.92")
    vids = reciter_videos(conn, row["artist"]) if style in ("reciter", "any") else []
    scen = scenery_files() if style in ("scenery", "any") else []
    pick = None
    if style == "any":
        pool = [("reciter", v) for v in vids] + [("scenery", s) for s in scen]
        if vids and scen:                            # half and half
            pool = [p for p in pool if p[0] == random.choice(["reciter", "scenery"])]
        pick = random.choice(pool) if pool else None
    elif vids:
        pick = ("reciter", random.choice(vids))
    elif scen:
        pick = ("scenery", random.choice(scen))
    if pick:
        kind, path = pick
        total = probe_duration(path)
        if total > dur + 2:
            off = random.uniform(min(5, total - dur - 1), max(min(5, total - dur - 1), total - dur - 1))
            return ["-ss", f"{off:.2f}", "-t", f"{dur:.2f}", "-i", path], cover, kind
        if total > 3:                                # short footage: loop it
            return ["-stream_loop", "-1", "-t", f"{dur:.2f}", "-i", path], cover, kind
    # nothing to show: the recitation's picture, blurred, slowly zooming
    img = row["thumbnail_path"] if row["thumbnail_path"] and os.path.exists(row["thumbnail_path"]) \
        else os.path.join(STATIC, "img", "icon-512.png")
    zoom = (f"scale=1600:-2,boxblur=20:2,scale={W * 2}:{H * 2}:force_original_aspect_ratio=increase,"
            f"crop={W * 2}:{H * 2},zoompan=z='min(zoom+0.0006,1.25)':d={int(dur * 30) + 30}:s={W}x{H}:fps=30,"
            f"eq=brightness=-0.08")
    return ["-loop", "1", "-t", f"{dur:.2f}", "-i", img], zoom, "still"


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


def make_clip(conn, row, seg, style, dry=False):
    start, end, run = seg
    s, a_from, a_to = run[0][0], run[0][1], run[-1][1]
    reciter = re.split(r"\s+[l|]\s+", row["artist"] or "")[0].strip() or "Unknown reciter"
    dur = end - start + 0.6
    ref = f"{s}:{a_from}-{a_to}"
    print(f"#{row['id']} {reciter}: {ref} ({dur:.0f}s)", flush=True)
    if dry:
        return None
    os.makedirs(CLIPS, exist_ok=True)
    work = tempfile.mkdtemp(prefix="clip-")
    try:
        base = static_layer(s, a_from, a_to, reciter)
        # one overlay picture per highlighted word, each shown until the next word starts
        frames = []                                  # (path, seconds)
        n = 0
        for (sj, aj, tj, tend, wtimes) in run:
            lay = Layout(sj, aj)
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
                img = ayah_layer(base, lay, hi, all_)
                progress(img, (t - start) / (end - start))
                p = os.path.join(work, f"f{n:04d}.png")
                img.save(p, compress_level=1)
                frames.append((p, secs)); n += 1
        # a short tail so the last word stays a moment
        frames[-1] = (frames[-1][0], frames[-1][1] + 0.6)
        with open(os.path.join(work, "ov.txt"), "w") as fo:
            fo.write("ffconcat version 1.0\n")
            for p, secs in frames:
                fo.write(f"file '{p}'\nduration {secs:.3f}\n")
            fo.write(f"file '{frames[-1][0]}'\n")

        bg_in, bg_vf, used = background_input(conn, row, style, dur)
        fade_out = max(0, dur - 0.7)
        cid = hashlib.sha1(f"{row['id']}-{ref}-{time.time()}".encode()).hexdigest()[:10]
        out = os.path.join(CLIPS, f"{cid}.mp4")
        cmd = (["nice", "-n", "15", "ffmpeg", "-hide_banner", "-loglevel", "error", "-y"] + bg_in +
               ["-f", "concat", "-safe", "0", "-i", os.path.join(work, "ov.txt"),
                "-ss", f"{max(0, start - 0.15):.3f}", "-t", f"{dur:.3f}", "-i", row["file_path"],
                "-filter_complex",
                f"[0:v]{bg_vf}[bg];[1:v]fps=30,format=rgba[ov];[bg][ov]overlay=0:0:format=auto,"
                f"fade=t=in:st=0:d=0.4,fade=t=out:st={fade_out:.2f}:d=0.6,format=yuv420p[v];"
                f"[2:a]afade=t=in:st=0:d=0.25,afade=t=out:st={fade_out:.2f}:d=0.6,"
                f"loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100[a]",
                "-map", "[v]", "-map", "[a]", "-t", f"{dur:.3f}",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-profile:v", "high",
                "-threads", "2", "-r", "30", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", out])
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0 or not os.path.exists(out):
            print("  ffmpeg failed:", r.stderr[-800:])
            return None
        thumb = out[:-4] + ".jpg"
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{min(2.0, dur / 3):.2f}",
                        "-i", out, "-frames:v", "1", "-vf", "scale=360:-2", "-q:v", "4", thumb])
        cap = caption(s, a_from, a_to, reciter, row["share_id"])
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
    ap.add_argument("--pexels", action="store_true", help="download free scenery first (PEXELS_API_KEY)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    lock = os.path.join(OUT, ".making")
    os.makedirs(OUT, exist_ok=True)
    if os.path.exists(lock) and time.time() - os.path.getmtime(lock) < 3 * 3600:
        print("Clips are already being made."); return 1
    open(lock, "w").write(str(os.getpid()))
    try:
        if args.pexels:
            fetch_pexels()
        conn = db()
        used = {(r["track_id"], r["surah"], r["ayah_from"]) for r in conn.execute("SELECT track_id, surah, ayah_from FROM tiktok_clip")}
        recent = [r["reciter"] for r in conn.execute("SELECT reciter FROM tiktok_clip ORDER BY id DESC LIMIT 10")]
        pool = []
        for row in candidates(conn, args):
            segs = [sg for sg in segments(row, args) if (row["id"], sg[2][0][0], sg[2][0][1]) not in used]
            if segs and os.path.exists(row["file_path"]):
                pool.append((row, segs))
        if not pool:
            print("No synced recitations to make clips from yet (the aligner fills these in)."); return 0
        made = 0
        random.shuffle(pool)
        # different reciters first, ones not used lately before the rest
        pool.sort(key=lambda p: recent.count(re.split(r"\s+[l|]\s+", p[0]["artist"] or "")[0].strip()))
        seen = set()
        for row, segs in pool:
            if made >= args.count:
                break
            if row["artist"] in seen and len(pool) > args.count:
                continue
            seg = min(random.sample(segs, min(6, len(segs))), key=lambda sg: abs((sg[1] - sg[0]) - 28))
            if make_clip(conn, row, seg, args.style, args.dry_run) or args.dry_run:
                made += 1; seen.add(row["artist"])
        print(f"Made {made} clip(s).")
        return 0
    finally:
        try:
            os.remove(lock)
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())
