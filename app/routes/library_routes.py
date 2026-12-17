from flask import Blueprint, render_template, request, jsonify, url_for
from flask_login import login_required, current_user

from app.models import Track, Playlist
from app.models.video_playlist import VideoPlaylist
from app.services.playlist_service import PlaylistService
from app.models import PlaylistTrack
from app.extensions import db

library_bp = Blueprint("library", __name__)

# How many track cards are rendered in the first HTML response.
# The rest are fetched in batches from /library/more after the page is usable.
PAGE_SIZE = 60
MORE_BATCH_MAX = 400


def _library_query(search=""):
    """Audio tracks for the library grid, optionally keyword-filtered.
    Always ordered so offset/limit paging is stable."""
    tracks_query = Track.query.filter(Track.media_type != 'video')
    if search:
        for keyword in search.split():
            tracks_query = tracks_query.filter(
                Track.name.ilike(f"%{keyword}%") |
                Track.artist.ilike(f"%{keyword}%")
            )
    return tracks_query.order_by(Track.name.asc(), Track.id.asc())


@library_bp.route("/library/more")
@login_required
def library_more():
    """Next batch of track cards (HTML) for the library grid."""
    search = request.args.get("search", "").strip()
    offset = max(request.args.get("offset", 0, type=int), 0)
    limit  = min(max(request.args.get("limit", 200, type=int), 1), MORE_BATCH_MAX)
    tracks = _library_query(search).offset(offset).limit(limit).all()
    return render_template("_track_cards.html", tracks=tracks)


@library_bp.route("/artists")
@login_required
def artists_page():
    """Artists browse page (SPA partial or full base)."""
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return render_template("artists_partial.html")
    return render_template("base.html", _active_url="/artists")


@library_bp.route("/")
@login_required
def index():
    """
    Full page load.
    Renders the base layout with library content.
    """
    # loadPage('/') (e.g. Back button to home) must get the partial,
    # otherwise a whole second app shell is nested inside #content.
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return library_partial()

    search = request.args.get("search", "").strip()

    # Only the first page of cards is rendered; the rest is streamed in
    # by index_partial.html from /library/more (keeps first load fast).
    tracks_query = _library_query(search)
    total  = tracks_query.count()
    tracks = tracks_query.limit(PAGE_SIZE).all()

    playlists = (
        Playlist.query
        .filter_by(user_id=current_user.id)
        .order_by(Playlist.created.desc())
        .all()
    )

    PlaylistService.attach_playlist_thumbnails(playlists)
    video_playlists = VideoPlaylist.query.filter_by(user_id=current_user.id).order_by(VideoPlaylist.created.desc()).all()

    return render_template(
        "base.html",
        tracks=tracks,
        total=total,
        page_size=PAGE_SIZE,
        playlists=playlists,
        video_playlists=video_playlists,
        search=search
    )


@library_bp.route("/library")
@login_required
def library_partial():
    """
    Partial library view.
    Used by SPA navigation without full HTML layout.
    """

    search = request.args.get("search", "").strip()

    # Only the first page of cards is rendered; the rest is streamed in
    # by index_partial.html from /library/more (keeps first load fast).
    tracks_query = _library_query(search)
    total  = tracks_query.count()
    tracks = tracks_query.limit(PAGE_SIZE).all()

    playlists = (
        Playlist.query
        .filter_by(user_id=current_user.id)
        .order_by(Playlist.created.desc())
        .all()
    )

    PlaylistService.attach_playlist_thumbnails(playlists)
    video_playlists = VideoPlaylist.query.filter_by(user_id=current_user.id).order_by(VideoPlaylist.created.desc()).all()

    if request.headers.get('X-Requested-With') != 'XMLHttpRequest':
        return render_template(
            "base.html",
            tracks=tracks,
            total=total,
            page_size=PAGE_SIZE,
            playlists=playlists,
            video_playlists=video_playlists,
            search=search
        )
    return render_template(
        "index_partial.html",
        video_playlists=video_playlists,
        tracks=tracks,
        total=total,
        page_size=PAGE_SIZE,
        playlists=playlists,
        search=search
    )


@library_bp.route("/api/library")
@login_required
def api_library():
    """
    JSON library endpoint used by the frontend.
    Fixes: /api/library returning 404.
    """

    search = request.args.get("search", "").strip()
    tracks_query = Track.query

    if search:
        for keyword in search.split():
            tracks_query = tracks_query.filter(
                Track.name.ilike(f"%{keyword}%") |
                Track.artist.ilike(f"%{keyword}%")
            )
        tracks = tracks_query.all()
    else:
        tracks = Track.query.order_by(Track.name.asc()).all()

    # IMPORTANT: return file URLs pointing at your existing stream endpoint
    return jsonify([
        {
            "id": t.id,
            "name": t.name,
            "artist": t.artist,
            "file": url_for("stream.stream", track_id=t.id),
            "thumb": url_for("stream.thumbnail", track_id=t.id),
        }
        for t in tracks
    ])


# ── Playlists JSON (for add-to-playlist modal) ─────────────────────
@library_bp.route("/library/playlists/json")
@login_required
def playlists_json():
    playlists = (
        Playlist.query
        .filter_by(user_id=current_user.id)
        .order_by(Playlist.created.desc())
        .all()
    )
    PlaylistService.attach_playlist_thumbnails(playlists)
    return jsonify([
        {
            "id":   pl.id,
            "name": pl.name,
            "thumb_track_id": getattr(pl, 'thumb_track_id', None)
        }
        for pl in playlists
    ])


# ── Add single track to playlist (JSON) ───────────────────────────
@library_bp.route("/library/playlist/<int:playlist_id>/add", methods=["POST"])
@login_required
def playlist_add_json(playlist_id):
    playlist = Playlist.query.filter_by(
        id=playlist_id, user_id=current_user.id
    ).first()
    if not playlist:
        return jsonify({"error": "Not found"}), 404
    data = request.get_json(force=True)
    track_id = data.get('track_id')
    if track_id and not PlaylistTrack.query.filter_by(
        playlist_id=playlist_id, track_id=track_id
    ).first():
        db.session.add(PlaylistTrack(playlist_id=playlist_id, track_id=track_id))
        db.session.commit()
    return jsonify({"ok": True})


# ── Create playlist + optionally add track (JSON) ──────────────────
@library_bp.route("/library/playlist/create", methods=["POST"])
@login_required
def playlist_create_json():
    data = request.get_json(force=True)
    name = (data.get('name') or '').strip()
    if not name:
        return jsonify({"error": "Name required"}), 400
    playlist = Playlist(name=name, user_id=current_user.id)
    db.session.add(playlist)
    db.session.flush()   # get playlist.id before commit
    track_id = data.get('track_id')
    if track_id:
        db.session.add(PlaylistTrack(playlist_id=playlist.id, track_id=track_id))
    db.session.commit()
    return jsonify({"ok": True, "id": playlist.id, "name": playlist.name})
