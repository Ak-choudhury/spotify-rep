from functools import wraps
from flask import Blueprint, render_template, request, jsonify
from flask_login import login_required, current_user
from app.extensions import db
from app.models import Track

admin_bp = Blueprint("admin", __name__)


def admin_required(f):
    @wraps(f)
    @login_required
    def decorated(*args, **kwargs):
        if not getattr(current_user, 'is_admin', False):
            return jsonify({"error": "Admin only"}), 403
        return f(*args, **kwargs)
    return decorated


# ── Admin page ─────────────────────────────────────────────────────
@admin_bp.route("/admin")
@login_required
def admin_page():
    if not getattr(current_user, 'is_admin', False):
        return "Forbidden", 403
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return render_template("admin_partial.html")
    return render_template("base.html")


# ── All tracks (for admin table); optional ?artist= filter ────────
@admin_bp.route("/api/admin/tracks")
@admin_required
def admin_tracks():
    artist_filter = request.args.get("artist", "").strip()
    q = Track.query
    if artist_filter:
        q = q.filter(Track.artist == artist_filter)
    tracks = q.order_by(Track.artist.asc(), Track.name.asc()).all()
    return jsonify([
        {
            "id":       t.id,
            "name":     t.name,
            "artist":   t.artist or "",
            "thumbUrl": url_for("stream.thumbnail", track_id=t.id),
        }
        for t in tracks
    ])


# ── Update single track artist ────────────────────────────────────
@admin_bp.route("/api/admin/track/<int:track_id>/artist", methods=["POST"])
@admin_required
def update_track_artist(track_id):
    t = Track.query.get_or_404(track_id)
    data   = request.get_json(force=True) or {}
    artist = (data.get("artist") or "").strip()
    t.artist = artist
    db.session.commit()
    return jsonify({"ok": True, "id": t.id, "artist": t.artist})


# ── Update single track name ──────────────────────────────────────
@admin_bp.route("/api/admin/track/<int:track_id>/name", methods=["POST"])
@admin_required
def update_track_name(track_id):
    t = Track.query.get_or_404(track_id)
    data = request.get_json(force=True) or {}
    name = (data.get("name") or "").strip()
    if name:
        t.name = name
        db.session.commit()
    return jsonify({"ok": True, "id": t.id, "name": t.name})


# ── Bulk rename: old artist → new artist across all tracks ────────
@admin_bp.route("/api/admin/bulk-rename", methods=["POST"])
@admin_required
def bulk_rename():
    data     = request.get_json(force=True) or {}
    old_name = (data.get("old_artist") or "").strip()
    new_name = (data.get("new_artist") or "").strip()
    if not old_name or not new_name:
        return jsonify({"error": "Both old and new artist required"}), 400
    updated = (
        Track.query
        .filter(Track.artist == old_name)
        .update({"artist": new_name})
    )
    db.session.commit()
    return jsonify({"ok": True, "updated": updated})


# ── List distinct artists (for bulk rename source list) ───────────
@admin_bp.route("/api/admin/artists")
@admin_required
def admin_artists():
    from sqlalchemy import func
    rows = (
        db.session.query(Track.artist, func.count(Track.id).label("cnt"))
        .filter(Track.artist.isnot(None), Track.artist != "")
        .group_by(Track.artist)
        .order_by(Track.artist.asc())
        .all()
    )
    return jsonify([{"artist": a, "count": c} for a, c in rows])
