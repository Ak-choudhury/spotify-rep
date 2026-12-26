#!/usr/bin/env python3
"""
Add recitations to the library without duplicates.

Sources
  YouTube videos / playlists   -> mp4 into <library>/videos, plus an mp3 into <library>
                                  unless that recording already exists as audio
  mp3quran.net full Qur'an     -> one mp3 per surah into <library>
  archive.org items / URL lists -> the item's mp3s (e.g. 001.mp3 ... 114.mp3) into <library>

Duplicates are found by what the recording sounds like, not by file name:
  1. every file this tool adds carries its source id in its tags (yt:<id>, mp3quran:<moshaf>:<surah>),
     so renamed files are still recognised;
  2. anything else is compared by audio fingerprint (Chromaprint), after a duration pre-filter,
     so a recording you already had under another name isn't downloaded again.

Run through tools/fetch_media.sh (Docker, no installs needed on the server), e.g.
  bash tools/fetch_media.sh --artist "Mishary Alafasy" "https://www.youtube.com/playlist?list=..."
  bash tools/fetch_media.sh --find-mp3quran "alafasy"
  bash tools/fetch_media.sh --mp3quran 123
  bash tools/fetch_media.sh --artist "Anas Al-Mayman" --archive alfirdwsiy1433_22_201812
  bash tools/fetch_media.sh --artist "Name" --urls data/fetch/list.txt
  bash tools/fetch_media.sh --find-youtube "سلمان المطيري"
"""
import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from reciters import ON_LIST, RECITERS, allowed_reciters, known_reciter, names_match, norm  # noqa: E402

LIB = os.environ.get("LIBRARY", "/music")
VIDEOS = os.path.join(LIB, "videos")
STATE = os.environ.get("STATE_DIR", "/state")
META = os.environ.get("QURAN_META", "/meta.json")

AUDIO_EXTS = {".mp3", ".m4a", ".aac", ".flac", ".wav", ".ogg"}      # same as the app
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}

FP_SECONDS = 180          # fingerprint the first 3 minutes
MATCH = 0.90              # share of matching fingerprint bits that means "same recording"
MAX_SHIFT = 320           # ~40 s of offset allowed (intros, silence)
FRAME = 0.1238            # seconds per Chromaprint value

UA = "Mozilla/5.0 (X11; Linux x86_64) recitation-library-fetcher"


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ── state ─────────────────────────────────────────────────────────────────────

def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


# ── tags ──────────────────────────────────────────────────────────────────────

SRC_RE = re.compile(r"\b(yt:[\w-]{11}|mp3quran:\d+:\d+|ia:[\w.\-]+:[^\s]+|url:[0-9a-f]{12})")


def read_source(path):
    """Source id we stored in the file's comment tag, if any."""
    try:
        if path.lower().endswith(".mp3"):
            from mutagen.id3 import ID3
            for fr in ID3(path).getall("COMM"):
                m = SRC_RE.search(" ".join(map(str, fr.text)))
                if m:
                    return m.group(1)
        else:
            from mutagen import File
            f = File(path)
            if f is not None and f.tags is not None:
                for k in ("\xa9cmt", "comment", "COMMENT", "description"):
                    v = f.tags.get(k)
                    if v:
                        m = SRC_RE.search(" ".join(map(str, v if isinstance(v, list) else [v])))
                        if m:
                            return m.group(1)
    except Exception:
        pass
    return None


def read_artist(path):
    try:
        from mutagen import File
        f = File(path, easy=True)
        if f is not None and f.tags is not None:
            v = f.tags.get("artist") or f.tags.get("albumartist")
            if v:
                return str(v[0]).strip()
    except Exception:
        pass
    return ""


def duration_of(path):
    try:
        from mutagen import File
        f = File(path)
        if f is not None and f.info and f.info.length:
            return float(f.info.length)
    except Exception:
        pass
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                              "-of", "csv=p=0", path], capture_output=True, text=True, timeout=60)
        return float(out.stdout.strip())
    except Exception:
        return 0.0


def tag_mp3(path, title, artist, album, source, cover=None, track=None):
    from mutagen.id3 import ID3, ID3NoHeaderError, TIT2, TPE1, TALB, COMM, APIC, TRCK
    try:
        t = ID3(path)
    except ID3NoHeaderError:
        t = ID3()
    t.delall("COMM")
    t.add(TIT2(encoding=3, text=title))
    t.add(TPE1(encoding=3, text=artist))
    if album:
        t.add(TALB(encoding=3, text=album))
    if track:
        t.add(TRCK(encoding=3, text=str(track)))
    t.add(COMM(encoding=3, lang="eng", desc="source", text=source))
    if cover and os.path.exists(cover):
        t.delall("APIC")
        with open(cover, "rb") as f:
            t.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=f.read()))
    t.save(path, v2_version=3)


def tag_mp4(path, title, artist, album, source, cover=None):
    from mutagen.mp4 import MP4, MP4Cover
    m = MP4(path)
    m["\xa9nam"] = [title]
    m["\xa9ART"] = [artist]
    if album:
        m["\xa9alb"] = [album]
    m["\xa9cmt"] = [source]
    if cover and os.path.exists(cover):
        with open(cover, "rb") as f:
            m["covr"] = [MP4Cover(f.read(), imageformat=MP4Cover.FORMAT_JPEG)]
    m.save()


# ── fingerprints ──────────────────────────────────────────────────────────────

_POP = np.array([bin(i).count("1") for i in range(256)], dtype=np.uint8)


def fingerprint(path):
    out = subprocess.run(["fpcalc", "-raw", "-json", "-length", str(FP_SECONDS), path],
                         capture_output=True, text=True, timeout=300)
    if out.returncode != 0 or not out.stdout.strip():
        return None
    return np.array(json.loads(out.stdout)["fingerprint"], dtype=np.uint32)


def similarity(a, b):
    """Best share of equal bits between two fingerprints over the allowed offsets."""
    if a is None or b is None or len(a) < 100 or len(b) < 100:
        return 0.0
    best = 0.0
    for s in range(-MAX_SHIFT, MAX_SHIFT + 1, 1):
        x, y = (a[s:], b) if s >= 0 else (a, b[-s:])
        n = min(len(x), len(y))
        if n < 160:              # need ~20 s of overlap
            continue
        diff = np.bitwise_xor(x[:n], y[:n]).view(np.uint8)
        sim = 1.0 - _POP[diff].sum() / (n * 32.0)
        if sim > best:
            best = sim
    return best


def fp_encode(fp):
    return base64.b64encode(fp.astype("<u4").tobytes()).decode()


def fp_decode(s):
    return np.frombuffer(base64.b64decode(s), dtype="<u4").astype(np.uint32)


# ── library index ─────────────────────────────────────────────────────────────

class Library:
    """What's already there: duration, our source id, and (lazily) a fingerprint per file."""

    def __init__(self):
        self.path = os.path.join(STATE, "library_index.json")
        self.idx = load_json(self.path, {})
        self.dirty = 0

    def refresh(self):
        seen = set()
        for folder, exts, kind in ((LIB, AUDIO_EXTS, "audio"), (VIDEOS, VIDEO_EXTS, "video")):
            if not os.path.isdir(folder):
                continue
            for name in os.listdir(folder):
                if os.path.splitext(name)[1].lower() not in exts:
                    continue
                p = os.path.join(folder, name)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                seen.add(p)
                e = self.idx.get(p)
                if e and e["size"] == st.st_size and e["mtime"] == int(st.st_mtime):
                    if "artist" not in e:          # index from an older version
                        e["artist"] = read_artist(p)
                        self.dirty += 1
                    continue
                self.idx[p] = {"kind": kind, "size": st.st_size, "mtime": int(st.st_mtime),
                               "dur": duration_of(p), "src": read_source(p), "artist": read_artist(p)}
                self.dirty += 1
                if self.dirty % 200 == 0:
                    log(f"  indexed {self.dirty} files…")
                    self.save()
        for p in list(self.idx):
            if p not in seen:
                del self.idx[p]
        self.save()
        a = sum(1 for e in self.idx.values() if e["kind"] == "audio")
        log(f"Library: {a} audio, {len(self.idx) - a} video")

    def save(self):
        save_json(self.path, self.idx)

    def by_source(self, src, kind):
        for p, e in self.idx.items():
            if e["kind"] == kind and e.get("src") == src:
                return p
        return None

    def add(self, path, kind, src, fp=None):
        st = os.stat(path)
        self.idx[path] = {"kind": kind, "size": st.st_size, "mtime": int(st.st_mtime),
                          "dur": duration_of(path), "src": src}
        if fp is not None:
            self.idx[path]["fp"] = fp_encode(fp)
        self.save()

    def find_same(self, fp, dur, kind):
        """An existing file of this kind that is the same recording, or None."""
        tol = 90 + 0.05 * dur
        cands = [(p, e) for p, e in self.idx.items()
                 if e["kind"] == kind and (not e.get("dur") or abs(e["dur"] - dur) <= tol)]
        cands.sort(key=lambda pe: abs((pe[1].get("dur") or 0) - dur))
        for p, e in cands:
            if "fp" not in e:
                f = fingerprint(p)
                e["fp"] = fp_encode(f) if f is not None else ""
                self.dirty += 1
                if self.dirty % 25 == 0:
                    self.save()
            if not e["fp"]:
                continue
            s = similarity(fp, fp_decode(e["fp"]))
            if s >= MATCH:
                self.save()
                return p, s
        self.save()
        return None, 0.0


# ── helpers ───────────────────────────────────────────────────────────────────

def safe_name(s, limit=140):
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", s or "")
    s = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]+", "", s)   # emoji
    s = re.sub(r"\s+", " ", s).strip(" .-_")
    return (s[:limit].rstrip(" .-_") or "Recitation")


def free_path(folder, base, ext, tag):
    p = os.path.join(folder, base + ext)
    if not os.path.exists(p):
        return p
    return os.path.join(folder, f"{base} [{tag}]{ext}")


def to_mp3(src, dst):
    tmp = dst + ".part.mp3"
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", src, "-vn", "-map", "0:a:0",
                        "-c:a", "libmp3lame", "-q:a", "0", tmp], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip()[-300:])
    shutil.move(tmp, dst)


def audio_quality(path):
    """(kbps, sample rate) of the first audio stream, 0 when unknown."""
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                              "stream=bit_rate,sample_rate:format=bit_rate,duration", "-of", "json", path],
                             capture_output=True, text=True, timeout=60)
        j = json.loads(out.stdout)
        st = (j.get("streams") or [{}])[0]
        br = int(st.get("bit_rate") or 0)
        if not br:   # some containers only report the overall rate
            br = int(j.get("format", {}).get("bit_rate") or 0)
            if path.lower().endswith((".mp4", ".mkv", ".webm")):
                br = 0   # overall rate includes video, can't judge
        return br // 1000, int(st.get("sample_rate") or 0)
    except Exception:
        return 0, 0


def too_poor(path, args):
    """Reason to reject a recording as too low quality for listening and ayah sync, or None."""
    kbps, sr = audio_quality(path)
    if kbps and kbps < args.min_kbps:
        return f"{kbps} kbps"
    if sr and sr < 22050:
        return f"{sr // 1000} kHz sample rate"
    return None


def place(src, dst):
    """Move a finished file into the library (copy then rename, safe on network shares)."""
    tmp = dst + ".part"
    shutil.copyfile(src, tmp)
    os.replace(tmp, dst)


# ── Real footage, not a slideshow? ───────────────────────────────────────────
# At several points through the video, compares frames a split second apart.
# Filmed footage (the reciter, a mosque, anything recorded) always changes a little;
# a still picture, blank page or slideshow doesn't, apart from the odd cut.

CAMERA_POINTS = 6          # places checked per video
CAMERA_MIN_MOVING = 3      # of those, how many must show movement
MOVE_SHARE = 0.0025        # share of pixels that must change (0.25%: enough for a mouth moving)


def _grab(src, t, out, headers=None, count=1, gap=0.4):
    """Save `count` frames starting at t seconds, `gap` seconds apart (f0.png, f1.png, …)."""
    cmd = ["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.1f}"]
    if headers:
        cmd += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in headers.items())]
    cmd += ["-i", src, "-t", f"{gap * count + 0.2:.1f}",
            "-vf", f"fps={1 / gap:.3f},scale=320:-2,format=gray", "-frames:v", str(count), out]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=90)
    except subprocess.TimeoutExpired:
        return []
    if r.returncode != 0:
        return []
    d = os.path.dirname(out)
    stem = os.path.basename(out).split("%")[0]
    return sorted(os.path.join(d, f) for f in os.listdir(d) if f.startswith(stem))


def _moving(frames):
    """Largest share of clearly changed pixels between consecutive frames."""
    import cv2
    imgs = [cv2.GaussianBlur(cv2.imread(f, cv2.IMREAD_GRAYSCALE), (3, 3), 0) for f in frames]
    imgs = [i for i in imgs if i is not None]
    best = 0.0
    for a, b in zip(imgs, imgs[1:]):
        if a.shape != b.shape:
            continue
        best = max(best, float((cv2.absdiff(a, b) > 12).mean()))
    return best


def on_camera(src, duration, headers=None):
    """(True = real footage / False = still image or slideshow / None = couldn't read, places moving)."""
    if not duration or duration <= 0:
        duration = 60
    moving = checked = 0
    with tempfile.TemporaryDirectory() as tmp:
        for i in range(CAMERA_POINTS):
            t = duration * (0.08 + 0.84 * i / max(1, CAMERA_POINTS - 1))
            frames = _grab(src, t, os.path.join(tmp, f"p{i}_%02d.png"), headers, count=3)
            if len(frames) < 2:
                continue
            checked += 1
            if _moving(frames) >= MOVE_SHARE:
                moving += 1
            if moving >= CAMERA_MIN_MOVING:
                return True, moving
            if checked - moving > CAMERA_POINTS - CAMERA_MIN_MOVING:
                return False, moving
    if checked < 3:
        return None, moving
    return moving >= CAMERA_MIN_MOVING, moving


def yt_on_camera(vid, args):
    """Check a YouTube video before downloading it, from a few frames of a low-quality stream."""
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "skip_download": True}
    if args.cookies:
        opts["cookiefile"] = args.cookies
    try:
        with yt_dlp.YoutubeDL(opts) as y:
            info = y.extract_info(f"https://www.youtube.com/watch?v={vid}", download=False)
    except Exception as e:
        if _bot_check(e):
            raise YouTubeBlocked() from None
        return None, 0
    fmts = [f for f in info.get("formats") or []
            if f.get("vcodec") not in (None, "none") and f.get("protocol") in ("https", "http")
            and (f.get("height") or 0) >= 240]
    if not fmts:
        return None, 0
    f = sorted(fmts, key=lambda f: abs((f.get("height") or 0) - 360))[0]
    return on_camera(f["url"], info.get("duration"), f.get("http_headers"))


def check_videos(lib, args):
    """Find still-image / slideshow videos; delete them after you confirm (--remove),
    otherwise move them to videos/_slideshows."""
    aside = os.path.join(VIDEOS, "_slideshows")
    vids = [(p, e) for p, e in lib.idx.items() if e["kind"] == "video"
            and (args.check_videos == "all" or str(e.get("src") or "").startswith("yt:"))]
    log(f"== Checking {len(vids)} videos for real footage (not still images or slideshows)")
    still, kept, unsure = [], 0, 0
    for i, (p, e) in enumerate(sorted(vids), 1):
        if not os.path.exists(p):
            continue
        name = os.path.splitext(os.path.basename(p))[0]
        if not english_or_arabic(name):
            still.append(p)
            log(f"[{i}/{len(vids)}] not English/Arabic: {os.path.basename(p)}")
            continue
        if not is_recitation(name):
            still.append(p)
            log(f"[{i}/{len(vids)}] lecture / talk, not a recitation: {os.path.basename(p)}")
            continue
        ok, _ = on_camera(p, e.get("dur") or duration_of(p))
        if ok is False:
            still.append(p)
            log(f"[{i}/{len(vids)}] still image / slideshow: {os.path.basename(p)}")
        elif ok is None:
            unsure += 1
            log(f"[{i}/{len(vids)}] couldn't read, left alone: {os.path.basename(p)}")
        else:
            kept += 1
    log(f"Videos: {kept} keep, {len(still)} to remove (slideshow / lecture / other language), {unsure} unreadable")
    if not still or args.dry_run:
        return
    delete = False
    if args.remove:
        if args.yes:
            delete = True
        elif sys.stdin.isatty():
            ans = input(f"\nDelete these {len(still)} videos permanently (listed above)? Their mp3s stay. "
                        f"Type 'delete' to confirm, anything else moves them to videos/_slideshows: ")
            delete = ans.strip().lower() == "delete"
    for p in still:
        try:
            if delete:
                os.remove(p)
            else:
                os.makedirs(aside, exist_ok=True)
                shutil.move(p, os.path.join(aside, os.path.basename(p)))
        except OSError as ex:
            log(f"  couldn't {'delete' if delete else 'move'} {os.path.basename(p)}: {ex}")
            continue
        lib.idx.pop(p, None)
    lib.save()
    log(f"{'Deleted' if delete else 'Moved to videos/_slideshows:'} {len(still)} videos")


class YouTubeBlocked(Exception):
    """YouTube wants a sign-in ("confirm you're not a bot")."""


def _bot_check(e):
    m = str(e).lower()
    return "confirm you" in m and "not a bot" in m or "sign in to confirm" in m


BLOCKED_HELP = """
YouTube is blocking this server ("Sign in to confirm you're not a bot").
Nothing is lost: run the same command again after giving it your YouTube cookies:
  1. In Chrome on your PC, add the "Get cookies.txt LOCALLY" extension.
  2. Open a private window, allow the extension there, sign in to youtube.com,
     export cookies.txt, then close the private window.
  3. Copy it to the server:  scp cookies.txt abul@192.168.1.44:~/sites/spotify-rep/spotify-rep/data/fetch/
  4. Add  --cookies /state/cookies.txt  to the command.
"""


# ── YouTube ───────────────────────────────────────────────────────────────────

def youtube(urls, artist, lib, done, args):
    import yt_dlp

    base_opts = {"quiet": True, "no_warnings": True, "noprogress": True, "retries": 10,
                 "fragment_retries": 10, "ignoreerrors": False, "socket_timeout": 30}
    if args.cookies:
        base_opts["cookiefile"] = args.cookies

    for url in urls:
        try:
            with yt_dlp.YoutubeDL({**base_opts, "extract_flat": "in_playlist"}) as y:
                info = y.extract_info(url, download=False)
        except Exception as e:
            if _bot_check(e):
                raise YouTubeBlocked() from None
            log(f"  couldn't read {url}: {str(e)[:150]}")
            continue
        entries = info.get("entries") or [info]
        album = info.get("title") if info.get("entries") else None
        log(f"== {album or info.get('title')}: {len(entries)} video(s)")

        for i, ent in enumerate(entries, 1):
            vid = ent.get("id")
            if not vid:
                continue
            src = f"yt:{vid}"
            title = ent.get("title") or vid
            if title in ("[Private video]", "[Deleted video]"):
                log(f"[{i}] skip {title}")
                continue
            if done.get(src, {}).get("ok") and not args.recheck:
                log(f"[{i}] already done: {title}")
                continue

            have_video = lib.by_source(src, "video")
            have_audio = lib.by_source(src, "audio")
            want_video = not args.audio_only and not have_video
            if not want_video and (have_audio or args.video_only):
                log(f"[{i}] already in library: {title}")
                done[src] = {"ok": True, "title": title, "video": have_video, "audio": have_audio}
                save_json(os.path.join(STATE, "fetched.json"), done)
                continue
            if want_video and args.on_camera:
                seen = done.get(src, {}).get("camera")
                ok, hits = (seen, 0) if seen is not None else yt_on_camera(vid, args)
                if not ok:
                    why = "still image / slideshow" if ok is False else "couldn't check the picture"
                    log(f"[{i}] skip ({why}): {title}")
                    done[src] = {"ok": ok is False, "skipped": why, "camera": ok, "title": title}
                    save_json(os.path.join(STATE, "fetched.json"), done)
                    continue
                done.setdefault(src, {})["camera"] = True
            if args.dry_run:
                log(f"[{i}] would fetch: {title}")
                continue

            with tempfile.TemporaryDirectory(dir=args.tmp) as tmp:
                fmt = ("bv*[ext=mp4][height<=%d]+ba[ext=m4a]/b[ext=mp4][height<=%d]/bv*[height<=%d]+ba/b"
                       % (args.max_height, args.max_height, args.max_height)) if want_video else "ba/b"
                opts = {**base_opts, "format": fmt, "merge_output_format": "mp4",
                        "outtmpl": os.path.join(tmp, "media.%(ext)s"),
                        "writethumbnail": True,
                        "postprocessors": [{"key": "FFmpegThumbnailsConvertor", "format": "jpg"}]}
                try:
                    with yt_dlp.YoutubeDL(opts) as y:
                        full = y.extract_info(f"https://www.youtube.com/watch?v={vid}", download=True)
                except Exception as e:
                    if _bot_check(e):
                        raise YouTubeBlocked() from None
                    log(f"[{i}] FAILED download {title}: {str(e)[:200]}")
                    continue
                title = full.get("title") or title
                who = artist or full.get("artist") or full.get("channel") or full.get("uploader") or "Unknown"
                media = next((os.path.join(tmp, f) for f in os.listdir(tmp)
                              if f.startswith("media.") and not f.endswith((".jpg", ".webp", ".png", ".part"))), None)
                cover = os.path.join(tmp, "media.jpg")
                if not media:
                    log(f"[{i}] FAILED: no file for {title}")
                    continue
                abr = full.get("abr") or 0
                asr = full.get("asr") or 0
                if (abr and abr < args.min_kbps) or (asr and asr < 22050):
                    log(f"[{i}] skipped: low quality audio ({int(abr)} kbps, {int(asr)} Hz): {title}")
                    done[src] = {"ok": True, "skipped": "low quality"}
                    save_json(os.path.join(STATE, "fetched.json"), done)
                    continue
                fp = fingerprint(media)
                dur = float(full.get("duration") or duration_of(media))
                rec = {"ok": True, "title": title}

                # video
                if want_video:
                    same, s = lib.find_same(fp, dur, "video")
                    if same:
                        log(f"[{i}] video already there ({s:.0%} match): {os.path.basename(same)}")
                        rec["video"] = same
                    else:
                        os.makedirs(VIDEOS, exist_ok=True)
                        dst = free_path(VIDEOS, safe_name(title), ".mp4", vid)
                        tag_mp4(media, title, who, album, src, cover)
                        place(media, dst)
                        lib.add(dst, "video", src, fp)
                        rec["video"] = dst
                        log(f"[{i}] + video  {os.path.basename(dst)}")
                else:
                    rec["video"] = have_video

                # audio
                if args.video_only or have_audio:
                    rec["audio"] = have_audio
                else:
                    same, s = lib.find_same(fp, dur, "audio")
                    if same:
                        log(f"[{i}] audio already there ({s:.0%} match): {os.path.basename(same)}")
                        rec["audio"] = same
                    else:
                        dst = free_path(LIB, safe_name(title), ".mp3", vid)
                        part = os.path.join(tmp, "audio.mp3")
                        try:
                            to_mp3(media, part)
                        except RuntimeError as e:
                            log(f"[{i}] FAILED mp3 for {title}: {e}")
                            continue
                        tag_mp3(part, title, who, album, src, cover)
                        place(part, dst)
                        lib.add(dst, "audio", src, fp)
                        rec["audio"] = dst
                        log(f"[{i}] + audio  {os.path.basename(dst)}")

                done[src] = rec
                save_json(os.path.join(STATE, "fetched.json"), done)
            time.sleep(args.pause)


# ── mp3quran.net ──────────────────────────────────────────────────────────────

API = "https://mp3quran.net/api/v3/reciters?language=eng"


def http_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def surah_names():
    try:
        with open(META) as f:
            return {s["n"]: s["tr"] for s in json.load(f)["surahs"]}
    except (OSError, ValueError, KeyError):
        return {}


def find_mp3quran(query):
    q = query.lower()
    for r in http_json(API)["reciters"]:
        if q in r["name"].lower():
            for m in r["moshaf"]:
                print(f"  moshaf {m['id']:>5}  {r['name']} — {m['name']} ({m['surah_total']} surahs)")


def surah_of(filename):
    """Surah number from names like 001.mp3, 002_xyz.mp3 or 'Surah 18'."""
    stem = os.path.splitext(os.path.basename(filename))[0]
    m = re.match(r"^(\d{1,3})(?!\d)", stem)
    if m and 1 <= int(m.group(1)) <= 114:
        return int(m.group(1))
    return None


def fetch_audio(src, url, who, album, label_name, lib, done, args):
    """Download one audio file, skip it if the library already has that recording."""
    names = surah_names()
    n = surah_of(label_name)
    label = f"{n:03d} {names.get(n, '')}".strip() if n else safe_name(os.path.splitext(os.path.basename(label_name))[0])
    if (done.get(src, {}).get("ok") and not args.recheck) or lib.by_source(src, "audio"):
        log(f"[{label}] already in library")
        return
    if args.dry_run:
        log(f"[{label}] would fetch {url}")
        return
    with tempfile.TemporaryDirectory(dir=args.tmp) as tmp:
        part = os.path.join(tmp, "s" + (os.path.splitext(url.split("?")[0])[1] or ".mp3"))
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=120) as r, open(part, "wb") as f:
                shutil.copyfileobj(r, f, 1 << 20)
        except Exception as e:
            log(f"[{label}] FAILED download: {e}")
            return
        bad = too_poor(part, args)
        if bad:
            log(f"[{label}] skipped: low quality ({bad})")
            done[src] = {"ok": True, "skipped": bad}
            save_json(os.path.join(STATE, "fetched.json"), done)
            return
        if not part.lower().endswith(".mp3"):
            conv = os.path.join(tmp, "s.mp3")
            try:
                to_mp3(part, conv)
            except RuntimeError as e:
                log(f"[{label}] FAILED convert: {e}")
                return
            part = conv
        fp = fingerprint(part)
        same, s = lib.find_same(fp, duration_of(part), "audio")
        if same:
            log(f"[{label}] already there ({s:.0%} match): {os.path.basename(same)}")
            done[src] = {"ok": True, "audio": same}
        else:
            title = (f"Surah {names[n]} ({n})" if n in names else f"Surah {n}") if n else label
            dst = free_path(LIB, safe_name(f"{who} - {label}"), ".mp3", re.sub(r"\W", "", src)[-8:])
            tag_mp3(part, title, who, album, src, track=n)
            place(part, dst)
            lib.add(dst, "audio", src, fp)
            done[src] = {"ok": True, "audio": dst}
            log(f"[{label}] + audio  {os.path.basename(dst)}")
        save_json(os.path.join(STATE, "fetched.json"), done)
    time.sleep(args.pause)


def archive_item(item, artist, lib, done, args):
    meta = http_json(f"https://archive.org/metadata/{item}")
    files = meta.get("files") or []
    if not files:
        sys.exit(f"archive.org item {item} not found or empty")
    md = meta.get("metadata", {})
    who = artist or (md.get("creator") if isinstance(md.get("creator"), str) else None) or md.get("title") or item
    # originals only (archive.org also lists its own re-encoded copies)
    audio = [f for f in files if f.get("source") == "original"
             and os.path.splitext(f["name"])[1].lower() in AUDIO_EXTS]
    audio.sort(key=lambda f: (surah_of(f["name"]) or 999, f["name"]))
    log(f"== {who} — archive.org/{item}: {len(audio)} audio files")
    for f in audio:
        url = f"https://archive.org/download/{item}/" + urllib.parse.quote(f["name"])
        fetch_audio(f"ia:{item}:{f['name'].replace(' ', '_')}", url, who, md.get("title"), f["name"], lib, done, args)


def url_list(path, artist, lib, done, args):
    import hashlib
    with open(path) as fh:
        urls = [l.strip() for l in fh if l.strip().startswith(("http://", "https://"))]
    who = artist or "Unknown"
    log(f"== {who} — {len(urls)} links from {os.path.basename(path)}")
    for url in urls:
        src = "url:" + hashlib.sha1(url.encode()).hexdigest()[:12]
        fetch_audio(src, url, who, None, urllib.parse.unquote(url.split("?")[0].rsplit("/", 1)[-1]), lib, done, args)


def find_youtube(query, args):
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "extract_flat": True}
    if args.cookies:
        opts["cookiefile"] = args.cookies
    with yt_dlp.YoutubeDL(opts) as y:
        res = y.extract_info(f"ytsearch25:{query}", download=False)
    for e in res.get("entries") or []:
        d = int(e.get("duration") or 0)
        print(f"  {d // 60:>3}:{d % 60:02d}  {(e.get('channel') or e.get('uploader') or '?')[:28]:<28}  "
              f"{(e.get('title') or '')[:70]}\n         https://www.youtube.com/watch?v={e.get('id')}")


# ── YouTube: gather a reciter's separate clips ────────────────────────────────

# English and Arabic only: no translation videos in other languages
OTHER_LANG = re.compile(
    r"\b(urdu|tarjuma|tarjumay|tarjumah|hindi|bangla|bengali|indonesia|indonesian|bahasa|malay|"
    r"turkish|turkce|türkçe|french|francais|français|german|deutsch|spanish|español|persian|farsi|"
    r"pashto|somali|swahili|hausa|russian|tamil|malayalam|kurdish translation)\b", re.I)
OTHER_SCRIPT = re.compile(r"[\u0679\u0688\u0691\u06BA\u06C1\u06D2\u06D3\u067E\u0686\u0698\u06AF\u0900-\u0DFF]")
NAMES_SOMEONE = re.compile(r"\b(sheikh|shaykh|shaikh|imam|qari|شيخ|الشيخ|القاري|القارئ|الامام)\b")


# Recitations and prayers only: no lectures, khutbahs, lessons, tafsir or Q&A
TALK = re.compile(
    r"\b(lecture|lectures|khutbah|khutba|khotba|sermon|talk|lesson|lessons|dars|halaqa|halaqah|reminder|"
    r"seeking knowledge|knowledge|tafsir|tafseer|explanation|q ?& ?a|questions|podcast|interview|"
    r"advice|naseeha|nasiha|story|stories|biography|seerah|debate|conference|course|class|"
    r"محاضره|محاضرة|خطبه|خطبة|درس|دروس|كلمه|كلمة|موعظه|موعظة|تفسير|شرح|نصيحه|نصيحة|"
    r"فتاوي|فتاوى|سؤال|لقاء|مقابله|قصه|قصة|سيره|سيرة|دوره|دورة)\b", re.I)
PRAYER = re.compile(
    r"\b(taraweeh|tarawih|taraweh|qiyam|qiyaam|tahajjud|tahajud|fajr|maghrib|isha|dhuhr|asr|jumu?ah|"
    r"salah|salat|salaah|prayer|namaz|recitation|recite|reciting|tilawa|tilawah|tilawat|quran|qur'an|"
    r"khatm|khatam|surah|sura|ayat|ayah|imam|leading|"
    r"تراويح|التراويح|قيام|القيام|تهجد|التهجد|فجر|الفجر|المغرب|العشاء|صلاه|صلاة|تلاوه|تلاوة|قران|القران|"
    r"ختمه|ختمة|الختمة|سوره|سورة|ايات|امامه|إمامة)\b", re.I)


# Not recitations: reactions, news, other religions, duas, nasheeds, stories and the like
REJECT = re.compile(
    r"\b(react|reacts|reacting|reaction|reactions|reacted|first time hearing|hearing (the )?quran|"
    r"listening to (the )?quran for|non[- ]?muslim|christian|christians|pastor|church|bible|jesus|"
    r"tb joshua|t b joshua|joshua|emmanuel|prophet t|news|press club|ijtima|ijtema|madani|"
    r"dua|duaa|du a|qunoot|qunut|nasheed|nasheeds|anasheed|naat|nasheed|song|music|"
    r"documentary|vlog|challenge|prank|explained|in detail|meaning of|motivational|"
    r"revert|reverts|convert|converts|converted|story|stories|"
    r"دعاء|الدعاء|قنوت|القنوت|نشيد|اناشيد|انشوده|انشودة)\b", re.I)
URDU_ROMAN = re.compile(r"\b(ke|mein|kiya|gaya|hai|aur|ka|ki|se|ko|par|wala|wali|kar|karna)\b", re.I)


# English names of surahs that look like something else: The Story (28), Explained in Detail (41),
# The Pleading Woman / The Debate (58), The Great News (78)
SURAH_IN_ENGLISH = re.compile(
    r"\b(explained in detail|(the )?(story|stories|narration|narrations|dispute|debate|great news|news))\b"
    r"(?=\W*(surah|surat|sura|sourate)\b)|(?<=\()\s*(the (story|stories|narration|narrations|great news|debate)|"
    r"explained in detail)\s*(?=\))", re.I)

_allowed = None          # set by load_allowed(); None = anyone on the reciter list


def original_tracks(lib):
    """(artist, title) of the recordings that were on the player before the downloads: files
    without our source tag. The names set in the admin panel are used as well as the file tags."""
    db_artist = {}
    db = os.environ.get("APP_DB", "/appdata/music.db")
    if os.path.exists(db):
        try:
            import sqlite3
            c = sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True)
            db_artist = dict(c.execute("SELECT file_path, artist FROM track").fetchall())
            c.close()
        except Exception as ex:
            log(f"(couldn't read the site's database, using file tags only: {ex})")
    out = []
    for p, e in lib.idx.items():
        if e.get("src"):
            continue
        title = os.path.splitext(os.path.basename(p))[0]
        for artist in {db_artist.get(p) or "", e.get("artist") or ""}:
            # videos often have a channel as the artist, so only count names we recognise there
            if e["kind"] == "audio" or known_reciter(artist) or known_reciter(title):
                out.append((artist, title))
    return out


def load_allowed(lib):
    global _allowed
    _allowed = allowed_reciters(original_tracks(lib))


def strict_ok(title, artist=""):
    """(True, reciter) for a genuine Quran recitation by an allowed reciter, else (False, reason)."""
    plain = SURAH_IN_ENGLISH.sub(" ", title or "")
    t = norm(plain)
    if REJECT.search(t) or REJECT.search(norm(artist)):
        return False, "not a recitation (reaction / news / dua / nasheed / story…)"
    who = known_reciter(artist, _allowed) or known_reciter(title, _allowed)
    # a Kurdish spelling of a reciter's name doesn't make it another language
    lang = re.sub(r"[رڕ]زگار", "", plain) if who else plain
    if not english_or_arabic(lang) or len(URDU_ROMAN.findall(lang)) >= 2:
        return False, "other language"
    if not is_recitation(plain):
        return False, "lecture / talk"
    if not who:
        other = known_reciter(artist) or known_reciter(title)
        return False, (f"{other} wasn't on the player before and isn't on your list" if other else "no reciter named")
    if not (PRAYER.search(t) or re.search(r"[\u0621-\u064A]", title or "") or _names_surah(title)):
        return False, "doesn't say it's a recitation"
    return True, who


def show_reciters(lib):
    """Who is allowed and why, and who is being left out."""
    listed = {e[0] for e in RECITERS[:ON_LIST]}
    count, rejected, unnamed = {}, {}, []
    for p, e in lib.idx.items():
        who = known_reciter(e.get("artist") or "", _allowed) or known_reciter(os.path.basename(p), _allowed)
        if who:
            count[who] = count.get(who, 0) + 1
    for folder in (LIB, VIDEOS):
        aside = os.path.join(folder, "_rejected")
        for name in sorted(os.listdir(aside)) if os.path.isdir(aside) else []:
            title = os.path.splitext(name)[0]
            artist = read_artist(os.path.join(aside, name))
            if known_reciter(artist, _allowed) or known_reciter(title, _allowed):
                continue                     # an allowed reciter: rejected for another reason, or --restore brings it back
            who = known_reciter(artist) or known_reciter(title)
            if who:
                rejected[who] = rejected.get(who, 0) + 1
            else:
                unnamed.append(f"{name}   [{artist}]")
    names = [e[0] for e in _allowed]
    print(f"\nSTAYING: on your Discord list ({len(listed)})")
    for n in names:
        if n in listed:
            print(f"  {count.get(n, 0):5d}  {n}")
    print(f"\nSTAYING: on the player before the downloads ({len(names) - len(listed)})")
    for n in sorted((n for n in names if n not in listed), key=lambda n: -count.get(n, 0)):
        print(f"  {count.get(n, 0):5d}  {n}")
    print("\nLEFT OUT: recognised, but on neither (files in _rejected)")
    for n, c in sorted(rejected.items(), key=lambda x: -x[1]):
        print(f"  {c:5d}  {n}")
    with open(os.path.join(STATE, "no_reciter.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(unnamed))
    print(f"\nLEFT OUT: no reciter recognised: {len(unnamed)} files (names in data/fetch/no_reciter.txt)\n")


def _names_surah(title):
    try:
        sys.path.insert(0, "/app")
        from quran_service import detect_surahs
        return bool(detect_surahs(title))
    except Exception:
        return False


HEARD_VERSION = 3      # verdicts from older versions of aligner/verify.py were too harsh: ignore them


def heard_results():
    """The listening check's results (aligner/verify.py), current version only."""
    res = load_json(os.path.join(STATE, "audio_check.json"), {})
    return {p: r for p, r in res.items() if r.get("v", 1) >= HEARD_VERSION}


def restore_rejected(lib, args):
    """Put back files from the _rejected folders that pass the check now (e.g. after a
    reciter was added to the list or a name spelling was fixed)."""
    back = 0
    heard = heard_results()
    for folder in (LIB, VIDEOS):
        aside = os.path.join(folder, "_rejected")
        if not os.path.isdir(aside):
            continue
        for name in sorted(os.listdir(aside)):
            p = os.path.join(aside, name)
            artist = read_artist(p)
            ok, who = strict_ok(os.path.splitext(name)[0], artist)
            dst = os.path.join(folder, name)
            if not ok or heard.get(dst, {}).get("verdict") == "not quran":
                continue
            log(f"  ↩ {who}: {name}")
            if not args.dry_run and not os.path.exists(dst):
                shutil.move(p, dst)
            back += 1
    log(f"{'Would put back' if args.dry_run else 'Put back'} {back} files.")
    if back and not args.dry_run:
        lib.refresh()


def audit(lib, args):
    """Keep only genuine recitations by known reciters: every video, and audio that came
    from YouTube. Others go to a _rejected folder (or are deleted with --remove)."""
    heard = heard_results()
    not_quran = {p for p, r in heard.items() if r.get("verdict") == "not quran"}
    picked = [(p, e) for p, e in lib.idx.items() if os.path.exists(p) and
              (e["kind"] == "video" or str(e.get("src") or "").startswith("yt:") or p in not_quran)]
    log(f"== Checking {len(picked)} files (all videos, and audio from YouTube)"
        + (f"; {len(heard)} have been listened to" if heard else ""))
    bad, why = [], {}
    for p, e in sorted(picked):
        name = os.path.splitext(os.path.basename(p))[0]
        ok, info = strict_ok(name, e.get("artist") or "")
        r = heard.get(p)
        if ok and r and r.get("verdict") == "not quran" and r.get("mtime") == e.get("mtime"):
            ok, info = False, f"what's heard isn't Qur'an recitation (score {r.get('score')})"
        if not ok:
            bad.append(p)
            why[info] = why.get(info, 0) + 1
            log(f"  ✗ {info}: [{e['kind']}] {os.path.basename(p)}  ({e.get('artist') or 'no artist'})")
    log(f"Keep {len(picked) - len(bad)}, remove {len(bad)}: " + ", ".join(f"{n} {k}" for k, n in why.items()))
    with open(os.path.join(STATE, "audit.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(bad))
    if not bad or args.dry_run:
        return
    delete = False
    if args.remove and sys.stdin.isatty() and not args.yes:
        ans = input(f"\nDelete these {len(bad)} files permanently? Type 'delete' to confirm, "
                    f"anything else moves them to a _rejected folder: ")
        delete = ans.strip().lower() == "delete"
    elif args.remove and args.yes:
        delete = True
    for p in bad:
        try:
            if delete:
                os.remove(p)
            else:
                aside = os.path.join(os.path.dirname(p), "_rejected")
                os.makedirs(aside, exist_ok=True)
                shutil.move(p, os.path.join(aside, os.path.basename(p)))
        except OSError as ex:
            log(f"  couldn't {'delete' if delete else 'move'} {os.path.basename(p)}: {ex}")
            continue
        lib.idx.pop(p, None)
    lib.save()
    log(f"{'Deleted' if delete else 'Moved to _rejected:'} {len(bad)} files. They leave the site at its next scan "
        f"(docker restart quran-app).")


def is_recitation(title):
    """False for lectures, khutbahs, lessons, tafsir and the like."""
    t = norm(title)
    return not TALK.search(t)


def english_or_arabic(title):
    """False for titles in (or translated into) another language, e.g. 'Urdu Tarjuma'."""
    return not (OTHER_LANG.search(title or "") or OTHER_SCRIPT.search(title or ""))


def clip_key(title):
    """(surahs, ayah range) so different passages of the same surah are both kept."""
    try:
        sys.path.insert(0, "/app")
        from quran_service import detect_surahs
        surahs = tuple(detect_surahs(title))
    except Exception:
        surahs = ()
    if not surahs:
        return None
    t = norm(title)
    rng = re.search(r"(\d{1,3})\s*[-–—:]\s*(\d{1,3})", t)
    return surahs, (rng.group(1) + "-" + rng.group(2)) if rng else ""


def yt_reciter(name, variants, searches, args):
    """Search YouTube for a reciter and return one clip per surah/passage, best first."""
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "extract_flat": True, "ignoreerrors": True}
    if args.cookies:
        opts["cookiefile"] = args.cookies
    seen, found, channels = set(), [], {}

    def consider(e, channel_hint=None):
        vid = e.get("id")
        if not vid or vid in seen or len(vid) != 11:
            return
        seen.add(vid)
        title = e.get("title") or ""
        chan = e.get("channel") or e.get("uploader") or channel_hint or ""
        dur = e.get("duration") or 0
        if e.get("live_status") in ("is_live", "is_upcoming") or not (40 <= dur <= 3 * 3600):
            return
        if not english_or_arabic(title) or not is_recitation(title):
            return
        if REJECT.search(norm(title)) or len(URDU_ROMAN.findall(title)) >= 2:
            return                          # reactions, news, duas, nasheeds…
        in_title = names_match(title, variants)
        if not in_title:
            if not names_match(chan, variants):
                return
            # Only the channel carries the name: skip uploads that name another imam
            # (a Haramain channel called after one sheikh posts everyone's prayers).
            if NAMES_SOMEONE.search(norm(title)):
                return
        key = clip_key(title)
        if not key:
            if not getattr(args, "on_camera", False):
                return
            if not PRAYER.search(norm(title)):
                return                      # no surah and nothing saying it's a prayer/recitation
            key = (("prayer",), vid)        # e.g. "Taraweeh night 5": keep, each one counts
        
        found.append({"id": vid, "title": title, "channel": chan, "dur": dur, "key": key})
        if names_match(chan, variants) and e.get("channel_url"):
            channels[e["channel_url"]] = chan

    with yt_dlp.YoutubeDL(opts) as y:
        for q in searches:
            try:
                res = y.extract_info(f"ytsearch{args.search_depth}:{q}", download=False) or {}
            except Exception as ex:
                if _bot_check(ex):
                    raise YouTubeBlocked() from None
                log(f"  search failed ({q}): {str(ex)[:120]}")
                continue
            for e in res.get("entries") or []:
                if e:
                    consider(e)
        # the reciter's own channel(s), if any turned up
        for url, chan in list(channels.items())[:3]:
            try:
                res = y.extract_info(url.rstrip("/") + "/videos", download=False) or {}
                log(f"  + channel {chan}")
                for e in res.get("entries") or []:
                    if e:
                        consider(e, chan)
            except Exception:
                pass

    picked, keys = [], set()
    for c in found:                       # search order = relevance
        if c["key"] in keys:
            continue
        keys.add(c["key"])
        picked.append(c)
    surahs = sorted({n for c in picked for n in c["key"][0] if isinstance(n, int)})
    log(f"== {name}: {len(found)} matching clips, {len(picked)} different passages covering {len(surahs)} surahs")
    for c in picked:
        log(f"   {','.join(map(str, c['key'][0])):>9} {str(c['key'][1])[:8]:>8}  {c['title'][:80]}")
    return [f"https://www.youtube.com/watch?v={c['id']}" for c in picked[:args.max_clips]]


def library_reciters(lib, args):
    """Reciters in the library with at least --min-tracks recordings."""
    count = {}
    for e in lib.idx.values():
        a = known_reciter(e.get("artist") or "", _allowed)     # channel names and junk like "b" are ignored
        if a:
            count[a] = count.get(a, 0) + 1
    return sorted((a for a, n in count.items() if n >= args.min_tracks), key=lambda a: -count[a])


def reciter_videos(lib, done, args):
    names = library_reciters(lib, args)
    log(f"== Looking for real-footage videos of {len(names)} reciters")
    for name in names:
        plain = re.sub(r"\b(Sheikh|Shaykh|Shaikh|Imam|Qari|al-Qari|الشيخ|القارئ)\b\.?", "", name).strip(" -")
        variants = [v for v in {name, plain} if v]
        searches = [f"{plain} صلاة التراويح", f"{plain} صلاة القيام", f"{plain} تهجد",
                    f"{plain} صلاة الفجر", f"{plain} تلاوة مرئية", f"{plain} taraweeh",
                    f"{plain} leading prayer", f"{plain} quran recitation video"]
        clips = yt_reciter(name, variants, searches, args)
        if clips and not args.dry_run:
            youtube(clips, name, lib, done, args)
        elif clips:
            youtube(clips, name, lib, done, args)   # dry run still checks the footage


def mp3quran(moshaf_id, artist, lib, done, args):
    moshaf = reciter = None
    for r in http_json(API)["reciters"]:
        for m in r["moshaf"]:
            if str(m["id"]) == str(moshaf_id):
                moshaf, reciter = m, r
    if not moshaf:
        sys.exit(f"No mp3quran moshaf {moshaf_id}. Use --find-mp3quran NAME to list them.")
    who = artist or reciter["name"]
    names = surah_names()
    surahs = [int(x) for x in str(moshaf["surah_list"]).split(",") if x.strip()]
    log(f"== {who} — {moshaf['name']}: {len(surahs)} surahs")

    for n in surahs:
        url = f"{moshaf['server'].rstrip('/')}/{n:03d}.mp3"
        fetch_audio(f"mp3quran:{moshaf['id']}:{n}", url, who, moshaf["name"], f"{n:03d}.mp3", lib, done, args)


# ── main ──────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("links", nargs="*", help="YouTube video or playlist links")
    ap.add_argument("--artist", help="reciter name to tag (default: channel name / mp3quran name)")
    ap.add_argument("--mp3quran", metavar="MOSHAF_ID", action="append", default=[],
                    help="download a full recitation from mp3quran.net (id from --find-mp3quran)")
    ap.add_argument("--find-mp3quran", metavar="NAME", help="list mp3quran recitations matching NAME")
    ap.add_argument("--archive", metavar="ITEM", action="append", default=[],
                    help="download the audio files of an archive.org item (the part after /details/)")
    ap.add_argument("--urls", metavar="FILE", action="append", default=[],
                    help="text file with one audio link per line (put it in data/fetch/, use /state/NAME)")
    ap.add_argument("--find-youtube", metavar="QUERY", help="search YouTube and list videos (nothing is downloaded)")
    ap.add_argument("--yt-reciter", metavar="NAME",
                    help="gather this reciter's separate YouTube clips (one per surah/passage); "
                         "use with --match and --search")
    ap.add_argument("--match", action="append", default=[],
                    help="spelling of the reciter's name that must appear in the title or channel (repeatable)")
    ap.add_argument("--search", action="append", default=[], help="YouTube search to run (repeatable)")
    ap.add_argument("--search-depth", type=int, default=60, help="results per search (default 60)")
    ap.add_argument("--max-clips", type=int, default=300, help="most clips to take per reciter")
    ap.add_argument("--on-camera", action="store_true",
                    help="only keep YouTube videos with real footage (no still images, blank pages or slideshows)")
    ap.add_argument("--check-videos", nargs="?", const="added", choices=["added", "all"],
                    help="move still-image / slideshow videos to videos/_slideshows "
                         "(default: only videos this tool added; 'all' for every video)")
    ap.add_argument("--audit", action="store_true",
                    help="keep only genuine recitations by known reciters (all videos, and audio from YouTube); "
                         "the rest go to a _rejected folder")
    ap.add_argument("--reciters", action="store_true", help="show which reciters stay and which are left out")
    ap.add_argument("--restore", action="store_true",
                    help="put back files from the _rejected folders that pass the check now")
    ap.add_argument("--remove", action="store_true",
                    help="with --check-videos / --audit: delete instead of moving aside (asks first)")
    ap.add_argument("--yes", action="store_true", help="with --remove: don't ask")
    ap.add_argument("--library-reciters", action="store_true",
                    help="find on-camera videos for every reciter already in the library")
    ap.add_argument("--min-tracks", type=int, default=3,
                    help="with --library-reciters: only reciters with at least this many tracks")
    ap.add_argument("--audio-only", action="store_true", help="YouTube: don't keep the mp4")
    ap.add_argument("--video-only", action="store_true", help="YouTube: don't make an mp3")
    ap.add_argument("--max-height", type=int, default=1080, help="video quality cap (default 1080)")
    ap.add_argument("--min-kbps", type=int, default=96,
                    help="skip recordings below this audio bitrate (default 96; poor audio also breaks ayah sync)")
    ap.add_argument("--dry-run", action="store_true", help="show what would be fetched")
    ap.add_argument("--recheck", action="store_true", help="look again at items marked done")
    ap.add_argument("--cookies", help="cookies.txt for YouTube if it asks you to sign in")
    ap.add_argument("--pause", type=float, default=2.0, help="seconds between downloads")
    ap.add_argument("--tmp", default=os.environ.get("TMPDIR", "/tmp"))
    args = ap.parse_args()

    if args.find_mp3quran:
        find_mp3quran(args.find_mp3quran)
        return
    if args.find_youtube:
        find_youtube(args.find_youtube, args)
        return
    if args.library_reciters:
        args.on_camera = True
    if not (args.links or args.mp3quran or args.archive or args.urls or args.yt_reciter
            or args.check_videos or args.library_reciters or args.audit or args.restore or args.reciters):
        ap.print_help()
        return
    if not os.path.isdir(LIB):
        sys.exit(f"Library folder {LIB} not found")
    probe = os.path.join(LIB, ".fetch_write_test")
    try:
        open(probe, "w").close()
        os.remove(probe)
    except OSError as e:
        sys.exit(f"Can't write to the library ({e}). Is the share mounted read-write?")

    os.makedirs(STATE, exist_ok=True)
    done = load_json(os.path.join(STATE, "fetched.json"), {})
    lib = Library()
    log("Indexing the library (first run reads every file's tags; later runs are quick)…")
    lib.refresh()
    load_allowed(lib)

    try:
        _run(args, lib, done)
    except YouTubeBlocked:
        lib.save()
        log(BLOCKED_HELP)
        sys.exit(3)
    lib.save()
    log("Finished. New tracks appear on the site after: docker restart quran-app")


def _run(args, lib, done):
    if args.reciters:
        show_reciters(lib)
    if args.restore:
        restore_rejected(lib, args)
    if args.audit:
        audit(lib, args)
    if args.check_videos:
        check_videos(lib, args)
    if args.library_reciters:
        reciter_videos(lib, done, args)
    if args.yt_reciter:
        variants = args.match or [args.yt_reciter]
        searches = args.search or variants
        clips = yt_reciter(args.yt_reciter, variants, searches, args)
        if clips and not args.dry_run:
            youtube(clips, args.artist or args.yt_reciter, lib, done, args)
    if args.links:
        youtube(args.links, args.artist, lib, done, args)
    for mid in args.mp3quran:
        mp3quran(mid, args.artist, lib, done, args)
    for item in args.archive:
        archive_item(item, args.artist, lib, done, args)
    for f in args.urls:
        url_list(f if os.path.exists(f) else os.path.join(STATE, os.path.basename(f)), args.artist, lib, done, args)


if __name__ == "__main__":
    main()
