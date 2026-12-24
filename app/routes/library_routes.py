from flask import Blueprint, render_template, request, jsonify, url_for, session, abort, current_app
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


def _user_playlists():
    """(audio playlists, video playlists) for the logged-in user; empty for guests."""
    if not current_user.is_authenticated:
        return [], []
    playlists = (
        Playlist.query
        .filter_by(user_id=current_user.id)
        .order_by(Playlist.created.desc())
        .all()
    )
    PlaylistService.attach_playlist_thumbnails(playlists)
    video_playlists = VideoPlaylist.query.filter_by(user_id=current_user.id).order_by(VideoPlaylist.created.desc()).all()
    return playlists, video_playlists


@library_bp.route("/library/more")
def library_more():
    """Next batch of track cards (HTML) for the library grid."""
    search = request.args.get("search", "").strip()
    offset = max(request.args.get("offset", 0, type=int), 0)
    limit  = min(max(request.args.get("limit", 200, type=int), 1), MORE_BATCH_MAX)
    tracks = _library_query(search).offset(offset).limit(limit).all()
    return render_template("_track_cards.html", tracks=tracks)


@library_bp.route("/artists")
def artists_page():
    """Artists browse page (SPA partial or full base)."""
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return render_template("artists_partial.html")
    return render_template("base.html", _active_url="/artists")


@library_bp.route("/")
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

    playlists, video_playlists = _user_playlists()

    return render_template(
        "base.html",
        tracks=tracks,
        total=total,
        page_size=PAGE_SIZE,
        playlists=playlists,
        video_playlists=video_playlists,
        search=search
    )


# ── Share links ───────────────────────────────────────────────

def _share_url(track):
    return f"{current_app.config['SITE_URL'].rstrip('/')}/t/{track.share_id}"


@library_bp.route("/api/track/<int:track_id>/share")
def track_share(track_id):
    """Share link for a track (anyone can share, guests included)."""
    track = Track.query.get_or_404(track_id)
    if not track.share_id:
        from app.models.track import assign_share_ids
        assign_share_ids()
    artist = "" if (track.artist or "").strip().lower() in ("", "unknown") else track.artist
    return jsonify({"id": track.share_id, "url": _share_url(track), "name": track.name, "artist": artist})


@library_bp.route("/t/<code>")
def shared_track(code):
    """A shared track: opens the site with that recitation ready to play,
    with its title, reciter and artwork in link previews."""
    track = Track.query.filter_by(share_id=code.lower()).first()
    if not track:
        abort(404)
    if not current_user.is_authenticated:
        session["guest_track"] = track.id          # a shared track always plays for guests
    is_video = track.media_type == "video"
    artist = "" if (track.artist or "").strip().lower() in ("", "unknown") else track.artist
    base = current_app.config["SITE_URL"].rstrip("/")
    thumb = url_for("video.video_thumbnail" if is_video else "stream.thumbnail", track_id=track.id)
    shared = {"id": track.id, "share": track.share_id, "name": track.name, "artist": artist,
              "video": is_video, "thumb": thumb,
              "audio": None if is_video else url_for("stream.stream", track_id=track.id)}
    meta = dict(page_title=f"{track.name}" + (f" — {artist}" if artist else ""),
                page_description=f"Listen to {track.name}" + (f" recited by {artist}" if artist else "")
                                 + f" on {current_app.config['SITE_NAME']}.",
                og_image=(base + thumb) if track.thumbnail_path else None, og_type="music.song" if not is_video else "video.other",
                canonical=_share_url(track))
    if is_video:
        return render_template("base.html", _active_url=f"/video/?v={track.id}", shared=shared, **meta)
    search = ""
    tracks_query = _library_query(search)
    playlists, video_playlists = _user_playlists()
    return render_template("base.html", tracks=tracks_query.limit(PAGE_SIZE).all(),
                           total=tracks_query.count(), page_size=PAGE_SIZE, playlists=playlists,
                           video_playlists=video_playlists, search=search, shared=shared, **meta)


@library_bp.route("/library")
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

    playlists, video_playlists = _user_playlists()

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
