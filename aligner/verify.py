#!/usr/bin/env python3
"""Listen to the library and check each file really is Qur'an being recited.

For each file, three short parts (from the start, middle and end) are transcribed with the
Qur'an speech model, and we measure how much of what it heard is word-for-word Qur'an
(runs of 3 words found in the mushaf). A general Whisper model also checks the speech is
Arabic at all. Lectures, duas, nasheeds, reactions, news and talks score low.

The library is read-only here, so this only writes a report:
    data/fetch/audio_check.json   {path: {"mtime", "score", "arabic", "verdict"}}
`bash tools/fetch_media.sh --audit` then moves the files whose verdict is "not quran".

Run on web-vm (uses the aligner container and the GPU):
    docker exec -it quran-aligner python verify.py             # videos + YouTube audio
    docker exec -it quran-aligner python verify.py --all       # every file
    docker exec -it quran-aligner python verify.py --show      # list what it found
It remembers results, so you can stop it and run it again to carry on.
"""
import argparse
import json
import os
import sys
import time

import align

REPORT = os.path.join(os.path.dirname(align.DB_PATH), "fetch", "audio_check.json")
QURAN_AT, NOT_BELOW = 0.45, 0.20      # share of what was heard that follows one passage of the Qur'an
WINDOW = 25.0                          # seconds per sample
VERSION = 3                            # results from older versions get checked again
MIN_WORDS = 15                         # fewer words than this in a sample = it didn't hear properly
LANG_MODEL = os.getenv("VERIFY_LANG_MODEL", "small")

_index = None


def quran_index():
    """Every run of 3 words in the Qur'an → its positions in the whole text, in order."""
    global _index
    if _index is None:
        _index, pos = {}, 0
        for n in range(1, 115):
            words = [align._bare(w) for _, aw in align.surah_words(n) for w in aw]
            words = [w for w in words if len(w) > 1]   # the same filtering as what was heard
            for i in range(len(words) - 2):
                _index.setdefault((words[i], words[i + 1], words[i + 2]), []).append(pos + i)
            pos += len(words) + 10                 # a gap so runs don't join across surahs
    return _index


def quran_share(words):
    """Share of what was heard that follows ONE passage of the Qur'an in order.
    Recitation scores high even with recognition mistakes; a dua or talk that only
    quotes a phrase here and there scores low."""
    w = [align._bare(x) for x in words if len(align._bare(x)) > 1]
    grams = [(w[i], w[i + 1], w[i + 2]) for i in range(len(w) - 2)]
    if len(grams) < 4:
        return None                                # too little speech to say
    idx = quran_index()
    votes = {}
    for j, g in enumerate(grams):
        for p in idx.get(g, ())[:50]:              # very common phrases add nothing
            votes.setdefault((p - j) // 6, set()).add(j)
    if not votes:
        return 0.0
    best = max(votes, key=lambda k: len(votes[k]))
    near = votes[best] | votes.get(best - 1, set()) | votes.get(best + 1, set())
    return len(near) / len(grams)


def _hear(model, piece):
    """Recognised words in a sample. The voice detector drops some echoey mosque and broadcast
    audio entirely, so when it leaves too little, listen again without it (as the aligner does)."""
    best = []
    for vad in (True, False):
        segs, _ = model.transcribe(piece, language="ar", task="transcribe", beam_size=1, vad_filter=vad,
                                   condition_on_previous_text=False)
        words = [w for seg in segs for w in align.norm(seg.text)]
        if len(words) > len(best):
            best = words
        if len(best) >= MIN_WORDS:
            break
    return best


def check(path, debug=False):
    from faster_whisper.audio import decode_audio
    audio = decode_audio(path, sampling_rate=16000)
    secs = len(audio) / 16000
    if secs < 8:
        return {"score": None, "arabic": None, "verdict": "too short"}
    # Prayers are mostly not recitation (takbir, ruku', sujud, pauses, qunoot), so long
    # recordings get more samples: up to 8, spread from 5% to 95% of the way through.
    n = max(3, min(8, int(secs // 150) + 1))
    span = max(0.0, secs - WINDOW)
    starts = sorted({round(span * (0.05 + 0.9 * k / (n - 1)), 1) for k in range(n)}) if span else [0.0]
    quran_model = align._load_model()              # the Qur'an model
    general = None
    try:
        general = align._load_model(LANG_MODEL)    # a general model: second opinion + language
    except Exception as e:
        print("  (second model unavailable:", e, ")", flush=True)
    shares, arabic, heard = [], [], 0
    for s in starts:
        piece = audio[int(s * 16000):int((s + WINDOW) * 16000)]
        if len(piece) < 16000 * 5:
            continue
        w1 = _hear(quran_model, piece)
        sh = quran_share(w1)
        w2 = []
        if general is not None and (sh is None or sh < QURAN_AT):
            w2 = _hear(general, piece)              # only ask it when the Qur'an model wasn't sure
            sh2 = quran_share(w2)
            if sh2 is not None and (sh is None or sh2 > sh):
                sh = sh2
        if max(len(w1), len(w2)) >= MIN_WORDS:
            heard += 1
        if sh is not None:
            shares.append(sh)
        if general is not None:
            try:
                code, prob, _ = general.detect_language(piece)
                arabic.append(code == "ar" and prob > 0.4)
            except Exception:
                pass
        if debug:
            print(f"    {s:7.0f}s  quran-model {len(w1):3d} words  general {len(w2):3d}  share {sh}  "
                  f"{' '.join(w1[:10])}", flush=True)
    # Judge by where recitation is happening: the second-best sample (the best one alone
    # could be a quoted ayah in a talk). A dua or lecture stays low in every sample.
    ranked = sorted(shares, reverse=True)
    score = round(ranked[1] if len(ranked) > 2 else ranked[-1], 3) if ranked else None
    is_ar = (sum(arabic) / len(arabic) >= 0.5) if arabic else None
    if score is not None and score >= QURAN_AT:
        verdict = "quran"
    elif is_ar is False and (score is None or score < NOT_BELOW):
        verdict = "not quran"                      # clearly not Arabic speech (talk, reaction, news…)
    elif score is not None and score < NOT_BELOW and heard >= 3:
        verdict = "not quran"                      # plenty of clear Arabic speech, none of it Qur'an
    else:
        verdict = "unsure"                         # not enough to go on: leave it alone
    return {"score": score, "arabic": is_ar, "heard": heard, "verdict": verdict}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all", action="store_true", help="every file, not just videos and audio from YouTube")
    ap.add_argument("--show", action="store_true", help="list the results so far")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--file", help="check files whose name contains this, showing each sample (to test)")
    args = ap.parse_args()

    os.makedirs(os.path.dirname(REPORT), exist_ok=True)
    try:
        rep = json.load(open(REPORT))
    except Exception:
        rep = {}
    if args.show:
        for v in ("not quran", "unsure"):
            items = [(p, r) for p, r in rep.items() if r.get("verdict") == v]
            print(f"\n== {v}: {len(items)}")
            for p, r in sorted(items, key=lambda x: x[1].get("score") or 0):
                print(f"  {r.get('score')!s:>5}  {'ar' if r.get('arabic') else '  '}  {os.path.basename(p)}")
        n = {}
        for r in rep.values():
            n[r.get("verdict")] = n.get(r.get("verdict"), 0) + 1
        print("\n", n)
        return

    conn = align.db()
    rows = conn.execute("SELECT file_path, media_type FROM track").fetchall()
    conn.close()
    files = [r["file_path"] for r in rows if r["file_path"] and os.path.exists(r["file_path"])]
    if not args.all:
        # videos, then audio downloaded from YouTube (named in the downloader's index)
        idx = {}
        try:
            idx = json.load(open(os.path.join(os.path.dirname(REPORT), "library_index.json")))
        except Exception:
            pass
        files = [p for p in files if p.startswith("/music/videos/") or str(idx.get(p, {}).get("src", "")).startswith("yt:")]
    # new files, changed files, and anything not judged "quran" by an older version of this check
    todo = [p for p in files if rep.get(p, {}).get("mtime") != int(os.path.getmtime(p))
            or (rep[p].get("verdict") != "quran" and rep[p].get("v") != VERSION)]
    todo.sort(key=lambda p: (not p.startswith("/music/videos/"), p))
    left = len(todo)                               # before --limit / --file cut it down
    if args.file:
        todo = [p for p in files if args.file.lower() in os.path.basename(p).lower()]
    if args.limit:
        todo = todo[:args.limit]
    print(f"Checking {len(todo)} files now. Of {len(files)} in total, {len(files) - left} are done and {left} still to do.",
          flush=True)
    t0 = time.time()
    for i, p in enumerate(todo, 1):
        try:
            r = check(p, debug=bool(args.file))
        except Exception as e:
            r = {"score": None, "arabic": None, "verdict": "unsure", "error": str(e)[:200]}
        r["mtime"] = int(os.path.getmtime(p))
        r["v"] = VERSION
        rep[p] = r
        mark = {"quran": "✓", "not quran": "✗"}.get(r["verdict"], "?")
        print(f"[{i}/{len(todo)}] {mark} {r.get('score')!s:>5}  {os.path.basename(p)}", flush=True)
        if i % 10 == 0 or i == len(todo):
            json.dump(rep, open(REPORT + ".tmp", "w"))
            os.replace(REPORT + ".tmp", REPORT)
    if todo:
        print(f"Done in {(time.time() - t0) / 60:.0f} min. Now run: bash tools/fetch_media.sh --audit --dry-run")


if __name__ == "__main__":
    sys.exit(main())
