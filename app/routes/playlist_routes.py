import secrets
from flask import Blueprint, render_template, request, redirect, url_for, jsonify
from flask_login import login_required, current_user
from app.extensions import db
from app.models import Playlist, Track, PlaylistTrack
from app.services.playlist_service import PlaylistService

playlist_bp = Blueprint("playlist", __name__)


# ──────────────────────────────────────────────────────────────
# CREATE
# ──────────────────────────────────────────────────────────────
@playlist_bp.route("/playlist/create", methods=["POST"])
@login_required
def playlist_create():
    name = request.form["name"].strip()
    if not name:
        return "Invalid name", 400
    playlist = Playlist(name=name, user_id=current_user.id)
    db.session.add(playlist)
    db.session.commit()
    return redirect(url_for("library.index"))


# ──────────────────────────────────────────────────────────────
# VIEW
# ──────────────────────────────────────────────────────────────
@playlist_bp.route("/playlist/<int:playlist_id>")
@login_required
def playlist_view(playlist_id: int):
    playlist = Playlist.query.filter_by(
        id=playlist_id,
        user_id=current_user.id
    ).first_or_404()

    tracks = (
        db.session.query(Track)
        .join(PlaylistTrack, PlaylistTrack.track_id == Track.id)
        .filter(PlaylistTrack.playlist_id == playlist_id)
        .all()
    )

    playlists = (
        Playlist.query
        .filter_by(user_id=current_user.id)
        .order_by(Playlist.created.desc())
        .all()
    )
    PlaylistService.attach_playlist_thumbnails(playlists)

    return render_template(
        "playlist_partial.html",
        playlist=playlist,
        tracks=tracks,
        playlists=playlists
    )


# ──────────────────────────────────────────────────────────────
# ADD SINGLE TRACK (kept for backwards compat)
# ──────────────────────────────────────────────────────────────
@playlist_bp.route("/playlist/<int:playlist_id>/add/<int:track_id>")
@login_required
def playlist_add(playlist_id: int, track_id: int):
    playlist = Playlist.query.filter_by(
        id=playlist_id, user_id=current_user.id
    ).first()
    if not playlist:
        return "Forbidden", 403
    if not PlaylistTrack.query.filter_by(
        playlist_id=playlist_id, track_id=track_id
    ).first():
        db.session.add(PlaylistTrack(playlist_id=playlist_id, track_id=track_id))
        db.session.commit()
    return redirect(url_for("library.index"))


# ──────────────────────────────────────────────────────────────
# BULK ADD TRACKS (JSON, no page reload)
# ──────────────────────────────────────────────────────────────
@playlist_bp.route("/playlist/<int:playlist_id>/add_bulk", methods=["POST"])
@login_required
def playlist_add_bulk(playlist_id: int):
    playlist = Playlist.query.filter_by(
        id=playlist_id, user_id=current_user.id
    ).first()
    if not playlist:
        return jsonify({"error": "Forbidden"}), 403

    data = request.get_json(force=True)
    track_ids = data.get("track_ids", [])

    added = []
    for track_id in track_ids:
        track = Track.query.get(track_id)
        if not track:
            continue
        if not PlaylistTrack.query.filter_by(
            playlist_id=playlist_id, track_id=track_id
        ).first():
            db.session.add(PlaylistTrack(playlist_id=playlist_id, track_id=track_id))
            added.append({
                "id":     track.id,
                "name":   track.name,
                "artist": track.artist,
                "file":   url_for("stream.stream",     track_id=track.id),
                "thumb":  url_for("stream.thumbnail",  track_id=track.id),
            })

    db.session.commit()
    return jsonify({"added": added})


# ──────────────────────────────────────────────────────────────
# REMOVE TRACK (supports AJAX + regular redirect)
# ──────────────────────────────────────────────────────────────
@playlist_bp.route("/playlist/<int:playlist_id>/remove/<int:track_id>", methods=["GET", "POST"])
@login_required
def playlist_remove(playlist_id: int, track_id: int):
    # Verify ownership
    playlist = Playlist.query.filter_by(
        id=playlist_id, user_id=current_user.id
    ).first()
    if not playlist:
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return jsonify({"error": "Forbidden"}), 403
        return "Forbidden", 403

    row = PlaylistTrack.query.filter_by(
        playlist_id=playlist_id, track_id=track_id
    ).first()
    if row:
        db.session.delete(row)
        db.session.commit()

    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"ok": True})
    return redirect(url_for("library.index"))


# ──────────────────────────────────────────────────────────────
# DELETE PLAYLIST
# ──────────────────────────────────────────────────────────────
@playlist_bp.route("/playlist/<int:playlist_id>/delete", methods=["GET", "POST"])
@login_required
def playlist_delete(playlist_id: int):
    playlist = Playlist.query.filter_by(
        id=playlist_id, user_id=current_user.id
    ).first_or_404()
    PlaylistTrack.query.filter_by(playlist_id=playlist_id).delete()
    db.session.delete(playlist)
    db.session.commit()
    return redirect(url_for("library.index"))


# ──────────────────────────────────────────────────────────────
# SHARE TOKEN — generate / return existing
# ──────────────────────────────────────────────────────────────
@playlist_bp.route("/playlist/<int:playlist_id>/share_token", methods=["POST"])
@login_required
def playlist_share_token(playlist_id: int):
    playlist = Playlist.query.filter_by(
        id=playlist_id, user_id=current_user.id
    ).first_or_404()

    if not playlist.share_token:
        playlist.share_token = secrets.token_urlsafe(16)
        db.session.commit()

    return jsonify({"token": playlist.share_token})


# ──────────────────────────────────────────────────────────────
# VIEW SHARED PLAYLIST (public — no login needed to view)
# ──────────────────────────────────────────────────────────────
@playlist_bp.route("/playlist/shared/<token>")
def playlist_shared_view(token: str):
    playlist = Playlist.query.filter_by(share_token=token).first_or_404()
    tracks = (
        db.session.query(Track)
        .join(PlaylistTrack, PlaylistTrack.track_id == Track.id)
        .filter(PlaylistTrack.playlist_id == playlist.id)
        .all()
    )
    return render_template(
        "playlist_shared.html",
        playlist=playlist,
        tracks=tracks,
        token=token
    )


# ──────────────────────────────────────────────────────────────
# SAVE SHARED PLAYLIST TO OWN ACCOUNT
# ──────────────────────────────────────────────────────────────
@playlist_bp.route("/playlist/shared/<token>/save", methods=["POST"])
@login_required
def playlist_shared_save(token: str):
    source = Playlist.query.filter_by(share_token=token).first_or_404()

    # Create a copy for the current user
    copy = Playlist(
        name=f"{source.name} (saved)",
        user_id=current_user.id
    )
    db.session.add(copy)
    db.session.flush()  # get copy.id

    source_tracks = (
        db.session.query(Track)
        .join(PlaylistTrack, PlaylistTrack.track_id == Track.id)
        .filter(PlaylistTrack.playlist_id == source.id)
        .all()
    )
    for t in source_tracks:
        db.session.add(PlaylistTrack(playlist_id=copy.id, track_id=t.id))

    db.session.commit()
    return redirect(url_for("playlist.playlist_view", playlist_id=copy.id))


# ──────────────────────────────────────────────────────────────
# ALL TRACKS AS JSON (for bulk-add modal)
# ──────────────────────────────────────────────────────────────
@playlist_bp.route("/library/tracks/json")
@login_required
def library_tracks_json():
    tracks = Track.query.order_by(Track.name).all()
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
