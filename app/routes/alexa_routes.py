"""Alexa skill: "Alexa, ask <invocation> to play Surah Al-Kahf by Mishary".

Plays recitations on Echo speakers and Echo Show through Alexa's AudioPlayer, carries on
with the reciter's next surah, and handles pause / resume / next / previous by voice or
the device's buttons. Setup steps: docs/ALEXA.md. Disabled until ALEXA_SKILL_ID is set.
"""
import base64
import difflib
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from flask import Blueprint, abort, current_app, jsonify, request

from app.models import Track
from app.routes.stream_routes import media_links

alexa_bp = Blueprint("alexa", __name__)


# ── Request verification (Amazon's rules for skills hosted on your own server) ──

_cert_cache = {}


def _verify_request(body: bytes, headers) -> bool:
    if current_app.config.get("ALEXA_SKIP_VERIFY"):      # local testing only
        return True
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.x509.verification import PolicyBuilder, Store
    from cryptography.x509 import DNSName

    url = headers.get("SignatureCertChainUrl", "")
    sig = headers.get("Signature-256", "")
    u = urllib.parse.urlsplit(url)
    path = os.path.normpath(u.path)
    if (u.scheme.lower() != "https" or (u.hostname or "").lower() != "s3.amazonaws.com"
            or not path.startswith("/echo.api/") or u.port not in (None, 443) or not sig):
        return False
    certs = _cert_cache.get(url)
    if not certs:
        with urllib.request.urlopen(url, timeout=5) as r:
            certs = x509.load_pem_x509_certificates(r.read())
        _cert_cache[url] = certs
    leaf, chain = certs[0], certs[1:]
    roots = None
    for bundle in ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt"):
        if os.path.exists(bundle):
            with open(bundle, "rb") as f:
                roots = x509.load_pem_x509_certificates(f.read())
            break
    if roots is None:
        import certifi
        with open(certifi.where(), "rb") as f:
            roots = x509.load_pem_x509_certificates(f.read())
    try:
        verifier = PolicyBuilder().store(Store(roots)).build_server_verifier(DNSName("echo-api.amazon.com"))
        verifier.verify(leaf, chain)
        leaf.public_key().verify(base64.b64decode(sig), body, padding.PKCS1v15(), hashes.SHA256())
    except Exception:
        return False
    return True


# ── Library lookups ───────────────────────────────────────────────────────────

_index = {"at": 0, "by_surah": {}, "artists": [], "queues": {}}
_lock = threading.Lock()


def _norm(s):
    s = (s or "").lower()
    s = re.sub(r"\b(sheikh|shaykh|shaikh|imam|qari|al|el|ash|as|ad|ar|an|at|abu)\b", " ", s)
    s = re.sub(r"[^a-z0-9\u0600-\u06ff ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _surahs_of(t):
    if t.surahs:
        return [int(x) for x in t.surahs.split(",") if x.strip().isdigit()]
    from app.services.quran_service import detect_surahs
    return detect_surahs(t.name)


def _library():
    """Surah -> tracks, reciter list and per-reciter surah order (rebuilt every 10 min)."""
    with _lock:
        if time.time() - _index["at"] < 600 and _index["artists"]:
            return _index
        by_surah, queues = {}, {}
        for t in Track.query.filter_by(media_type="audio").all():
            ss = _surahs_of(t)
            for n in ss:
                by_surah.setdefault(n, []).append((t.id, t.artist or "", len(ss)))
            queues.setdefault(t.artist or "", []).append((ss[0] if ss else 999, t.name.lower(), t.id))
        for a in queues:
            queues[a] = [i for _, _, i in sorted(queues[a])]
        _index.update(at=time.time(), by_surah=by_surah, queues=queues,
                      artists=sorted(a for a in queues if a and a.lower() != "unknown"))
        return _index


def _match_reciter(spoken):
    if not spoken:
        return None
    lib = _library()
    want = _norm(spoken)
    best, score = None, 0.0
    for a in lib["artists"]:
        n = _norm(a)
        s = difflib.SequenceMatcher(None, want, n).ratio()
        wa, wn = set(want.split()), set(n.split())
        if wa and wa <= wn:
            s = max(s, 0.9)
        elif wa & wn:
            s = max(s, 0.55 + 0.35 * len(wa & wn) / len(wa))
        if s > score:
            best, score = a, s
    return best if score >= 0.6 else None


def _surah_number(spoken):
    if not spoken:
        return None
    from app.services.quran_service import detect_surahs
    found = detect_surahs(spoken) or detect_surahs("surah " + spoken)
    if found:
        return found[0]
    m = re.search(r"\d{1,3}", spoken)
    return int(m.group()) if m and 1 <= int(m.group()) <= 114 else None


def _pick(surah, reciter=None):
    """Best track for a surah: the asked reciter first, a whole-surah recording over an
    excerpt, and reciters with complete collections over one-off clips."""
    lib = _library()
    cands = lib["by_surah"].get(surah, [])
    if not cands:
        return None
    def rank(c):
        tid, artist, nsurahs = c
        return (0 if reciter and artist == reciter else 1, 0 if nsurahs == 1 else 1,
                -len(lib["queues"].get(artist, [])), tid)
    if reciter and not any(c[1] == reciter for c in cands):
        return None
    return Track.query.get(sorted(cands, key=rank)[0][0])


def _neighbour(track_id, step):
    t = Track.query.get(track_id)
    if not t:
        return None
    q = _library()["queues"].get(t.artist or "", [])
    if track_id not in q or len(q) < 2:
        return None
    i = q.index(track_id) + step
    return Track.query.get(q[i]) if 0 <= i < len(q) else None


# ── Responses ─────────────────────────────────────────────────────────────────

def _say(text, end=True, directives=None, reprompt=None):
    resp = {"shouldEndSession": end}
    if text:
        resp["outputSpeech"] = {"type": "PlainText", "text": text}
    if reprompt:
        resp["reprompt"] = {"outputSpeech": {"type": "PlainText", "text": reprompt}}
    if directives:
        resp["directives"] = directives
    return jsonify({"version": "1.0", "response": resp})


def _artist(t):
    return "" if (t.artist or "").strip().lower() in ("", "unknown") else t.artist


def _play_directive(t, behavior="REPLACE_ALL", offset=0, previous=None):
    links = media_links(t)
    stream = {"url": links["url"], "token": str(t.id), "offsetInMilliseconds": int(offset)}
    if previous:
        stream["expectedPreviousToken"] = previous
    item = {"stream": stream, "metadata": {"title": t.name, "subtitle": _artist(t) or current_app.config.get("SITE_NAME", "")}}
    if links.get("thumb"):
        item["metadata"]["art"] = {"sources": [{"url": links["thumb"]}]}
    return {"type": "AudioPlayer.Play", "playBehavior": behavior, "audioItem": item}


def _spoken(t):
    """How Alexa should say a track: surah names from the Qur'an data (titles may be Arabic)."""
    from app.services.quran_service import meta as _meta
    names = {s["n"]: s["tr"] for s in _meta()["surahs"]}
    ss = [n for n in _surahs_of(t) if n in names][:3]
    what = " and ".join("Surah " + names[n] for n in ss) if ss else (_clean(t.name) or "this recitation")
    who = _clean(_artist(t))
    return what, who


def _play(t, intro=True):
    what, who = _spoken(t)
    text = (f"Playing {what}" + (f", recited by {who}" if who else "") + ".") if intro else None
    return _say(text, True, [_play_directive(t)])


def _slot(intent, name):
    s = (intent.get("slots") or {}).get(name) or {}
    # prefer the value Alexa resolved to one of our slot values
    for res in (s.get("resolutions") or {}).get("resolutionsPerAuthority", []):
        if res.get("status", {}).get("code") == "ER_SUCCESS_MATCH" and res.get("values"):
            v = res["values"][0]["value"]
            return v.get("name") or s.get("value"), v.get("id")
    return s.get("value"), None


def _current(body):
    ap = (body.get("context") or {}).get("AudioPlayer") or {}
    tok = ap.get("token")
    return (int(tok) if tok and str(tok).isdigit() else None), ap.get("offsetInMilliseconds") or 0


# ── Handler ───────────────────────────────────────────────────────────────────

@alexa_bp.route("/alexa", methods=["POST"])
def alexa():
    skill_id = current_app.config.get("ALEXA_SKILL_ID")
    if not skill_id:
        abort(404)
    raw = request.get_data()
    try:
        body = json.loads(raw)
    except ValueError:
        abort(400)
    app_id = (((body.get("context") or {}).get("System") or {}).get("application") or {}).get("applicationId") \
        or ((body.get("session") or {}).get("application") or {}).get("applicationId")
    if app_id != skill_id:
        abort(403)
    req = body.get("request") or {}
    try:
        ts = datetime.strptime(req.get("timestamp", ""), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        abort(400)
    if abs((datetime.now(timezone.utc) - ts).total_seconds()) > 150:
        abort(400)
    if not _verify_request(raw, request.headers):
        abort(400)

    rtype = req.get("type", "")
    site = current_app.config.get("SITE_NAME", "the Qur'an library")
    cur_id, offset = _current(body)

    if rtype == "LaunchRequest":
        return _say(f"Assalamu alaikum. Which surah would you like? You can say, play Surah Al-Kahf, "
                    f"or play Surah Yasin by a reciter.", False, reprompt="Which surah would you like to hear?")

    if rtype in ("SessionEndedRequest", "AudioPlayer.PlaybackStarted", "AudioPlayer.PlaybackStopped",
                 "AudioPlayer.PlaybackFinished", "System.ExceptionEncountered"):
        return _say(None)

    if rtype == "AudioPlayer.PlaybackFailed":
        current_app.logger.warning("Alexa playback failed: %s", req.get("error"))
        return _say(None)

    if rtype == "AudioPlayer.PlaybackNearlyFinished":
        tok = req.get("token")
        nxt = _neighbour(int(tok), +1) if tok and str(tok).isdigit() else None
        return _say(None, True, [_play_directive(nxt, "ENQUEUE", previous=tok)] if nxt else None)

    if rtype.startswith("PlaybackController."):
        cmd = rtype.split(".", 1)[1]
        if cmd == "PlayCommandIssued" and cur_id and Track.query.get(cur_id):
            return _say(None, True, [_play_directive(Track.query.get(cur_id), offset=offset)])
        if cmd == "PauseCommandIssued":
            return _say(None, True, [{"type": "AudioPlayer.Stop"}])
        if cmd in ("NextCommandIssued", "PreviousCommandIssued") and cur_id:
            t = _neighbour(cur_id, +1 if cmd.startswith("Next") else -1)
            return _say(None, True, [_play_directive(t)] if t else None)
        return _say(None)

    if rtype != "IntentRequest":
        return _say(None)

    intent = req.get("intent") or {}
    name = intent.get("name", "")

    if name in ("PlaySurahIntent", "PlaySurahNumberIntent", "PlayReciterIntent"):
        surah_txt, surah_id = _slot(intent, "surah")
        num_txt, _ = _slot(intent, "number")
        rec_txt, _ = _slot(intent, "reciter")
        surah = int(surah_id) if surah_id and str(surah_id).isdigit() else _surah_number(surah_txt or num_txt)
        reciter = _match_reciter(rec_txt)
        if name == "PlayReciterIntent" and not reciter and rec_txt:
            surah = surah or _surah_number(rec_txt)      # "play yasin" can land here
        if surah:
            t = _pick(surah, reciter)
            if not t and reciter:
                t2 = _pick(surah)
                if t2:
                    return _say(f"I don't have that surah from {_clean(reciter) or 'that reciter'}. "
                                f"Here it is recited by {_spoken(t2)[1] or 'another reciter'}.",
                                True, [_play_directive(t2)])
            if not t:
                return _say("Sorry, I couldn't find that surah in the library yet.")
            return _play(t)
        if reciter:
            q = _library()["queues"].get(reciter) or []
            if q:
                return _play(Track.query.get(q[0]))
        heard = rec_txt or surah_txt or num_txt
        return _say((f"Sorry, I didn't find {heard}. " if heard else "") + "Which surah would you like?", False,
                    reprompt="Say, for example, play Surah Al-Mulk.")

    if name == "WhatsPlayingIntent":
        t = Track.query.get(cur_id) if cur_id else None
        if not t:
            return _say("Nothing is playing right now.")
        what, who = _spoken(t)
        return _say(f"This is {what}" + (f", recited by {who}." if who else "."))

    if name in ("AMAZON.PauseIntent", "AMAZON.StopIntent", "AMAZON.CancelIntent"):
        return _say(None, True, [{"type": "AudioPlayer.Stop"}])

    if name in ("AMAZON.ResumeIntent",):
        t = Track.query.get(cur_id) if cur_id else None
        if not t:
            return _say("There's nothing to resume. Which surah would you like?", False)
        return _say(None, True, [_play_directive(t, offset=offset)])

    if name in ("AMAZON.NextIntent", "AMAZON.PreviousIntent"):
        t = _neighbour(cur_id, +1 if name == "AMAZON.NextIntent" else -1) if cur_id else None
        if not t:
            return _say("There isn't another recitation from this reciter.")
        return _play(t)

    if name == "AMAZON.StartOverIntent":
        t = Track.query.get(cur_id) if cur_id else None
        return _say(None, True, [_play_directive(t)]) if t else _say("Nothing is playing.")

    if name == "AMAZON.HelpIntent":
        return _say(f"You can say, play Surah Al-Kahf, play Surah Yasin by a reciter, or play a reciter's name. "
                    f"While it plays, say pause, resume, next or previous. What would you like?", False,
                    reprompt="Which surah would you like?")

    if name in ("AMAZON.LoopOnIntent", "AMAZON.LoopOffIntent", "AMAZON.ShuffleOnIntent",
                "AMAZON.ShuffleOffIntent", "AMAZON.RepeatIntent"):
        return _say("Sorry, that isn't available yet.")

    return _say("Sorry, I didn't catch that. Which surah would you like?", False)


# ── Interaction model for the Alexa developer console ─────────────────────────

def _clean(v):
    """Alexa slot values: Latin letters, digits, spaces, apostrophes and periods only."""
    v = re.sub(r"[^A-Za-z0-9 '.]+", " ", v or "")
    v = re.sub(r"\s+", " ", v).strip()
    return v if re.search(r"[A-Za-z]", v) else ""


def interaction_model(invocation):
    from app.services.quran_service import meta as _meta
    surahs = []
    for s in _meta()["surahs"]:
        tr = _clean(s["tr"])
        plain = re.sub(r"^(al|an|ar|as|at|ash|ad|az) ", "", tr, flags=re.I)
        syn = {_clean(v) for v in (plain, s["en"], "the " + re.sub(r"^the ", "", s["en"].lower()),
                                   f"surah {s['n']}", f"chapter {s['n']}")}
        uniq, low = [], {tr.lower(), ""}
        for v in sorted(syn):
            if v.lower() not in low:
                low.add(v.lower()); uniq.append(v)
        surahs.append({"id": str(s["n"]), "name": {"value": tr, "synonyms": uniq[:10]}})
    reciters, seen = [], set()
    for a in _library()["artists"]:
        v = _clean(a)[:140]
        if not v or v.lower() in seen:
            continue                       # Arabic-only names can't be spoken to an English skill
        seen.add(v.lower())
        plain = _clean(re.sub(r"\b(Sheikh|Shaykh|Shaikh|Imam|Qari)\b\.?", "", a))
        syn = [plain] if plain and plain.lower() != v.lower() else []
        reciters.append({"name": {"value": v, "synonyms": syn}})
        if len(reciters) >= 1000:
            break
    std = ["AMAZON.CancelIntent", "AMAZON.HelpIntent", "AMAZON.StopIntent", "AMAZON.NavigateHomeIntent",
           "AMAZON.PauseIntent", "AMAZON.ResumeIntent", "AMAZON.NextIntent", "AMAZON.PreviousIntent",
           "AMAZON.StartOverIntent", "AMAZON.FallbackIntent", "AMAZON.LoopOnIntent", "AMAZON.LoopOffIntent",
           "AMAZON.ShuffleOnIntent", "AMAZON.ShuffleOffIntent", "AMAZON.RepeatIntent"]
    return {"interactionModel": {"languageModel": {
        "invocationName": invocation,
        "intents": [{"name": n, "samples": []} for n in std] + [
            {"name": "PlaySurahIntent",
             "slots": [{"name": "surah", "type": "SURAH"}, {"name": "reciter", "type": "RECITER"}],
             "samples": ["play surah {surah}", "play {surah}", "surah {surah}", "put on surah {surah}",
                         "play surah {surah} by {reciter}", "play {surah} by {reciter}",
                         "play surah {surah} recited by {reciter}", "play surah {surah} from {reciter}",
                         "recite surah {surah}", "{surah}"]},
            {"name": "PlaySurahNumberIntent",
             "slots": [{"name": "number", "type": "AMAZON.NUMBER"}, {"name": "reciter", "type": "RECITER"}],
             "samples": ["play surah number {number}", "play chapter {number}",
                         "play surah number {number} by {reciter}", "play chapter {number} by {reciter}"]},
            {"name": "PlayReciterIntent",
             "slots": [{"name": "reciter", "type": "RECITER"}],
             "samples": ["play {reciter}", "play recitations by {reciter}", "play reciter {reciter}",
                         "play sheikh {reciter}", "play shaykh {reciter}", "play the reciter {reciter}"]},
            {"name": "WhatsPlayingIntent",
             "samples": ["what is playing", "what's playing", "who is this", "which surah is this",
                         "who is reciting", "what surah is this"]},
        ],
        "types": [{"name": "SURAH", "values": surahs},
                  {"name": "RECITER", "values": reciters or [{"name": {"value": "Mishary Alafasy"}}]}],
    }}}
