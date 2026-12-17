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
IDLE_SLEEP = int(os.getenv("ALIGN_IDLE_SLEEP", "900"))  # seconds between scans when all done
MIN_COVERAGE = float(os.getenv("ALIGN_MIN_COVERAGE", "0.35"))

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


def align(words, sequence, start_ptr=0):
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
            # start here (earlier ayat not heard): small cost per skipped ayah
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
        out.append([s, a, round(words[cands[j][ci][0]][1], 2)])
        end = back[j][ci]
    out.reverse()
    clean = []
    for x in out:                      # times must increase
        if not clean or x[2] > clean[-1][2]:
            clean.append(x)
    return clean


def build_sequence(surahs, start=None):
    seq = []
    for s in surahs:
        for a, aw in surah_words(s):
            if start and (s, a) < start:
                continue
            seq.append((s, a, aw))
    return seq


def plan_and_align(words, surahs):
    """Decide what is recited and align it. Returns (surahs, timings, coverage)."""
    if surahs:
        cands = [(s, a, aw) for s in surahs for a, aw in surah_words(s)]
        sc, start, ptr = find_start(words, cands)
        first = [(s_, a_) for s_, a_, _ in cands]
        if not start or sc < 0.7 or first.index(start) <= 10:
            start, ptr = (surahs[0], 1), 0     # normal case: recitation starts at the beginning
    else:
        # Unknown surah: try every ayah opening in the Qur'an (slower, once per track)
        cands = [(s, a, aw) for s in range(1, 115) for a, aw in surah_words(s) if len(aw) >= 3]
        sc, start, ptr = find_start(words, cands, probe=80)
        if not start or sc < 0.8:
            return [], [], 0.0
        # follow on through the following surahs as far as the audio goes
        need, s, surahs = len(words) * 1.3, start[0], []
        total = 0
        while s <= 114 and total < need:
            surahs.append(s)
            total += sum(len(aw) for a, aw in surah_words(s) if (s, a) >= start)
            s += 1
    seq = build_sequence(surahs, start)
    timings = align(words, seq, max(0, ptr - 2))
    # coverage = ayat found / ayat that could fit in the audio
    expected = 0
    budget = len(words)
    for _, _, aw in seq:
        if budget <= 0:
            break
        expected += 1
        budget -= len(aw)
    coverage = len(timings) / max(1, expected)
    used = sorted({t[0] for t in timings}) or surahs
    return used, timings, coverage


# ── Speech recognition ──────────────────────────────────────────────────
_model = None


def transcribe(path):
    global _model
    from faster_whisper import WhisperModel
    if _model is None:
        _model = WhisperModel(MODEL, device="cpu", compute_type="int8", cpu_threads=THREADS)
    segments, _ = _model.transcribe(
        path, language="ar", task="transcribe", beam_size=1, vad_filter=True,
        word_timestamps=True, condition_on_previous_text=False,
    )
    words = []
    for seg in segments:
        for w in (seg.words or []):
            for part in norm(w.word):
                words.append((part, float(w.start)))
    return words


# ── Database ────────────────────────────────────────────────────────────
def db():
    conn = sqlite3.connect(DB_PATH, timeout=60)
    conn.row_factory = sqlite3.Row
    return conn


def next_track(conn):
    """Most-listened recitation that still needs syncing."""
    return conn.execute("""
        SELECT t.id, t.name, t.file_path, t.surahs
        FROM track t
        LEFT JOIN (SELECT track_id, COUNT(*) c FROM listen_event GROUP BY track_id) l ON l.track_id = t.id
        WHERE (t.media_type IS NULL OR t.media_type != 'video')
          AND t.timings_source IS NULL AND (t.ayah_timings IS NULL OR t.ayah_timings = '')
        ORDER BY COALESCE(l.c, 0) DESC, t.id
        LIMIT 1""").fetchone()


def save(conn, tid, surahs, timings, source):
    # Don't overwrite anything an admin did while we were working
    row = conn.execute("SELECT timings_source FROM track WHERE id = ?", (tid,)).fetchone()
    if row and row["timings_source"] not in (None, "", "auto-failed"):
        return
    conn.execute("UPDATE track SET ayah_timings = ?, timings_source = ?, surahs = COALESCE(NULLIF(?, ''), surahs) WHERE id = ?",
                 (json.dumps(timings) if timings else None, source, ",".join(map(str, surahs)), tid))
    conn.commit()


def in_hours():
    try:
        a, b = (int(x) for x in HOURS.split("-"))
    except ValueError:
        return True
    h = time.localtime().tm_hour
    return a <= h < b if a <= b else (h >= a or h < b)


def process(conn, row, verbose=False):
    t0 = time.time()
    surahs = [int(x) for x in (row["surahs"] or "").split(",") if x.strip().isdigit()]
    if not os.path.exists(row["file_path"]):
        save(conn, row["id"], [], [], "auto-failed")
        return "missing file"
    words = transcribe(row["file_path"])
    used, timings, cov = plan_and_align(words, surahs)
    ok = len(timings) >= 2 and cov >= MIN_COVERAGE
    save(conn, row["id"], used if ok else [], timings if ok else [], "auto" if ok else "auto-failed")
    msg = (f"#{row['id']} {row['name'][:60]!r}: {len(words)} words, {len(timings)} ayat synced, "
           f"coverage {cov:.0%}, surahs {used}, {time.time() - t0:.0f}s -> {'auto' if ok else 'failed'}")
    if verbose:
        print(json.dumps(timings[:20]))
    return msg


def main_loop():
    os.nice(10)
    print(f"Aligner started: model={MODEL} threads={THREADS} hours={HOURS}", flush=True)
    while True:
        if not in_hours():
            time.sleep(600)
            continue
        conn = db()
        try:
            row = next_track(conn)
            if not row:
                conn.close()
                time.sleep(IDLE_SLEEP)
                continue
            print(process(conn, row), flush=True)
        except Exception:
            traceback.print_exc()
            try:
                save(conn, row["id"], [], [], "auto-failed")
            except Exception:
                pass
            time.sleep(30)
        finally:
            conn.close()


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

    def check(name, surahs, seq, words, truth, tol=1.0):
        used, got, cov = plan_and_align(words, surahs)
        gt = {(s, a): t for s, a, t in truth}
        hits = sum(1 for s, a, t in got if (s, a) in gt and abs(gt[(s, a)] - t) <= tol)
        wrong = len(got) - hits
        print(f"{name:42} found {len(got):4}/{len(truth):4}  correct {hits:4}  wrong {wrong:3}  coverage {cov:.0%}  surahs {used[:4]}")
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
