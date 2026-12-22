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
ANCHOR_MIN = float(os.getenv("FA_ANCHOR_MIN", "-1.5"))   # an anchor ayah's own letters must match this well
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


def _surah(n):
    if n not in _text:
        with open(os.path.join(QURAN_DIR, "s", f"{n}.json"), encoding="utf-8") as f:
            d = json.load(f)
        _text[n] = (d["ar"], d.get("tj") or [[] for _ in d["ar"]])
    return _text[n]


def ayat_text(n):
    """Raw Uthmani text of each ayah of surah n."""
    return _surah(n)[0]


# Tajweed rule codes, as built by tools/build_tajweed.py
H_WASL, SILENT, LAM_SHAMS = 0, 1, 16
IQLAB, IDGHAM_GHUNNAH, IDGHAM_NO_GHUNNAH, IDGHAM_MUTAJANISAYN, IDGHAM_MUTAQARIBAYN = 10, 11, 12, 13, 14
_TANWEEN = {"\u064B": "\u064E", "\u08F0": "\u064E",       # fathatan -> fatha
            "\u064C": "\u064F", "\u08F1": "\u064F",       # dammatan -> damma
            "\u064D": "\u0650", "\u08F2": "\u0650"}       # kasratan -> kasra


def spoken(text, spans):
    """The ayah as it is recited, following its tajweed marks, with the same words
    (so word counts don't change): silent letters, the lam of "al-" before a sun
    letter and a joining alif in mid-recitation are dropped; noon/tanween turns
    into meem before ب (iqlab) and merges into the next letter (idgham)."""
    code = {}
    for a, b, c in spans or []:
        for i in range(a, b):
            code[i] = c
    out = []
    for i, ch in enumerate(text):
        c = code.get(i)
        if c in (H_WASL, SILENT, LAM_SHAMS):
            if ch.isspace():
                out.append(ch)
            continue
        if c == IQLAB:
            if ch == "\u0646":                       # noon -> meem
                out.append("\u0645"); continue
            if ch in _TANWEEN:                       # -an/-in/-un -> -am/-im/-um
                out.append(_TANWEEN[ch] + "\u0645"); continue
        if c in (IDGHAM_GHUNNAH, IDGHAM_NO_GHUNNAH):
            if ch == "\u0646":                       # noon merges into the next letter
                continue
            if ch in _TANWEEN:
                out.append(_TANWEEN[ch]); continue
        if c in (IDGHAM_MUTAJANISAYN, IDGHAM_MUTAQARIBAYN) and "\u0621" <= ch <= "\u064A":
            continue                                 # first of two merged letters
        out.append(ch)
    return "".join(out)


def romanise(word, uro, labels):
    r = uro.romanize_string(_MARKS.sub("", word)).lower()
    r = "".join(c for c in r if c in labels and c not in "-*")
    return re.sub(r"(.)\1+", r"\1", r)        # "yaaaayuhaa" -> "yayuha": repeats need a blank between in CTC


def build_words(sequence, norm, uro, labels, last_words=None):
    """One entry per spoken word: (ayah index in sequence, first and last norm-token
    index it stands for, romanised letters). Ayah word counts follow norm(), so the
    read-along's word glow lines up."""
    out = []
    for k, (s, a, aw) in enumerate(sequence):
        text, tj = _surah(s)[0][a - 1], _surah(s)[1][a - 1]
        raw, said = text.split(), spoken(text, tj).split()
        if len(said) != len(raw):                    # safety: never change the word count
            said = raw
        pos = 0
        for tok, sp in zip(raw, said):
            if last_words and k == len(sequence) - 1 and pos >= last_words:
                break                                # only the start of the last ayah
            n = len(norm(tok))
            if n == 0 or not _ARABIC.search(tok):
                continue
            rom = romanise(sp, uro, labels) or romanise(tok, uro, labels)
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
            # MMS_FA already returns log-probabilities, with the star column (log 1 = 0: free) appended
            em, _ = model(torch.from_numpy(np.ascontiguousarray(chunk, dtype=np.float32)).unsqueeze(0))
            out.append(em[0].numpy())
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
    per_tok = [[] for _ in range(L)]
    for t in range(T - 1, -1, -1):
        if s % 2 == 1:
            first[s // 2] = t
            tok_lp.append(lp[t, ext[s]])
            per_tok[s // 2].append(lp[t, ext[s]])
        s -= int(back[t, s])
    viterbi.token_scores = [float(np.mean(x)) if x else float("-inf") for x in per_tok]
    return first, float(np.mean(tok_lp)) if tok_lp else float("-inf")


def align_known(audio, sequence, norm, last_words=None, between=False):
    """between=True: allow other speech between ayat (e.g. a spoken translation after each one)."""
    return _align_known(audio, sequence, norm, last_words, between)


def _align_known(audio, sequence, norm, last_words=None, between=False):
    """Times for every ayah of `sequence` (from align.build_sequence) in `audio`.
    Returns (timings [[s, a, t]], word_times [[t, ...] per ayah], score) or None."""
    secs = len(audio) / SR
    if secs > MAX_SECS or not sequence:
        return None
    _, labels, uro = _load()
    words = build_words(sequence, norm, uro, labels, last_words)
    if not words:
        return None
    star = labels["*"]
    tokens, starts = [star], []                       # star: isti'adha, basmala, du'a… before
    prev_k = words[0][0]
    for k, _, _, rom in words:
        if between and k != prev_k:                   # a new ayah: room for a translation in between
            tokens.append(star)
        prev_k = k
        starts.append(len(tokens))
        tokens += [labels[c] for c in rom]
    tokens.append(star)                               # …and anything after
    lp, frame = emissions(audio)
    if len(lp) * (2 * len(tokens) + 1) > 3e8:          # too big for memory
        return None
    first, _ = viterbi(lp, np.array(tokens))
    if first is None:
        return None
    # how well the sound matches the letters (mean log-prob per letter; the free star
    # token is left out, or it would flatter the score)
    tsc = viterbi.token_scores
    letter = [tsc[st + i] for (_, _, _, rom), st in zip(words, starts) for i in range(len(rom))]
    score = float(np.mean(letter)) if letter else float("-inf")
    per_ayah = {}
    for (k, _, _, rom), st in zip(words, starts):
        per_ayah.setdefault(k, []).extend(tsc[st:st + len(rom)])
    align_known.ayah_scores = {(sequence[k][0], sequence[k][1]): float(np.mean(v)) for k, v in per_ayah.items() if v}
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
