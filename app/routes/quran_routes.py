"""Mushaf page and read-along data for recordings."""
import json
import os
from functools import lru_cache

from flask import Blueprint, render_template, jsonify, request, current_app
from flask_login import current_user
from sqlalchemy import or_

from app.extensions import db
from app.models import Track
from app.services.quran_service import detect_surahs
from app.routes.admin_routes import admin_required

quran_bp = Blueprint("quran", __name__)


@quran_bp.route("/mushaf")
def mushaf_page():
    """On-screen mushaf (SPA partial; full loads go through the app shell)."""
    return render_template("mushaf_partial.html",
                           page=request.args.get("page", 1, type=int),
                           surah=request.args.get("surah", type=int))


def _json(raw):
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def _track_surahs(track):
    """Saved surahs for a track, detecting (and saving) them on first use."""
    if track.surahs is None:
        found = detect_surahs(track.name) if track.media_type != "video" else []
        track.surahs = ",".join(str(n) for n in found)
        db.session.commit()
    return [int(x) for x in track.surahs.split(",") if x.strip().isdigit()]


@quran_bp.route("/api/quran/track/<int:track_id>")
def track_reading(track_id):
    """Which surah(s) a recording contains and any known ayah timings."""
    track = Track.query.get_or_404(track_id)
    try:
        timings = json.loads(track.ayah_timings) if track.ayah_timings else []
    except ValueError:
        timings = []
    return jsonify({
        "id": track.id, "name": track.name, "artist": track.artist,
        "surahs": _track_surahs(track),
        "timings": timings,                       # [[surah, ayah, seconds], ...]
        "source": track.timings_source,           # "auto" = synced by the aligner
        "words": _json(track.word_timings),       # {"s:a": [seconds per word]} or None
        "can_edit": bool(getattr(current_user, "is_admin", False)),
    })


@quran_bp.route("/api/admin/track/<int:track_id>/surahs", methods=["POST"])
@admin_required
def set_track_surahs(track_id):
    track = Track.query.get_or_404(track_id)
    raw = (request.get_json(force=True) or {}).get("surahs", "")
    nums = [int(x) for x in str(raw).replace(" ", ",").split(",") if x.strip().isdigit() and 1 <= int(x) <= 114]
    track.surahs = ",".join(map(str, nums))
    track.ayah_timings = None          # old timings belong to the old surah list
    track.word_timings = None
    track.timings_source = None        # let the aligner redo it
    db.session.commit()
    return jsonify({"ok": True, "surahs": nums})


@quran_bp.route("/api/admin/track/<int:track_id>/anchor", methods=["POST", "DELETE"])
@admin_required
def track_anchor(track_id):
    """Admin taps an ayah while it is being recited -> saves an exact sync point
    for everyone. DELETE clears all sync points for the track."""
    track = Track.query.get_or_404(track_id)
    if request.method == "DELETE":
        track.ayah_timings = None
        track.word_timings = None
        track.timings_source = None    # queue it for the automatic aligner again
        db.session.commit()
        return jsonify({"ok": True, "timings": []})
    d = request.get_json(force=True) or {}
    try:
        s, a, t = int(d["surah"]), int(d["ayah"]), round(float(d["t"]), 2)
    except (KeyError, TypeError, ValueError):
        return jsonify({"error": "surah, ayah and t required"}), 400
    timings = json.loads(track.ayah_timings) if track.ayah_timings else []
    words = _json(track.word_timings)
    if not isinstance(words, list) or len(words) != len(timings):
        words = [None] * len(timings)
    pairs = list(zip(timings, words))
    # replace a nearby point for the same ayah (an ayah can be recited more than
    # once in a recording, so only within 30 seconds) or any point at this moment
    pairs = [(x, w) for x, w in pairs
             if not (x[0] == s and x[1] == a and abs(x[2] - t) < 30) and abs(x[2] - t) > 0.5]
    pairs.append(([s, a, t], None))
    pairs.sort(key=lambda p: p[0][2])
    track.ayah_timings = json.dumps([p[0] for p in pairs])
    track.word_timings = json.dumps([p[1] for p in pairs]) if any(p[1] for p in pairs) else None
    if track.timings_source != "auto":      # a correction keeps an automatic sync automatic
        track.timings_source = "admin"
    db.session.commit()
    return jsonify({"ok": True, "timings": timings})


# ── Ayah sync status (Admin Panel > Ayah sync) ──────────────────────
FULL_SYNC = 0.9     # an auto-synced track counts as "fully synced" from this share of its ayat


@lru_cache(maxsize=1)
def _ayah_counts():
    from app.services.quran_service import META_PATH
    with open(META_PATH, encoding="utf-8") as f:
        return {s["n"]: s["v"] for s in json.load(f)["surahs"]}


def _sync_class(t):
    """full / partial / manual / failed / waiting, with synced and expected ayah counts."""
    src = t.timings_source
    synced = len(_json(t.ayah_timings) or [])
    nums = [int(x) for x in (t.surahs or "").split(",") if x.strip().isdigit()]
    expected = sum(_ayah_counts().get(n, 0) for n in nums)
    if src == "admin":
        cls = "manual"
    elif src == "auto":
        cls = "full" if expected and synced >= FULL_SYNC * expected else "partial"
    elif src == "auto-failed":
        cls = "failed"
    else:
        cls = "waiting"
    return cls, synced, expected


def _aligner_status():
    import time
    path = os.path.join(os.getenv("DATA_PATH") or os.path.join(os.path.dirname(current_app.root_path), "data"),
                        "aligner_status.json")
    try:
        with open(path, encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        return {"state": "not running", "note": "No status from the sync worker yet."}
    age = time.time() - st.get("updated", 0)
    st["age"] = round(age)
    # the worker updates at least every track (idle: every 2 min, paused: every 10 min)
    limit = 900 if st.get("state") == "paused" else 600
    if st.get("state") == "working" and st.get("current"):
        limit = max(limit, 3 * 3600)          # a very long recording can take a while
    if age > limit:
        st["state"] = "not running"
        st["note"] = "No update from the sync worker for a while - check: docker logs quran-aligner"
    return st


def _audio_tracks():
    return Track.query.filter(or_(Track.media_type.is_(None), Track.media_type != "video"))


@quran_bp.route("/api/admin/align-status")
@admin_required
def align_status():
    """Counts per sync class, plus what the worker is doing and an estimate of time left."""
    counts = {"full": 0, "partial": 0, "manual": 0, "failed": 0, "waiting": 0}
    for t in _audio_tracks().with_entities(Track.timings_source, Track.ayah_timings, Track.surahs):
        counts[_sync_class(t)[0]] += 1
    total = sum(counts.values())
    worker = _aligner_status()
    avg = (worker.get("secs", 0) / worker["done"]) if worker.get("done") else None
    eta = round(counts["waiting"] * avg) if avg and counts["waiting"] else None
    return jsonify({"counts": counts, "total": total,
                    "processed": total - counts["waiting"],
                    "avg_secs": round(avg, 1) if avg else None, "eta_secs": eta,
                    "worker": worker})


@quran_bp.route("/api/admin/align-tracks")
@admin_required
def align_tracks():
    """Tracks with their sync class; ?status=full|partial|manual|failed|waiting&q=text"""
    want, q = request.args.get("status", ""), (request.args.get("q") or "").strip().lower()
    out = []
    for t in _audio_tracks().order_by(Track.artist, Track.name):
        if q and q not in (t.name or "").lower() and q not in (t.artist or "").lower():
            continue
        cls, synced, expected = _sync_class(t)
        if want and cls != want:
            continue
        tm = _json(t.ayah_timings) or []
        checked = [x for x in tm if len(x) > 3]
        out.append({"id": t.id, "name": t.name, "artist": t.artist, "status": cls,
                    "synced": synced, "expected": expected, "surahs": t.surahs or "",
                    "confirmed": round(sum(1 for x in checked if x[3]) / len(checked), 2) if checked else None})
    return jsonify({"tracks": out[:500], "total": len(out)})


@quran_bp.route("/api/admin/align-retry", methods=["POST"])
@admin_required
def align_retry():
    """Put tracks back in the worker's queue. {"ids": [...]} or {"status": "failed"|"partial"}.
    Never touches timings an admin set by tapping."""
    data = request.get_json(silent=True) or {}
    tracks = _audio_tracks().filter(or_(Track.timings_source.is_(None),
                                        Track.timings_source.in_(("auto", "auto-failed"))))
    if data.get("ids"):
        tracks = tracks.filter(Track.id.in_([int(i) for i in data["ids"]]))
    elif data.get("status") in ("failed", "partial"):
        tracks = [t for t in tracks if _sync_class(t)[0] == data["status"]]
    else:
        return jsonify({"error": "Nothing selected"}), 400
    n = 0
    for t in tracks:
        if t.timings_source:
            t.timings_source = t.ayah_timings = t.word_timings = None
            n += 1
    db.session.commit()
    return jsonify({"queued": n})
