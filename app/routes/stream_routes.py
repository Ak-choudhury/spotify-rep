import mimetypes
import os
from flask import Blueprint, send_file, current_app, session, jsonify, request, url_for, abort
from itsdangerous import URLSafeTimedSerializer, BadSignature

from flask_login import login_required, current_user
from app.models import Track

stream_bp = Blueprint("stream", __name__)


def guest_can_play(track_id: int) -> bool:
    """Visitors without an account may listen to ONE recitation (audio or video).
    The first one they start is remembered in their signed session cookie."""
    if current_user.is_authenticated:
        return True
    allowed = session.get("guest_track")
    if allowed is None:
        session["guest_track"] = track_id
        session.permanent = False
        return True
    return allowed == track_id


# ── Signed media links ────────────────────────────────────────
# A Chromecast, Google Home, smart TV or Alexa fetches the audio itself, without the
# listener's login cookie, so it gets a link signed for that one track (valid 12 hours).
MEDIA_TOKEN_AGE = 12 * 3600


def _signer():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="media-link")


def media_token(track_id: int) -> str:
    return _signer().dumps(int(track_id))


def media_token_ok(track_id: int, token) -> bool:
    if not token:
        return False
    try:
        return int(_signer().loads(token, max_age=MEDIA_TOKEN_AGE)) == int(track_id)
    except (BadSignature, ValueError, TypeError):
        return False


def may_play(track_id: int) -> bool:
    return media_token_ok(track_id, request.args.get("k")) or guest_can_play(track_id)


def media_links(track, absolute=True):
    """Signed stream + artwork links for a track, for casting and voice assistants."""
    k = media_token(track.id)
    video = track.media_type == "video"
    stream = url_for("video.stream_video" if video else "stream.stream", track_id=track.id, k=k, _external=absolute)
    thumb = url_for("video.video_thumbnail" if video else "stream.thumbnail", track_id=track.id, _external=absolute)
    base = current_app.config.get("SITE_URL", "").rstrip("/")
    if absolute and base.startswith("https://"):
        # behind the proxy Flask may see http://; devices need the public https address
        from urllib.parse import urlsplit
        stream = base + urlsplit(stream)._replace(scheme="", netloc="").geturl()
        thumb = base + urlsplit(thumb)._replace(scheme="", netloc="").geturl()
    mime = mimetypes.guess_type(track.file_path)[0] or ("video/mp4" if video else "audio/mpeg")
    if mime == "audio/x-wav":
        mime = "audio/wav"
    return {"url": stream, "thumb": thumb if (track.thumbnail_path or not video) else None,
            "type": mime, "video": video}


def guest_limit_response():
    return jsonify({"error": "guest_limit",
                    "message": "Create a free account to keep listening"}), 401


@stream_bp.route("/stream/<int:track_id>")
def stream(track_id: int):
    """
    Streams an MP3 file directly from disk.
    """
    if not may_play(track_id):
        return guest_limit_response()

    track = Track.query.get(track_id)

    if not track:
        return "Not found", 404

    if not os.path.exists(track.file_path):
        return "File missing", 404

    mime = mimetypes.guess_type(track.file_path)[0] or "audio/mpeg"
    return send_file(track.file_path, mimetype=mime, conditional=True)


@stream_bp.route("/api/cast/<int:track_id>")
def cast_info(track_id: int):
    """What a TV / speaker needs to play this track: a signed link, type, artwork, titles."""
    if not guest_can_play(track_id):
        return guest_limit_response()
    track = Track.query.get_or_404(track_id)
    artist = "" if (track.artist or "").strip().lower() in ("", "unknown") else track.artist
    return jsonify({**media_links(track), "id": track.id, "title": track.name, "artist": artist,
                    "site": current_app.config.get("SITE_NAME", "")})


@stream_bp.route("/thumbnail/<int:track_id>")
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
