"""
Automatic ayah syncing for recitations.

Runs as its own container next to the web app. For each recitation without
timings it:
  1. transcribes the audio with a Qur'an speech-recognition model
     (Whisper fine-tuned on Qur'an recitation, via faster-whisper) and
     gets a time for every recognised word;
  2. works out which surah(s)/ayat the recording contains — from the saved
     surahs, or by recognising the opening words if the title gave none;
  3. matches the start of every ayah to the recognised words, keeping the
     order (so repeated refrains like "fa-bi-ayyi ala'i rabbikuma tukadhdhiban"
     are matched one after another);
  4. saves [[surah, ayah, seconds], ...] to track.ayah_timings with
     timings_source = "auto". The reader interpolates any ayah it missed.

Most-played recitations are done first. It never touches timings an admin
has tapped in. Usage:
    python align.py                 # loop forever over the library
    python align.py --track 123     # one track, print the result
    python align.py --self-test     # test the matching logic (no model needed)
"""
import argparse
import difflib
import json
import os
import re
import sqlite3
import sys
import time
import traceback

DB_PATH = os.getenv("DB_PATH", "/data/music.db")
QURAN_DIR = os.getenv("QURAN_DIR", "/quran")
# Qur'an-trained Whisper converted at build time (see aligner/Dockerfile); if that
# conversion failed, fall back to the standard multilingual Whisper "small".
MODEL = os.getenv("ALIGN_MODEL") or ("/model" if os.path.exists("/model/model.bin") else "small")
THREADS = int(os.getenv("ALIGN_THREADS", "2"))
HOURS = os.getenv("ALIGN_HOURS", "0-24")                # e.g. "1-7" = only 01:00–07:00
IDLE_SLEEP = int(os.getenv("ALIGN_IDLE_SLEEP", "120"))  # seconds between scans when all done
MIN_COVERAGE = float(os.getenv("ALIGN_MIN_COVERAGE", "0.35"))
MIN_WORDS_PER_SEC = float(os.getenv("ALIGN_MIN_WPS", "0.2"))  # below this, retry without the voice detector
FA_BELOW = float(os.getenv("FA_BELOW", "0.6"))  # try forced alignment when recognition covers less than this
# Second, larger recogniser for cross-checking ("off" to skip). Downloaded once (~1.6 GB) and kept.
MODEL2 = (os.getenv("ALIGN_MODEL2", "large-v3-turbo") or "off").strip()
MODEL_CACHE = os.getenv("ALIGN_MODEL_CACHE") or None      # default: the aligner-models volume (Hugging Face cache)
AGREE_SECS = float(os.getenv("ALIGN_AGREE_SECS", "1.0"))  # methods within this many seconds confirm each other
# Only run the second recogniser where Tarteel heard less than this share of the recording
# (1.0 = always cross-check). The GTX 1650 is too slow to run large-v3-turbo on every track.
CROSSCHECK_BELOW = float(os.getenv("ALIGN_CROSSCHECK_BELOW", "0.8"))
# Long recordings: forced alignment between the ayat both recognisers agree on.
FA_LONG_BUDGET = float(os.getenv("FA_LONG_BUDGET", "900"))    # seconds of audio to re-check per track
FA_SLICE_MAX = float(os.getenv("FA_SLICE_MAX", "300"))        # longest gap between two anchors to try
STATUS_PATH = os.path.join(os.path.dirname(DB_PATH), "aligner_status.json")
_status = {"state": "starting", "model": None, "device": None, "since": time.time(),
           "current": None, "done": 0, "ok": 0, "failed": 0, "secs": 0.0, "recent": []}


def write_status(**changes):
    """Progress for the admin page (Admin Panel > Ayah sync)."""
    _status.update(changes)
    _status["updated"] = time.time()
    try:
        tmp = STATUS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_status, f)
        os.replace(tmp, STATUS_PATH)
    except OSError:
        pass

# ── Arabic normalisation ────────────────────────────────────────────────
_DIAC = re.compile("[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640\u08D3-\u08FF]")
_NON = re.compile(r"[^\u0621-\u064A\s]")


def norm(text):
    t = _DIAC.sub("", text)
    t = (t.replace("ٱ", "ا").replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
          .replace("ى", "ي").replace("ئ", "ي").replace("ؤ", "و").replace("ة", "ه").replace("ء", ""))
    t = _NON.sub(" ", t)
    return t.split()


# ── Qur'an text ─────────────────────────────────────────────────────────
_quran = {}


def surah_words(n):
    """[(ayah, [normalised words]), ...] for surah n."""
    if n not in _quran:
        with open(os.path.join(QURAN_DIR, "s", f"{n}.json"), encoding="utf-8") as f:
            d = json.load(f)
        _quran[n] = [(i + 1, norm(a)) for i, a in enumerate(d["ar"])]
    return _quran[n]


def _bare(w):
    """A word with every alif dropped, so spelling differences between titles and the mushaf don't matter."""
    return w.replace("ا", "")


_index = None


def quoted_ayah(title):
    """(surah, ayah) when the title quotes 3+ consecutive words of an ayah (short clips are
    often titled with the ayah itself), else None."""
    global _index
    tw = [_bare(w) for w in norm(title or "") if len(_bare(w)) > 1]
    if len(tw) < 3:
        return None
    if _index is None:
        _index = []
        for n in range(1, 115):
            try:
                for a, aw in surah_words(n):
                    _index.append((n, a, " " + " ".join(_bare(w) for w in aw) + " "))
            except OSError:
                pass
    best = None
    for i in range(len(tw) - 2):
        for j in range(len(tw), i + 2, -1):          # longest run first
            if best and j - i <= best[0]:
                break
            phrase = " " + " ".join(tw[i:j]) + " "
            hits = [(n, a) for n, a, text in _index if phrase in text]
            if hits and len(hits) <= 3:
                best = (j - i, hits[0])
                break
    return best[1] if best else None


from functools import lru_cache


@lru_cache(maxsize=300000)
def wsim(a, b):
    if a == b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def window_score(words, i, key):
    """How well the recognised words starting at i match `key` (an ayah's
    opening words), word by word. Each key word may match one position early
    or late, to survive a dropped or extra word. Returns (score, start index)."""
    total, first = 0.0, i
    n = len(words)
    for j, kw in enumerate(key):
        best, off = 0.0, 0
        for d in (0, 1, -1):
            idx = i + j + d
            if i <= idx < n or (d == -1 and j > 0 and 0 <= idx < n):
                sc = wsim(words[idx][0], kw)
                if sc > best:
                    best, off = sc, d
        total += best
        if j == 0:
            first = i + off
    return total / len(key), first


def strong(k):
    """Score needed to accept a match straight away; short openings must be near-exact."""
    return 0.9 if k <= 2 else 0.78


def find_start(words, candidates, probe=120):
    """Which (surah, ayah) does the recitation start at? The EARLIEST place in
    the first `probe` recognised words where an ayah opening matches strongly."""
    head = min(len(words), probe)
    best = (0.0, None, None)
    for i in range(head):
        for s, a, aw in candidates:
            k = min(5, len(aw))
            if k < 3 or (words[i][0][:2] != aw[0][:2] and (i + 1 >= len(words) or words[i + 1][0][:2] != aw[0][:2])):
                continue                    # cheap first-letters filter
            sc, at = window_score(words, i, aw[:k])
            if sc > best[0]:
                best = (sc, (s, a), at)
        if best[0] >= 0.85:
            return best
    return best


def align(words, sequence, start_ptr=0, with_index=False, anchored=False):
    """words: [(normalised word, start_seconds)] from speech recognition.
    sequence: [(surah, ayah, [normalised words])] in recitation order.
    Returns [[surah, ayah, seconds], ...] for the ayat that were found.

    Every ayah gets a few candidate positions (where its opening words match).
    A dynamic programme then picks one position per ayah (or skips it) so that
    positions increase and the gaps between ayat fit their lengths. This keeps
    repeated ayat — e.g. the refrain in Ar-Rahman — on the right occurrence even
    if one of them was misheard."""
    n, m = len(words), len(sequence)
    if not n or not m:
        return []
    cum, c = [], 0
    for _, _, aw in sequence:
        cum.append(c)
        c += len(aw)

    MAXC, BACK, SKIP = 30, 6, 0.35
    # 1) candidate positions per ayah, inside a band around where it should be
    cands = []
    for j, (_, _, aw) in enumerate(sequence):
        k = min(5, len(aw))
        key = aw[:k]
        thr = 0.95 if k <= 2 else 0.66
        exp = start_ptr + cum[j]
        band = 150 + int(0.2 * cum[j])
        lo, hi = max(start_ptr, exp - band), min(n, exp + band + 1)
        found = {}
        for i in range(lo, hi):
            w0 = words[i][0]
            if w0[:1] != key[0][:1] and (i + 1 >= n or words[i + 1][0][:1] != key[0][:1]):
                continue
            sc, at = window_score(words, i, key)
            if sc >= thr and (at not in found or found[at] < sc):
                found[at] = sc
        best = sorted(found.items(), key=lambda x: -x[1])[:MAXC]
        cands.append(sorted(best))

    # 2) dynamic programme over (ayah, candidate)
    NEG = float("-inf")
    val = [[NEG] * len(cands[j]) for j in range(m)]
    back = [[None] * len(cands[j]) for j in range(m)]
    for j in range(m):
        for ci, (pos, sc) in enumerate(cands[j]):
            # start here (earlier ayat not heard): small cost per skipped ayah.
            # anchored = the run must begin with the first ayah, right at start_ptr
            if anchored and (j > 0 or pos > start_ptr + 12):
                v_best, b_best = NEG, None
            else:
                v_best, b_best = sc - 0.05 * j - 0.002 * abs(pos - start_ptr - cum[j]), None
            for jp in range(max(0, j - BACK), j):
                expect = cum[j] - cum[jp]
                for cp, (ppos, _) in enumerate(cands[jp]):
                    if val[jp][cp] == NEG or ppos >= pos:
                        continue
                    gap = pos - ppos
                    if gap > 2 * expect + 25:
                        continue
                    rel = abs(gap - expect) / (expect + 4)
                    v = val[jp][cp] + sc - SKIP * (j - jp - 1) - 1.2 * rel
                    if v > v_best:
                        v_best, b_best = v, (jp, cp)
            val[j][ci], back[j][ci] = v_best, b_best

    # 3) best end point (ayat after it simply weren't in the audio)
    end, end_v = None, NEG
    for j in range(m):
        for ci in range(len(cands[j])):
            if val[j][ci] > end_v:
                end_v, end = val[j][ci], (j, ci)
    out = []
    while end:
        j, ci = end
        s, a, _ = sequence[j]
        out.append([s, a, round(words[cands[j][ci][0]][1], 2), cands[j][ci][0], j])
        end = back[j][ci]
    out.reverse()
    clean = []
    for x in out:                      # times must increase
        if not clean or x[2] > clean[-1][2]:
            clean.append(x)
    if not with_index:
        return [x[:3] for x in clean]
    return clean


def build_sequence(surahs, start=None):
    seq = []
    for s in surahs:
        for a, aw in surah_words(s):
            if start and (s, a) < start:
                continue
            seq.append((s, a, aw))
    return seq


def build_forward(start, budget):
    """Ayat from `start` onwards in mushaf order (crossing into the next
    surahs) until about `budget` words of text."""
    seq, total, s = [], 0, start[0]
    while s <= 114 and total < budget:
        for a, aw in surah_words(s):
            if (s, a) < start:
                continue
            seq.append((s, a, aw))
            total += len(aw)
            if total >= budget:
                break
        s += 1
    return seq


def word_timings(words, seq, found):
    """Start time of every word of each matched ayah, in the same order as
    `found`: [[t or None, ...], ...]. Inside an ayah the recognised words are
    matched in order; a word that wasn't recognised gets None (no glow)."""
    out = []
    for n, (s, a, t, i0, j) in enumerate(found):
        aw = seq[j][2]
        i1 = found[n + 1][3] if n + 1 < len(found) else min(len(words), i0 + int(len(aw) * 1.6) + 4)
        times, p = [], i0
        for w in aw:
            best, bi = 0.0, None
            for i in range(p, min(i1, p + 4)):
                sc = wsim(words[i][0], w)
                if sc > best:
                    best, bi = sc, i
            if bi is not None and best >= 0.6:
                times.append(round(words[bi][1], 2))
                p = bi + 1
            else:
                times.append(None)
        if times and times[0] is None:
            times[0] = t
        out.append(times)
    return out


# ── Following a recitation that jumps around ────────────────────────────
_openings = None


def openings():
    """Ayah openings bucketed by the first two letters of their 1st and 2nd word."""
    global _openings
    if _openings is None:
        _openings = {}
        for s in range(1, 115):
            for a, aw in surah_words(s):
                if len(aw) < 3:
                    continue
                for off in (0, 1):
                    _openings.setdefault(aw[off][:2], []).append((s, a, aw, off))
    return _openings


def find_anywhere(words, i0, i1, near=None, thr=0.78):
    """Earliest strong match of ANY ayah opening in words[i0:i1].
    `near` = (surah, ayah) just recited: its continuation gets a small bonus,
    so a short common phrase doesn't throw us to another surah (jump guard)."""
    idx, best = openings(), (0.0, None, None)
    for i in range(i0, min(i1, len(words))):
        here = (0.0, None, None)
        for s, a, aw, off in idx.get(words[i][0][:2], ()):
            st = i - off
            if st < i0:
                continue
            k = min(5, len(aw))
            sc, at = window_score(words, st, aw[:k])
            if near and s == near[0] and 0 < a - near[1] <= 3:
                if sc >= 0.7:                    # simply carrying on: take it straight away
                    return (sc + 0.06, (s, a), at)
                sc += 0.06
            if sc > here[0]:
                here = (sc, (s, a), at)
        if here[0] >= thr:           # earliest good match wins; align_free's jump guard checks it
            return here
        if here[0] > best[0]:
            best = here
    return best


def align_free(words, start_hint=None):
    """Align a recording that may jump anywhere: Al-Fatihah before each rak'ah,
    a compilation of surahs in any order, a reciter going back to repeat a passage.
    Finds a place, follows it in order while it fits, and when the recitation
    stops matching, searches the whole Qur'an again for where it went."""
    n, ptr, last = len(words), 0, None
    timings, wtimes = [], []
    while ptr < n - 3:
        sc, start, at = find_anywhere(words, ptr, ptr + 80, near=last, thr=0.66)
        if not start:
            ptr += 60
            continue
        # Jump guard: a candidate only counts if the next ayat follow it as well
        continuing = bool(last) and start[0] == last[0] and 0 < start[1] - last[1] <= 3
        probe_seq = build_forward(start, 160)
        probe = align(words, probe_seq, at, with_index=True, anchored=True)
        # keep the probe's opening run: consecutive ayat, gaps that fit their length
        run = []
        for x in probe:
            if not run:
                if x[3] > at + 12:
                    break
            else:
                exp = sum(len(probe_seq[k][2]) for k in range(run[-1][4], x[4]))
                if x[4] - run[-1][4] > 2 or x[3] - run[-1][3] - exp > max(12, 0.5 * exp):
                    break
            run.append(x)
        quality = sum(window_score(words, x[3], probe_seq[x[4]][2][:5])[0] for x in run) / max(1, len(run))
        # carrying on needs 1 ayah; jumping somewhere new needs 3 in a row that match well
        need = 1 if continuing else 3
        if len(run) < min(need, len(probe_seq)) or quality < (0.66 if continuing else 0.74):
            ptr = at + 1
            continue
        seq = build_forward(start, min(4000, int((n - at) * 1.3) + 20))
        found = align(words, seq, at, with_index=True, anchored=True)
        cum, c = [], 0
        for _, _, aw in seq:
            cum.append(c)
            c += len(aw)
        seg = []
        for x in found:                          # stop at the first big break
            if seg:
                pj, j = seg[-1][4], x[4]
                expect = cum[j] - cum[pj]
                # more audio between two ayat than the text explains = the
                # reciter went somewhere else (Al-Fatihah, a repeat, another surah)
                if x[3] - seg[-1][3] - expect > max(12, 0.5 * expect) or j - pj > 6:
                    break
            elif x[3] > at + 12:
                break                            # the run must start where we found it
            seg.append(x)
        strong_single = len(seg) == 1 and len(seq[seg[0][4]][2]) >= 6
        if len(seg) < 2 and not strong_single:   # jump guard: one weak hit isn't a jump
            ptr = at + 3
            continue
        timings += [x[:3] for x in seg]
        wtimes += word_timings(words, seq, seg)
        lj = seg[-1][4]
        last = (seg[-1][0], seg[-1][1])
        ptr = max(ptr + 1, seg[-1][3] + max(1, len(seq[lj][2]) - 1))
    # times must increase
    keep_t, keep_w = [], []
    for t, w in zip(timings, wtimes):
        if not keep_t or t[2] > keep_t[-1][2]:
            keep_t.append(t)
            keep_w.append(w)
    return keep_t, keep_w


def explained(words, timings):
    """Share of the recognised words that the matched ayat account for."""
    total = sum(len(dict(surah_words(s))[a]) for s, a, _ in timings)
    return min(1.0, total / max(1, len(words)))


def plan_and_align(words, surahs):
    """Decide what is recited and align it. Returns (surahs, timings, coverage);
    per-word times are left in plan_and_align.word_times (same order as timings)."""
    seq_t, seq_w, coverage, gap = [], [], 0.0, 0
    if surahs:
        cands = [(s, a, aw) for s in surahs for a, aw in surah_words(s)]
        sc, start, ptr = find_start(words, cands)
        first = [(s_, a_) for s_, a_, _ in cands]
        if not start or sc < 0.7 or first.index(start) <= 10:
            start, ptr = (surahs[0], 1), 0     # normal case: recitation starts at the beginning
        seq = build_sequence(surahs, start)
        found = align(words, seq, max(0, ptr - 2), with_index=True)
        seq_t, seq_w = [x[:3] for x in found], word_timings(words, seq, found)
        # longest stretch of recognised words that no matched ayah accounts for
        covered = [False] * len(words)
        for x in found:
            for i in range(x[3], min(len(words), x[3] + len(seq[x[4]][2]))):
                covered[i] = True
        run = gap = 0
        for c in covered:
            run = 0 if c else run + 1
            gap = max(gap, run)
        expected, budget = 0, len(words)
        for _, _, aw in seq:
            if budget <= 0:
                break
            expected += 1
            budget -= len(aw)
        coverage = len(seq_t) / max(1, expected)

    # If the title gave no surah, or big stretches of the audio weren't explained
    # by following it in order, follow the recitation wherever it goes instead.
    if not surahs or explained(words, seq_t) < 0.75 or gap > 20:
        free_t, free_w = align_free(words)
        if explained(words, free_t) > explained(words, seq_t) + 0.02:
            seq_t, seq_w = free_t, free_w
            coverage = explained(words, free_t) / 0.9

    used = []
    for s, _, _ in seq_t:                       # surahs in the order they are recited
        if s not in used:
            used.append(s)
    plan_and_align.word_times = seq_w
    return used or (surahs or []), seq_t, min(1.0, coverage)


# ── Speech recognition ──────────────────────────────────────────────────
_model = None


_models = {}


def _load_model(name=None):
    """The speech recogniser `name` (default: the Qur'an model), loaded once."""
    global _model
    name = name or MODEL
    if name != MODEL:
        if name not in _models:
            from faster_whisper import WhisperModel
            device = _status.get("device", "cpu").split()[0] if _model is not None else "cpu"
            compute = "int8_float16" if device == "cuda" else "int8"
            try:
                _models[name] = WhisperModel(name, device=device, compute_type=compute, cpu_threads=THREADS,
                                             download_root=MODEL_CACHE)
            except Exception as e:
                print(f"{name} on {device}/{compute} failed ({e}); trying {'float32' if device == 'cuda' else 'int8'}", flush=True)
                compute = "float32" if device == "cuda" else "int8"
                _models[name] = WhisperModel(name, device=device, compute_type=compute, cpu_threads=THREADS,
                                             download_root=MODEL_CACHE)
            print(f"Cross-check model {name} loaded on {device} ({compute})", flush=True)
        return _models[name]
    if _model is None:
        from faster_whisper import WhisperModel
        device = os.getenv("ALIGN_DEVICE", "auto")          # "cuda" for the GTX 1650, "cpu" otherwise
        if device == "auto":
            try:
                import ctranslate2
                device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
            except Exception:
                device = "cpu"
        compute = "int8_float16" if device == "cuda" else "int8"
        try:
            _model = WhisperModel(MODEL, device=device, compute_type=compute, cpu_threads=THREADS)
        except Exception as e:            # e.g. GPU without fast float16: fall back
            print(f"{device}/{compute} failed ({e}); trying float32", flush=True)
            compute = "float32" if device == "cuda" else "int8"
            _model = WhisperModel(MODEL, device=device, compute_type=compute, cpu_threads=THREADS)
        print(f"Speech model loaded on {device} ({compute})", flush=True)
        _status["device"] = f"{device} ({compute})"
    return _model


def _words_from(segments, offset=0.0, min_prob=0.0):
    out = []
    for seg in segments:
        for w in (seg.words or []):
            if w.probability < min_prob:
                continue
            for part in norm(w.word):
                out.append((part, float(w.start) + offset, float(w.end) + offset))
    return out


def rms_envelope(audio, sr=16000, hop=0.02):
    import numpy as np
    n = int(sr * hop)
    frames = len(audio) // n
    if frames == 0:
        return np.zeros(0)
    a = audio[:frames * n].reshape(frames, n)
    return np.sqrt((a.astype("float32") ** 2).mean(axis=1) + 1e-12)


def voice_threshold(env):
    import numpy as np
    if not len(env):
        return 0.0
    noise, voice = np.percentile(env, 10), np.percentile(env, 70)
    return noise + 0.25 * (voice - noise)


def refine_onset(env, thr, t, hop=0.02, before=0.7, after=0.4):
    """Move an ayah start to where the voice actually begins: the first loud
    frame after the last pause frame in a window around the model's time."""
    i0, i = int((t - before) / hop), int(t / hop)
    i0, i, i2 = max(0, i0), min(len(env) - 1, max(0, i)), min(len(env) - 1, int((t + after) / hop))
    if i2 <= i0:
        return t
    quiet = [k for k in range(i0, i + 1) if env[k] < thr]
    if not quiet:
        return t                      # no pause near here (continuous recitation): keep the model's time
    k = quiet[-1] + 1
    while k <= i2 and env[k] < thr:
        k += 1
    return round(k * hop, 2) if k <= i2 else t


def fill_gaps(model, audio, words, env, thr, sr=16000, hop=0.02):
    """Whisper sometimes skips a stretch (often the Basmalah). Re-transcribe
    gaps of 1s+ that contain 0.6s+ of voice; keep only confident words."""
    import numpy as np
    bounds = [(0.0, words[0][1] if words else len(audio) / sr)]
    bounds += [(words[k][2], words[k + 1][1]) for k in range(len(words) - 1)]
    added = []
    for a, b in bounds:
        if b - a < 1.0:
            continue
        voiced = float((env[int(a / hop):int(b / hop)] >= thr).sum()) * hop
        if voiced < 0.6:
            continue
        clip = audio[int(a * sr):int(b * sr)]
        segs, _ = model.transcribe(clip, language="ar", beam_size=1, vad_filter=False,
                                   word_timestamps=True, condition_on_previous_text=False)
        added += _words_from(segs, offset=a, min_prob=0.9)
    if added:
        words = sorted(words + added, key=lambda w: w[1])
    return words, len(added)


def transcribe(path, model_name=None, audio=None):
    """Recognised words [(word, start, end)], plus the loudness envelope."""
    from faster_whisper.audio import decode_audio
    model = _load_model(model_name)
    if audio is None:
        audio = decode_audio(path, sampling_rate=16000)
    segments, _ = model.transcribe(
        audio, language="ar", task="transcribe", beam_size=1, vad_filter=True,
        word_timestamps=True, condition_on_previous_text=False,
    )
    words = _words_from(segments)
    # The voice detector discards some reciters entirely (loud, compressed or echoey
    # recordings). If it left too few words for the audio's length, listen again without it.
    secs = len(audio) / 16000
    if secs > 10 and len(words) < secs * MIN_WORDS_PER_SEC:
        segments, _ = model.transcribe(
            audio, language="ar", task="transcribe", beam_size=1, vad_filter=False,
            word_timestamps=True, condition_on_previous_text=False,
        )
        retry = _words_from(segments)
        print(f"   voice detector kept {len(words)} words in {secs:.0f}s; without it: {len(retry)}", flush=True)
        if len(retry) > len(words):
            words = retry
    env = rms_envelope(audio)
    thr = voice_threshold(env)
    words, n_added = fill_gaps(model, audio, words, env, thr)
    transcribe.env, transcribe.thr, transcribe.added, transcribe.audio = env, thr, n_added, audio
    return words


# ── Database ────────────────────────────────────────────────────────────
def db():
    conn = sqlite3.connect(DB_PATH, timeout=60)
    conn.row_factory = sqlite3.Row
    return conn


ORDER = os.getenv("ALIGN_ORDER", "shortest")   # "shortest" first, or "popular" (most listened first)
_sizes = {}


def _size(path):
    """File size as a stand-in for length (cached: the share is over the network)."""
    if path not in _sizes:
        try:
            _sizes[path] = os.path.getsize(path)
        except OSError:
            _sizes[path] = 0                    # missing file: handle it straight away
    return _sizes[path]


def next_track(conn):
    """The next recitation that still needs syncing: the shortest one by default,
    so short surahs are done first and long ones (al-Baqarah…) wait until the end."""
    rows = conn.execute("""
        SELECT t.id, t.name, t.file_path, t.surahs, COALESCE(l.c, 0) AS plays
        FROM track t
        LEFT JOIN (SELECT track_id, COUNT(*) c FROM listen_event GROUP BY track_id) l ON l.track_id = t.id
        WHERE (t.media_type IS NULL OR t.media_type != 'video')
          AND t.timings_source IS NULL AND (t.ayah_timings IS NULL OR t.ayah_timings = '')""").fetchall()
    if not rows:
        return None
    try:                                        # anything someone played in the last 2 hours goes first
        recent = {r[0] for r in conn.execute(
            "SELECT DISTINCT track_id FROM listen_event WHERE played_at > datetime('now', '-2 hours')")}
        now = [r for r in rows if r["id"] in recent]
        if now:
            return min(now, key=lambda r: (_size(r["file_path"]), r["id"]))
    except sqlite3.Error:
        pass
    if ORDER == "popular":
        return min(rows, key=lambda r: (-r["plays"], r["id"]))
    return min(rows, key=lambda r: (_size(r["file_path"]), r["id"]))


def save(conn, tid, surahs, timings, source, word_times=None):
    # Don't overwrite anything an admin did while we were working
    row = conn.execute("SELECT timings_source FROM track WHERE id = ?", (tid,)).fetchone()
    if row and row["timings_source"] not in (None, "", "auto-failed"):
        return
    conn.execute("UPDATE track SET ayah_timings = ?, word_timings = ?, timings_source = ?, "
                 "surahs = COALESCE(NULLIF(?, ''), surahs) WHERE id = ?",
                 (json.dumps(timings) if timings else None,
                  json.dumps(word_times, separators=(",", ":")) if word_times else None,
                  source, ",".join(map(str, surahs)), tid))
    conn.commit()


def in_hours():
    try:
        a, b = (int(x) for x in HOURS.split("-"))
    except ValueError:
        return True
    h = time.localtime().tm_hour
    return a <= h < b if a <= b else (h >= a or h < b)


_TRANSLATED = re.compile(r"translat|ترجم|tafsir|tafseer|تفسير|meaning", re.I)


def has_translation(name):
    """Recordings with a spoken translation (or commentary) between the ayat."""
    return bool(_TRANSLATED.search(name or ""))


def fa_sequence(hint, cands, margin=2):
    """The ayat forced alignment should look for. When the recognisers already placed
    some ayat, only the stretch they heard (plus a couple either side): an excerpt of
    a long surah can't be matched against the whole surah. Otherwise the whole surahs."""
    seen = {}
    for _, timings, _, _ in cands:
        for x in timings:
            lo, hi = seen.get(x[0], (x[1], x[1]))
            seen[x[0]] = (min(lo, x[1]), max(hi, x[1]))
    seq = []
    for s in hint:
        full = build_sequence([s])
        if s in seen:
            lo, hi = seen[s]
            full = [x for x in full if lo - margin <= x[1] <= hi + margin]
        seq += full
    return seq


def anchored_fa(fa, audio, timings, used, between=False):
    """Forced alignment for a long recording, a slice at a time. The ayat both
    recognisers agree on are anchors; between two anchors we know exactly which
    ayat must come, so each slice is matched against just those. A slice counts
    only if it puts its two anchors where the recognisers did.
    Returns (timings [[s, a, t]], word_times) for the ayat it could place."""
    SR = 16000
    secs = len(audio) / SR
    seq = build_sequence(used)
    pos = {(x[0], x[1]): k for k, x in enumerate(seq)}
    anchors = sorted((x[2], pos[(x[0], x[1])]) for x in timings if len(x) > 3 and x[3] and (x[0], x[1]) in pos)
    mono = []                                   # anchors in recitation order only
    for t, k in anchors:
        if not mono or (k > mono[-1][1] and t > mono[-1][0]):
            mono.append((t, k))
    pts = [(0.0, -1)] + mono + [(secs, len(seq))]
    gaps = [(k0, k1, t0, t1) for (t0, k0), (t1, k1) in zip(pts, pts[1:]) if k1 - k0 > 1 and t1 - t0 > 2]
    gaps.sort(key=lambda g: -(g[1] - g[0] - 1) / max(1.0, g[3] - g[2]))   # most missing ayat per second first
    budget, out_t, out_w = FA_LONG_BUDGET, [], []
    for k0, k1, t0, t1 in gaps:
        if t1 - t0 > FA_SLICE_MAX or t1 - t0 > budget:
            continue
        budget -= t1 - t0
        # from the opening anchor up to where the next agreed ayah starts (its text isn't needed)
        lo, hi = max(0, k0), k1 - 1
        a0, a1 = max(0.0, t0 - 0.5), (min(secs, t1) if k1 < len(seq) else secs)
        res = fa.align_known(audio[int(a0 * SR):int(a1 * SR)], seq[lo:hi + 1], norm, between=between)
        if not res:
            continue
        t, w, score = res
        if score < fa.MIN_SCORE:
            continue
        got = {(x[0], x[1]): round(x[2] + a0, 2) for x in t}
        sc = getattr(fa.align_known, "ayah_scores", {})
        ok = True
        if k0 >= 0:                             # the opening anchor lands where we trusted it, and sounds like it
            key = (seq[k0][0], seq[k0][1])
            if key not in got or abs(got[key] - t0) > AGREE_SECS or sc.get(key, -99) < fa.ANCHOR_MIN:
                ok = False
        inner = [sc.get((seq[k][0], seq[k][1]), -99) for k in range(k0 + 1, k1)]
        # every ayah in between must sound like itself: a wrong (too early) closing anchor squeezes them
        if not inner or min(inner) < 2 * fa.ANCHOR_MIN or sum(inner) / len(inner) < fa.ANCHOR_MIN:
            ok = False
        if not ok:
            continue
        inside = {(seq[k][0], seq[k][1]) for k in range(k0 + 1, k1)}
        for x, ws in zip(t, w):                 # only the ayat between the anchors
            if (x[0], x[1]) in inside:
                out_t.append([x[0], x[1], round(x[2] + a0, 2)])
                out_w.append([None if v is None else round(v + a0, 2) for v in ws])
    return out_t, out_w


PRIORITY = {"forced": 0, "anchored": 0, "tarteel": 1, "whisper": 2}    # who wins when methods disagree


def combine(cands):
    """Cross-check the methods ayah by ayah.
    cands: [(method, timings [[s, a, t], ...], word_times [[...], ...], coverage)].
    An ayah placed by two or more methods within AGREE_SECS of each other is
    confirmed, taking the time of the most precise of them (forced alignment, then
    Tarteel, then Whisper); otherwise the most reliable method that placed it wins,
    unconfirmed. Methods that covered too little of the recording
    don't get a say on their own.
    Returns (timings [[s, a, t, confirmed 0/1]], word_times, share confirmed)."""
    by_key = {}
    for method, timings, wt, cov in cands:
        for k, x in enumerate(timings):
            by_key.setdefault((x[0], x[1]), []).append(
                (method, x[2], wt[k] if wt and k < len(wt) else None, cov))
    out = []
    for (s, a), got in by_key.items():
        got.sort(key=lambda g: PRIORITY.get(g[0], 9))
        best = None
        for i in range(len(got)):              # biggest group of methods that agree with got[i]
            grp = [g for g in got if abs(g[1] - got[i][1]) <= AGREE_SECS]
            if len(grp) >= 2 and (best is None or len(grp) > len(best)):
                best = grp
        if best:                                # confirmed; the time comes from the most precise method
            g = min(best, key=lambda g: PRIORITY.get(g[0], 9))
            words = g[2] or next((x[2] for x in best if x[2]), None)
            out.append([s, a, round(g[1], 2), 1, words])
        else:
            trusted = [g for g in got if g[3] >= MIN_COVERAGE or g[0] in ("forced", "anchored")]
            if trusted:
                g = trusted[0]
                # placed between two agreed ayat, and its letters matched the sound: that counts as confirmed
                out.append([s, a, round(g[1], 2), 1 if g[0] == "anchored" else 0, g[2]])
    out.sort(key=lambda x: x[2])
    # times must increase through the recording; drop an ayah that breaks the order
    clean = []
    for x in out:
        if clean and x[2] <= clean[-1][2]:
            if x[3] > clean[-1][3]:
                clean[-1] = x
            continue
        clean.append(x)
    conf = sum(x[3] for x in clean) / len(clean) if clean else 0.0
    words = [x[4] for x in clean]
    return [x[:4] for x in clean], words, conf


def process(conn, row, verbose=False):
    t0 = time.time()
    surahs = [int(x) for x in (row["surahs"] or "").split(",") if x.strip().isdigit()]
    if not surahs:                              # use the title ("105. Al-Fil", "Surah Yasin"…) as a hint
        try:
            from quran_service import detect_surahs
            surahs = detect_surahs(row["name"])
        except Exception:
            pass
    if not surahs:                              # a clip titled with the ayah itself
        q = quoted_ayah(row["name"])
        if q:
            surahs = [q[0]]
    if not os.path.exists(row["file_path"]):
        save(conn, row["id"], [], [], "auto-failed")
        process.last = {"id": row["id"], "name": row["name"], "ok": False, "ayat": 0, "coverage": 0,
                        "surahs": surahs, "secs": 0, "at": time.time(), "note": "audio file not found"}
        return "missing file"
    full = transcribe(row["file_path"])
    words = [(w, st) for w, st, _ in full]
    audio = transcribe.audio
    env, thr = getattr(transcribe, "env", None), getattr(transcribe, "thr", 0)

    def snap(timings, wt):                       # ayah and word starts: from the sound itself
        if env is not None and len(env):
            for k, x in enumerate(timings):
                x[2] = refine_onset(env, thr, x[2])
                if k < len(wt) and wt[k]:
                    wt[k] = [w if w is None else refine_onset(env, thr, w, before=0.25, after=0.15) for w in wt[k]]
                    wt[k][0] = x[2]
        return timings, wt

    cands, notes, n_words = [], [], {"tarteel": len(words)}
    # 1. the Qur'an recogniser
    used, timings, cov = plan_and_align(words, surahs)
    timings, wt = snap(timings, list(getattr(plan_and_align, "word_times", [])))
    if timings:
        cands.append(("tarteel", timings, wt, cov))
    hint = surahs or used
    # 2. a larger general recogniser, independently
    if MODEL2.lower() not in ("off", "none", "0", "") and (not timings or cov < CROSSCHECK_BELOW):
        try:
            w2 = transcribe(row["file_path"], MODEL2, audio=audio)
            n_words["whisper"] = len(w2)
            u2, t2, c2 = plan_and_align([(w, st) for w, st, _ in w2], hint)
            t2, wt2 = snap(t2, list(getattr(plan_and_align, "word_times", [])))
            if t2:
                cands.append(("whisper", t2, wt2, c2))
                hint = hint or u2
        except Exception as e:
            notes.append(f"cross-check model error: {e}")
    # 3. forced alignment to the known text (title names the surah, short recording)
    if hint:
        try:
            import fa
            if fa.available():
                res = fa.align_known(audio, fa_sequence(hint, cands), norm, between=has_translation(row["name"]))
                if res:
                    t3, w3, score = res
                    notes.append(f"forced score {score:.2f}")
                    if score >= fa.MIN_SCORE and len(t3) >= 2:
                        cands.append(("forced", t3, w3, 1.0))
        except Exception as e:
            notes.append(f"forced alignment error: {e}")

    timings, wt, confirmed = combine(cands)
    # 4. long recordings: forced alignment between the agreed ayat, slice by slice
    used_now = []
    for x in timings:
        if x[0] not in used_now:
            used_now.append(x[0])
    n_expected = len(build_sequence(used_now or hint)) if hint else 0
    n_confirmed = sum(1 for x in timings if x[3])
    if (hint and n_expected and n_confirmed < 0.95 * n_expected and len(audio) / 16000 > 60
            and not any(c[0] == "forced" for c in cands)):
        try:
            import fa
            if fa.available():
                t4, w4 = anchored_fa(fa, audio, timings, used_now or hint, between=has_translation(row["name"]))
                if t4:
                    cands.append(("anchored", t4, w4, 1.0))
                    timings, wt, confirmed = combine(cands)
                    notes.append(f"anchored forced alignment placed {len(t4)} ayat between agreed ones")
        except Exception as e:
            notes.append(f"anchored alignment error: {e}")
    methods = [c[0] for c in cands]
    cov = max([c[3] for c in cands] or [0.0])
    used = []
    for x in timings:
        if x[0] not in used:
            used.append(x[0])
    ok = len(timings) >= 2 and (cov >= MIN_COVERAGE or "forced" in methods or "anchored" in methods)
    method = "+".join(methods) or "none"
    note = "; ".join(notes)
    save(conn, row["id"], used if ok else [], timings if ok else [], "auto" if ok else "auto-failed",
         wt if ok else None)
    process.last = {"id": row["id"], "name": row["name"], "ok": ok, "ayat": len(timings) if ok else 0,
                    "coverage": round(cov, 2), "confirmed": round(confirmed, 2), "surahs": used,
                    "secs": round(time.time() - t0, 1), "at": time.time(), "method": method, "note": note}
    msg = (f"#{row['id']} {row['name'][:60]!r}: words {n_words}, {len(timings)} ayat synced, "
           f"{confirmed:.0%} confirmed, coverage {cov:.0%}, surahs {used}, {time.time() - t0:.0f}s, "
           f"{method}{' (' + note + ')' if note else ''} -> {'auto' if ok else 'failed'}")
    if verbose:
        print(json.dumps(timings[:20]))
    return msg


def retry_quoted_clips():
    """Short clips that failed before because their title names no surah: try each once more,
    now that the ayah quoted in the title can be used as a hint."""
    done_file = os.path.join(os.path.dirname(os.environ.get("DB_PATH", "/data/music.db")), "aligner_retried.json")
    try:
        done = set(json.load(open(done_file)))
    except Exception:
        done = set()
    conn = db()
    try:
        rows = conn.execute("""SELECT id, name FROM track WHERE timings_source = 'auto-failed'
            AND (surahs IS NULL OR surahs = '') AND (media_type IS NULL OR media_type != 'video')""").fetchall()
        again = [r["id"] for r in rows if r["id"] not in done and quoted_ayah(r["name"])]
        for tid in again:
            conn.execute("UPDATE track SET timings_source = NULL WHERE id = ? AND timings_source = 'auto-failed'", (tid,))
        conn.commit()
        if again:
            print(f"Retrying {len(again)} short clips using the ayah in their title", flush=True)
            json.dump(sorted(done | set(again)), open(done_file, "w"))
    except Exception:
        traceback.print_exc()
    finally:
        conn.close()


def main_loop():
    os.nice(10)
    try:
        import fa
        fa_ok = fa.available()
    except Exception:
        fa_ok = False
    print(f"Aligner started: model={MODEL} cross-check={MODEL2} (below {CROSSCHECK_BELOW:.0%}) threads={THREADS} hours={HOURS} "
          f"forced-alignment={'on' if fa_ok else 'off'}", flush=True)
    write_status(state="starting", model=MODEL, hours=HOURS)
    retry_quoted_clips()
    while True:
        if not in_hours():
            write_status(state="paused", current=None)
            time.sleep(600)
            continue
        conn = db()
        row = None
        try:
            row = next_track(conn)
            if not row:
                write_status(state="idle", current=None)
                time.sleep(IDLE_SLEEP)
                continue
            write_status(state="working", current={"id": row["id"], "name": row["name"], "since": time.time()})
            process.last = None
            print(process(conn, row), flush=True)
            r = process.last
        except Exception:
            traceback.print_exc()
            try:
                save(conn, row["id"], [], [], "auto-failed")
            except Exception:
                pass
            r = {"id": row["id"], "name": row["name"], "ok": False, "ayat": 0, "coverage": 0,
                 "surahs": [], "secs": 0, "at": time.time(), "note": "error while processing"} if row else None
            time.sleep(30)
        finally:
            conn.close()
        if r:
            _status["done"] += 1
            _status["ok" if r["ok"] else "failed"] += 1
            _status["secs"] += r["secs"]
            _status["recent"] = ([r] + _status["recent"])[:15]
            write_status(current=None)


# ── Self-test (no model needed) ─────────────────────────────────────────
def self_test():
    import random
    random.seed(7)

    def fake_transcript(seq, noise=0.15, start_at=0.0, intro_words=8):
        words, t = [], start_at
        for _ in range(intro_words):                       # isti'adha / basmala / talk
            words.append(("اعوذ", t)); t += 0.6
        truth = []
        for s, a, aw in seq:
            truth.append([s, a, round(t, 2)])
            for w in aw:
                r = random.random()
                if r < noise / 3:
                    continue                                # word not recognised
                if r < noise:
                    w = w[:-1] + "ه" if len(w) > 2 else w   # misheard letter
                words.append((w, t)); t += 0.55
            t += 1.5                                        # breath between ayat
        return words, truth

    def check(name, surahs, seq, words, truth, tol=1.2):
        used, got, cov = plan_and_align(words, surahs)
        gt = {}
        for s, a, t in truth:                      # an ayah can be recited more than once
            gt.setdefault((s, a), []).append(t)
        hits = sum(1 for s, a, t in got if any(abs(x - t) <= tol for x in gt.get((s, a), [])))
        wrong = len(got) - hits
        print(f"{name:42} found {len(got):4}/{len(truth):4}  correct {hits:4}  wrong {wrong:3}  coverage {cov:.0%}  surahs {used[:4]}")
        if os.getenv("ALIGN_DEBUG"):
            print("   words", " ".join(w for w, _ in words[:30]), "| total", len(words))
            print("   got  ", [(s, a) for s, a, _ in got][:40])
            print("   truth", [(s, a) for s, a, _ in truth][:40])
            ft, _ = align_free(words)
            print("   free ", [(s, a) for s, a, _ in ft][:40], "explained", round(explained(words, ft), 2), "vs", round(explained(words, got), 2))
        return hits / max(1, len(truth)), wrong

    results = []
    seq = build_sequence([67]); w, tr = fake_transcript(seq)
    results.append(check("Al-Mulk, 15% noise", [67], seq, w, tr))
    seq = build_sequence([55]); w, tr = fake_transcript(seq, noise=0.2)
    results.append(check("Ar-Rahman (repeated refrain), 20% noise", [55], seq, w, tr))
    seq = build_sequence([56, 67]); w, tr = fake_transcript(seq)
    results.append(check("Al-Waqi'ah + Al-Mulk", [56, 67], seq, w, tr))
    seq = build_sequence([2], (2, 142))[:60]; w, tr = fake_transcript(seq)
    results.append(check("Baqarah from 2:142 (starts mid-surah)", [2], seq, w, tr))
    seq = build_sequence([18], (18, 1))[:40]; w, tr = fake_transcript(seq)
    results.append(check("Unknown title -> detect Al-Kahf", [], seq, w, tr))
    seq = build_sequence([36]); w, tr = fake_transcript(seq, noise=0.35)
    results.append(check("Ya-Sin, 35% noise", [36], seq, w, tr))
    # Recitations that jump around
    fat = build_sequence([1])
    baq = build_sequence([2])
    seq = fat + baq[:20] + fat + baq[20:40]; w, tr = fake_transcript(seq)
    results.append(check("Taraweeh: Fatiha, 2:1-20, Fatiha, 2:21-40", [2], seq, w, tr))
    seq = build_sequence([112]) + fat + build_sequence([67])[:10] + build_sequence([36])[:12]
    w, tr = fake_transcript(seq)
    results.append(check("Compilation 112, 1, 67, 36 (title unknown)", [], seq, w, tr))
    mulk = build_sequence([67])
    seq = mulk[:10] + mulk[4:10] + mulk[10:20]; w, tr = fake_transcript(seq)
    results.append(check("Reciter repeats 67:5-10", [67], seq, w, tr))
    ok = all(r[0] >= 0.85 and r[1] <= max(2, 0.03 * 100) for r in results)
    print("SELF-TEST", "PASSED" if ok else "FAILED")
    return ok


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--track", type=int)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        sys.exit(0 if self_test() else 1)
    if args.track:
        c = db()
        r = c.execute("SELECT id, name, file_path, surahs FROM track WHERE id = ?", (args.track,)).fetchone()
        if not r:
            sys.exit("no such track")
        c.execute("UPDATE track SET timings_source = NULL WHERE id = ? AND timings_source IN ('auto', 'auto-failed')", (args.track,))
        c.commit()
        print(process(c, r, verbose=True))
        sys.exit(0)
    main_loop()
