"""Forced alignment: when the track title tells us exactly which surah is recited,
find *when* each word of that known text is said, instead of trying to recognise it.

Used by align.py as a fallback for short recordings that speech recognition
couldn't follow (loud, compressed or echoey audio). Model: Meta's MMS forced
aligner (torchaudio.pipelines.MMS_FA), which works on romanised text, so the
Arabic is first romanised with uroman.
"""
import json
import os
import re

import numpy as np

QURAN_DIR = os.getenv("QURAN_DIR", "/quran")
MAX_SECS = float(os.getenv("FA_MAX_SECS", "600"))        # only short recordings (memory/time)
MIN_SCORE = float(os.getenv("FA_MIN_SCORE", "-2.5"))     # mean log-prob per letter to accept
THREADS = int(os.getenv("ALIGN_THREADS", "2"))
SR = 16000

# Qur'anic marks uroman would spell out ("maddah"…) or that aren't pronounced.
_MARKS = re.compile("[\u0653-\u0655\u06D6-\u06ED\u0640\u08D3-\u08FF]")
_ARABIC = re.compile("[\u0621-\u064A]")

_model = _labels = _uroman = None
_text = {}


def available():
    try:
        import torch, torchaudio, uroman  # noqa: F401
        return True
    except Exception:
        return False


def _load():
    global _model, _labels, _uroman
    if _model is None:
        import torch, torchaudio, uroman
        torch.set_num_threads(THREADS)
        bundle = torchaudio.pipelines.MMS_FA
        _model = bundle.get_model(with_star=True).eval()
        _labels = bundle.get_dict(star="*")
        _uroman = uroman.Uroman()
        print("Forced aligner loaded (MMS_FA)", flush=True)
    return _model, _labels, _uroman


def ayat_text(n):
    """Raw Uthmani text of each ayah of surah n."""
    if n not in _text:
        with open(os.path.join(QURAN_DIR, "s", f"{n}.json"), encoding="utf-8") as f:
            _text[n] = json.load(f)["ar"]
    return _text[n]


def romanise(word, uro, labels):
    r = uro.romanize_string(_MARKS.sub("", word)).lower()
    r = "".join(c for c in r if c in labels and c not in "-*")
    return re.sub(r"(.)\1+", r"\1", r)        # "yaaaayuhaa" -> "yayuha": repeats need a blank between in CTC


def build_words(sequence, norm, uro, labels):
    """One entry per spoken word: (ayah index in sequence, first and last norm-token
    index it stands for, romanised letters). Ayah word counts follow norm(), so the
    read-along's word glow lines up."""
    out = []
    for k, (s, a, aw) in enumerate(sequence):
        raw = ayat_text(s)[a - 1].split()
        pos = 0
        for tok in raw:
            n = len(norm(tok))
            if n == 0 or not _ARABIC.search(tok):
                continue
            rom = romanise(tok, uro, labels)
            if rom:
                out.append((k, pos, min(pos + n, len(aw)) - 1, rom))
            pos += n
    return out


def emissions(audio):
    """Log-probabilities per 20 ms frame, in 30 s pieces to keep memory flat."""
    import torch
    model, _, _ = _load()
    out, step = [], SR * 30
    with torch.inference_mode():
        for i in range(0, len(audio), step):
            chunk = audio[i:i + step]
            if len(chunk) < SR // 4:
                break
            em, _ = model(torch.from_numpy(np.ascontiguousarray(chunk, dtype=np.float32)).unsqueeze(0))
            out.append(torch.log_softmax(em[0], dim=-1).numpy())
    lp = np.concatenate(out)
    return lp, (len(audio) / SR) / len(lp)


def viterbi(lp, tokens, blank=0):
    """Best CTC path for the token sequence. Returns (first frame of each token,
    mean log-prob of the frames on tokens) or (None, -inf) if it can't fit."""
    T, L = len(lp), len(tokens)
    S = 2 * L + 1
    if T < L:
        return None, float("-inf")
    ext = np.full(S, blank, dtype=np.int64)
    ext[1::2] = tokens
    skip = np.zeros(S, dtype=bool)                  # s-2 -> s allowed (different letters)
    skip[3::2] = ext[3::2] != ext[1:-2:2]
    NEG = -1e30
    alpha = np.full(S, NEG)
    alpha[0] = lp[0, blank]
    alpha[1] = lp[0, ext[1]]
    back = np.zeros((T, S), dtype=np.int8)          # 0 stay, 1 from s-1, 2 from s-2
    for t in range(1, T):
        a1 = np.concatenate(([NEG], alpha[:-1]))
        a2 = np.concatenate(([NEG, NEG], alpha[:-2]))
        a2 = np.where(skip, a2, NEG)
        stack = np.stack([alpha, a1, a2])
        choice = stack.argmax(0)
        back[t] = choice
        alpha = stack[choice, np.arange(S)] + lp[t, ext]
    s = S - 1 if alpha[S - 1] >= alpha[S - 2] else S - 2
    if alpha[s] <= NEG / 2:
        return None, float("-inf")
    first = [None] * L
    tok_lp = []
    for t in range(T - 1, -1, -1):
        if s % 2 == 1:
            first[s // 2] = t
            tok_lp.append(lp[t, ext[s]])
        s -= int(back[t, s])
    return first, float(np.mean(tok_lp)) if tok_lp else float("-inf")


def align_known(audio, sequence, norm):
    """Times for every ayah of `sequence` (from align.build_sequence) in `audio`.
    Returns (timings [[s, a, t]], word_times [[t, ...] per ayah], score) or None."""
    secs = len(audio) / SR
    if secs > MAX_SECS or not sequence:
        return None
    _, labels, uro = _load()
    words = build_words(sequence, norm, uro, labels)
    if not words:
        return None
    star = labels["*"]
    tokens, starts = [star], []                       # star: isti'adha, basmala, du'a… before
    for _, _, _, rom in words:
        starts.append(len(tokens))
        tokens += [labels[c] for c in rom]
    tokens.append(star)                               # …and anything after
    lp, frame = emissions(audio)
    if len(lp) * (2 * len(tokens) + 1) > 3e8:          # too big for memory
        return None
    first, score = viterbi(lp, np.array(tokens))
    if first is None:
        return None
    wt = [[None] * len(aw) for _, _, aw in sequence]
    timings = []
    for (k, p0, p1, _), st in zip(words, starts):
        t = round(first[st] * frame, 2)
        for p in range(p0, p1 + 1):
            wt[k][p] = t
    for k, (s, a, _) in enumerate(sequence):
        known = [t for t in wt[k] if t is not None]
        if known:
            wt[k][0] = wt[k][0] if wt[k][0] is not None else known[0]
            timings.append([s, a, wt[k][0]])
    return timings, [w for w in wt if any(x is not None for x in w)], score
