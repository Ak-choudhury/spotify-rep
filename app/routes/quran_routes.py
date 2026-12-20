"""Mushaf page and read-along data for recordings."""
import json

from flask import Blueprint, render_template, jsonify, request
from flask_login import current_user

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


@quran_bp.route("/api/admin/align-status")
@admin_required
def align_status():
    """Progress of the automatic aligner (aligner/align.py)."""
    from sqlalchemy import func
    rows = dict(db.session.query(Track.timings_source, func.count(Track.id))
                .filter(Track.media_type != "video").group_by(Track.timings_source).all())
    return jsonify({
        "auto": rows.get("auto", 0), "admin": rows.get("admin", 0),
        "failed": rows.get("auto-failed", 0), "waiting": rows.get(None, 0),
        "total": sum(rows.values()),
    })
