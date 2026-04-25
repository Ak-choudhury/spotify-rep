from flask import Blueprint, render_template, send_from_directory, current_app, make_response
from flask_login import login_required, current_user
from app.models import Playlist
from app.services.playlist_service import PlaylistService
import os

offline_bp = Blueprint("offline", __name__)


@offline_bp.route("/offline")
@login_required
def offline_page():
    """Renders the downloaded tracks page."""
    playlists = (
        Playlist.query
        .filter_by(user_id=current_user.id)
        .order_by(Playlist.created.desc())
        .all()
    )
    PlaylistService.attach_playlist_thumbnails(playlists)
    return render_template("offline_partial.html", playlists=playlists)


@offline_bp.route("/sw.js")
def service_worker():
    """
    Serve SW from root path so its scope covers the entire app.
    The Service-Worker-Allowed header explicitly grants full scope.
    """
    static_dir = os.path.join(current_app.root_path, "static")
    response = make_response(
        send_from_directory(static_dir, "sw.js", mimetype="application/javascript")
    )
    response.headers["Service-Worker-Allowed"] = "/"
    response.headers["Cache-Control"] = "no-cache"
    return response
