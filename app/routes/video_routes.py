import os
from flask import Blueprint, send_file, abort, jsonify, request, render_template, redirect, url_for
from flask_login import login_required, current_user
from app.extensions import db
from app.models import Track
from app.models.video_playlist import VideoPlaylist, VideoPlaylistTrack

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
def stream_video(track_id: int):
    from app.routes.stream_routes import guest_can_play, guest_limit_response
    if not guest_can_play(track_id):
        return guest_limit_response()
    track = Track.query.get_or_404(track_id)
    if track.media_type != 'video':
        abort(400)
    if not os.path.exists(track.file_path):
        abort(404)
    ext  = os.path.splitext(track.file_path)[1].lower()
    mime = MIME_MAP.get(ext, 'video/mp4')
    return send_file(track.file_path, mimetype=mime, conditional=True)


@video_bp.route("/stream/video/thumbnail/<int:track_id>")
def video_thumbnail(track_id: int):
    track = Track.query.get_or_404(track_id)
    if track.thumbnail_path and os.path.exists(track.thumbnail_path):
        return send_file(track.thumbnail_path, mimetype='image/jpeg')
    abort(404)


@video_bp.route("/video/")
def video_library():
    """Video tab (switchTab('video') loads this as an SPA partial).
    This route was missing, so the Video tab showed "Not Found"."""
    videos = Track.query.filter_by(media_type='video').order_by(Track.name).all()
    video_playlists = VideoPlaylist.query.filter_by(
        user_id=current_user.id
    ).order_by(VideoPlaylist.created.desc()).all() if current_user.is_authenticated else []
    return render_template(
        "video_library_partial.html",
        videos=videos,
        video_playlists=video_playlists
    )


@video_bp.route("/library/videos/json")
@login_required
def library_videos_json():
    tracks = Track.query.filter_by(media_type='video').order_by(Track.name).all()
    return jsonify([
        {
            "id":     t.id,
            "name":   t.name,
            "artist": t.artist,
            "file":   f"/stream/video/{t.id}",
            "thumb":  f"/stream/video/thumbnail/{t.id}" if t.thumbnail_path else None,
        }
        for t in tracks
    ])


@video_bp.route("/library/tracks/json")
@login_required
def library_tracks_json():
    tracks = Track.query.filter_by(media_type='audio').order_by(Track.name).all()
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


# ══ VIDEO PLAYLISTS ══════════════════════════════════════════

@video_bp.route("/video/playlist/create", methods=["POST"])
@login_required
def video_playlist_create():
    name = request.form.get("name", "").strip()
    if not name:
        return "Invalid name", 400
    pl = VideoPlaylist(name=name, user_id=current_user.id)
    db.session.add(pl)
    db.session.commit()
    return redirect(url_for("library.index"))


@video_bp.route("/video/playlist/<int:playlist_id>")
@login_required
def video_playlist_view(playlist_id: int):
    playlist = VideoPlaylist.query.filter_by(
        id=playlist_id, user_id=current_user.id
    ).first_or_404()
    tracks = (
        db.session.query(Track)
        .join(VideoPlaylistTrack, VideoPlaylistTrack.track_id == Track.id)
        .filter(VideoPlaylistTrack.playlist_id == playlist_id)
        .all()
    )
    all_playlists = VideoPlaylist.query.filter_by(
        user_id=current_user.id
    ).order_by(VideoPlaylist.created.desc()).all()
    return render_template(
        "video_playlist_partial.html",
        playlist=playlist,
        tracks=tracks,
        video_playlists=all_playlists
    )


@video_bp.route("/video/playlist/<int:playlist_id>/add_bulk", methods=["POST"])
@login_required
def video_playlist_add_bulk(playlist_id: int):
    playlist = VideoPlaylist.query.filter_by(
        id=playlist_id, user_id=current_user.id
    ).first()
    if not playlist:
        return jsonify({"error": "Forbidden"}), 403
    data      = request.get_json(force=True)
    track_ids = data.get("track_ids", [])
    added     = []
    for track_id in track_ids:
        track = Track.query.get(track_id)
        if not track or track.media_type != 'video':
            continue
        if not VideoPlaylistTrack.query.filter_by(
            playlist_id=playlist_id, track_id=track_id
        ).first():
            db.session.add(VideoPlaylistTrack(playlist_id=playlist_id, track_id=track_id))
            added.append({
                "id":     track.id,
                "name":   track.name,
                "artist": track.artist,
                "file":   f"/stream/video/{track.id}",
                "thumb":  f"/stream/video/thumbnail/{track.id}" if track.thumbnail_path else None,
            })
    db.session.commit()
    return jsonify({"added": added})


@video_bp.route("/video/playlist/<int:playlist_id>/remove/<int:track_id>", methods=["GET", "POST"])
@login_required
def video_playlist_remove(playlist_id: int, track_id: int):
    playlist = VideoPlaylist.query.filter_by(
        id=playlist_id, user_id=current_user.id
    ).first()
    if not playlist:
        return jsonify({"error": "Forbidden"}), 403
    row = VideoPlaylistTrack.query.filter_by(
        playlist_id=playlist_id, track_id=track_id
    ).first()
    if row:
        db.session.delete(row)
        db.session.commit()
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"ok": True})
    return redirect(url_for("library.index"))


@video_bp.route("/video/playlist/<int:playlist_id>/delete", methods=["GET", "POST"])
@login_required
def video_playlist_delete(playlist_id: int):
    playlist = VideoPlaylist.query.filter_by(
        id=playlist_id, user_id=current_user.id
    ).first_or_404()
    VideoPlaylistTrack.query.filter_by(playlist_id=playlist_id).delete()
    db.session.delete(playlist)
    db.session.commit()
    return redirect(url_for("library.index"))


@video_bp.route("/video/playlists/json")
@login_required
def video_playlists_json():
    playlists = VideoPlaylist.query.filter_by(
        user_id=current_user.id
    ).order_by(VideoPlaylist.created.desc()).all()
    return jsonify([{"id": p.id, "name": p.name} for p in playlists])
