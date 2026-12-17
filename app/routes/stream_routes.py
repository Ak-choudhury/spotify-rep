import os
from flask import Blueprint, send_file, current_app

from flask_login import login_required
from app.models import Track

stream_bp = Blueprint("stream", __name__)


@stream_bp.route("/stream/<int:track_id>")
@login_required
def stream(track_id: int):
    """
    Streams an MP3 file directly from disk.
    """

    track = Track.query.get(track_id)

    if not track:
        return "Not found", 404

    if not os.path.exists(track.file_path):
        return "File missing", 404

    return send_file(track.file_path, mimetype="audio/mpeg")


@stream_bp.route("/thumbnail/<int:track_id>")
@login_required
def thumbnail(track_id: int):
    """
    Serves extracted album art if it exists.
    """

    track = Track.query.get(track_id)

    if (
        track
        and track.thumbnail_path
        and os.path.exists(track.thumbnail_path)
    ):
        # Short browser cache: hundreds of cards request these; ETag keeps edits visible.
        return send_file(track.thumbnail_path, mimetype="image/jpeg", max_age=3600)

    # No art (or the file was deleted): send the placeholder instead of a 404
    return send_file(
        os.path.join(current_app.root_path, "static", "img", "placeholder.png"),
        mimetype="image/png", max_age=3600
    )


@stream_bp.route("/artist-image/<path:filename>")
@login_required
def artist_image(filename):
    """Serves a custom artist portrait stored in the thumbnails directory."""
    import re
    # Sanitise: only allow safe filenames that start with _artist_
    if not re.match(r'^_artist_[A-Za-z0-9_\-]+\.(jpg|jpeg|png|gif|webp)$', filename):
        return "", 404
    thumb_dir = current_app.config.get(
        "thumbnail_path",
        os.path.join(os.path.dirname(current_app.root_path), "thumbnails")
    )
    filepath = os.path.join(thumb_dir, filename)
    if not os.path.exists(filepath):
        return "", 404
    ext = filename.rsplit(".", 1)[-1].lower()
    mime = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
            "gif": "image/gif", "webp": "image/webp"}.get(ext, "image/jpeg")
    return send_file(filepath, mimetype=mime)
