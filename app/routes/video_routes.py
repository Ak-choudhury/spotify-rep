import os
from flask import Blueprint, send_file, abort, jsonify, request
from flask_login import login_required
from app.models import Track

video_bp = Blueprint("video", __name__)

MIME_MAP = {
    '.mp4':  'video/mp4',
    '.mov':  'video/quicktime',
    '.mkv':  'video/x-matroska',
    '.webm': 'video/webm',
    '.avi':  'video/x-msvideo',
    '.m4v':  'video/mp4',
}


@video_bp.route("/stream/video/<int:track_id>")
@login_required
def stream_video(track_id: int):
    """Stream a video file."""
    track = Track.query.get_or_404(track_id)
    if track.media_type != 'video':
        abort(400)
    if not os.path.exists(track.file_path):
        abort(404)
    ext  = os.path.splitext(track.file_path)[1].lower()
    mime = MIME_MAP.get(ext, 'video/mp4')
    return send_file(track.file_path, mimetype=mime, conditional=True)


@video_bp.route("/library/videos/json")
@login_required
def library_videos_json():
    """Return all video tracks as JSON for the frontend."""
    tracks = Track.query.filter_by(media_type='video').order_by(Track.name).all()
    return jsonify([
        {
            "id":     t.id,
            "name":   t.name,
            "artist": t.artist,
            "file":   f"/stream/video/{t.id}",
            "thumb":  None,
        }
        for t in tracks
    ])


@video_bp.route("/library/tracks/json")
@login_required
def library_tracks_json():
    """Return all audio tracks as JSON (used by bulk-add modal)."""
    tracks = Track.query.filter_by(media_type='audio').order_by(Track.name).all()
    from flask import url_for
    return jsonify([
        {
            "id":     t.id,
            "name":   t.name,
            "artist": t.artist,
            "thumb":  url_for("stream.thumbnail", track_id=t.id),
            "file":   url_for("stream.stream",    track_id=t.id),
        }
        for t in tracks
    ])
