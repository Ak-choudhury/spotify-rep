import os
import json
import re
from functools import wraps

from flask import Blueprint, render_template, request, jsonify, url_for, current_app
from flask_login import login_required, current_user
from werkzeug.utils import secure_filename

from app.extensions import db
from app.models import Track
from app.models.artist_order import ArtistOrder
from app.models.site_setting import SiteSetting

admin_bp = Blueprint("admin", __name__)

ALLOWED_IMG = {"jpg", "jpeg", "png", "gif", "webp"}


def _safe_artist_filename(artist: str) -> str:
    """Turn an artist name into a safe filename stem."""
    return "_artist_" + re.sub(r"[^a-zA-Z0-9_-]", "_", artist)[:60]


def admin_required(f):
    @wraps(f)
    @login_required
    def decorated(*args, **kwargs):
        if not getattr(current_user, "is_admin", False):
            return jsonify({"error": "Admin only"}), 403
        return f(*args, **kwargs)
    return decorated


# ── Admin page ─────────────────────────────────────────────────────
@admin_bp.route("/admin/tiktok-sample.mp4")
@admin_required
def tiktok_sample():
    """The sample made by tools/tiktok_sample.sh, to watch on a phone."""
    from flask import send_file, abort
    p = os.path.join(current_app.config.get("DATA_PATH") or os.environ.get("DATA_PATH", "data"), "tiktok", "sample.mp4")
    if not os.path.exists(p):
        abort(404)
    return send_file(p, mimetype="video/mp4", conditional=True, max_age=0)


@admin_bp.route("/admin")
@login_required
def admin_page():
    if not getattr(current_user, "is_admin", False):
        return "Forbidden", 403
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return render_template("admin_partial.html")
    return render_template("base.html")


# ── Public: site settings (read-only for all logged-in users) ─────
@admin_bp.route("/api/site-settings")
def site_settings_public():
    rows = SiteSetting.query.all()
    return jsonify({r.key: r.value for r in rows})


# ── Admin: save site settings ─────────────────────────────────────
@admin_bp.route("/api/admin/site-settings", methods=["POST"])
@admin_required
def save_site_settings():
    data = request.get_json(force=True) or {}
    allowed = {"artist_circle_size", "artist_label_position", "home_layout"}
    for k, v in data.items():
        if k in allowed:
            SiteSetting.set(k, str(v))
    return jsonify({"ok": True})


# ── All tracks; optional ?artist= filter ──────────────────────────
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
    t      = Track.query.get_or_404(track_id)
    data   = request.get_json(force=True) or {}
    t.artist = (data.get("artist") or "").strip()
    db.session.commit()
    return jsonify({"ok": True, "id": t.id, "artist": t.artist})


# ── Update single track name ──────────────────────────────────────
@admin_bp.route("/api/admin/track/<int:track_id>/name", methods=["POST"])
@admin_required
def update_track_name(track_id):
    t    = Track.query.get_or_404(track_id)
    data = request.get_json(force=True) or {}
    name = (data.get("name") or "").strip()
    if name:
        t.name = name
        db.session.commit()
    return jsonify({"ok": True, "id": t.id, "name": t.name})


# ── Bulk rename artist ────────────────────────────────────────────
@admin_bp.route("/api/admin/bulk-rename", methods=["POST"])
@admin_required
def bulk_rename():
    data     = request.get_json(force=True) or {}
    old_name = (data.get("old_artist") or "").strip()
    new_name = (data.get("new_artist") or "").strip()
    if not old_name or not new_name:
        return jsonify({"error": "Both old and new artist required"}), 400
    updated = Track.query.filter(Track.artist == old_name).update({"artist": new_name})
    # Transfer artist_order row if present
    old_row = ArtistOrder.query.filter_by(artist=old_name).first()
    new_row = ArtistOrder.query.filter_by(artist=new_name).first()
    if old_row:
        if new_row:
            new_row.position   = min(new_row.position, old_row.position)
            new_row.image_path = new_row.image_path or old_row.image_path
            db.session.delete(old_row)
        else:
            old_row.artist = new_name
    db.session.commit()
    return jsonify({"ok": True, "updated": updated})


# ── Distinct artists ──────────────────────────────────────────────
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


# ── Upload artist image ───────────────────────────────────────────
@admin_bp.route("/api/admin/artist-image", methods=["POST"])
@admin_required
def upload_artist_image():
    artist = (request.form.get("artist") or "").strip()
    if not artist:
        return jsonify({"error": "artist required"}), 400
    if "image" not in request.files:
        return jsonify({"error": "No file uploaded"}), 400
    f = request.files["image"]
    ext = (f.filename.rsplit(".", 1)[-1] if "." in f.filename else "").lower()
    if ext not in ALLOWED_IMG:
        return jsonify({"error": "Invalid file type"}), 400

    thumb_dir = current_app.config.get("thumbnail_path",
                    os.path.join(os.path.dirname(current_app.root_path), "thumbnails"))
    os.makedirs(thumb_dir, exist_ok=True)
    filename = _safe_artist_filename(artist) + "." + ext
    filepath = os.path.join(thumb_dir, filename)
    f.save(filepath)

    # Store relative web path in DB
    web_path = "/artist-image/" + filename
    row = ArtistOrder.query.filter_by(artist=artist).first()
    if row:
        row.image_path = web_path
    else:
        db.session.add(ArtistOrder(artist=artist, position=9999, image_path=web_path))
    db.session.commit()
    return jsonify({"ok": True, "url": web_path})


# ── Delete artist image ───────────────────────────────────────────
@admin_bp.route("/api/admin/artist-image", methods=["DELETE"])
@admin_required
def delete_artist_image():
    data   = request.get_json(force=True) or {}
    artist = (data.get("artist") or "").strip()
    row    = ArtistOrder.query.filter_by(artist=artist).first()
    if row and row.image_path:
        thumb_dir = current_app.config.get("thumbnail_path",
                        os.path.join(os.path.dirname(current_app.root_path), "thumbnails"))
        filepath  = os.path.join(thumb_dir, os.path.basename(row.image_path))
        if os.path.exists(filepath):
            os.remove(filepath)
        row.image_path = None
        db.session.commit()
    return jsonify({"ok": True})


@admin_bp.route("/admin/alexa-model.json")
@login_required
@admin_required
def alexa_model():
    """Interaction model to paste into the Alexa developer console (docs/ALEXA.md)."""
    from flask import current_app, Response
    import json as _json
    from app.routes.alexa_routes import interaction_model
    body = _json.dumps(interaction_model(current_app.config["ALEXA_INVOCATION"]), ensure_ascii=False, indent=2)
    return Response(body, mimetype="application/json",
                    headers={"Content-Disposition": "attachment; filename=alexa-interaction-model.json"})
