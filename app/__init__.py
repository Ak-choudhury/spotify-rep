from flask import Flask
from app.config import Config
from app.extensions import db, login_manager
from app.models import User
from app.routes import (
    auth_bp,
    library_bp,
    playlist_bp,
    stream_bp
)
from app.routes.offline_routes import offline_bp
from app.routes.video_routes import video_bp
from app.routes.stats_routes import stats_bp
from app.routes.admin_routes import admin_bp
from apscheduler.schedulers.background import BackgroundScheduler
import atexit

def create_app() -> Flask:
    app = Flask(__name__)
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)
    app.config.from_object(Config)

    db.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"

    @login_manager.user_loader
    def load_user(user_id: str):
        return User.query.get(int(user_id))

    # IMPORTANT: no url_prefix here
    app.register_blueprint(auth_bp)
    app.register_blueprint(library_bp)
    app.register_blueprint(playlist_bp)
    app.register_blueprint(stream_bp)
    app.register_blueprint(offline_bp)
    app.register_blueprint(video_bp)
    app.register_blueprint(stats_bp)
    app.register_blueprint(admin_bp)

    # ── Context processor: inject playlists into every template ──
    @app.context_processor
    def inject_sidebar_data():
        from flask_login import current_user
        from app.models import Playlist
        from app.models.video_playlist import VideoPlaylist
        from app.services.playlist_service import PlaylistService
        try:
            if current_user.is_authenticated:
                pls = (
                    Playlist.query
                    .filter_by(user_id=current_user.id)
                    .order_by(Playlist.created.desc())
                    .all()
                )
                PlaylistService.attach_playlist_thumbnails(pls)
                vpls = (
                    VideoPlaylist.query
                    .filter_by(user_id=current_user.id)
                    .order_by(VideoPlaylist.created.desc())
                    .all()
                )
                return dict(playlists=pls, video_playlists=vpls)
        except Exception:
            pass
        return dict(playlists=[], video_playlists=[])

    # ── Auto-sync every 5 minutes ──────────────────────────────
    from app.services.music_service import MusicService

    def scheduled_scan():
        with app.app_context():
            MusicService.scan_music_library()

    scheduler = BackgroundScheduler()
    scheduler.add_job(func=scheduled_scan, trigger="interval", hours=24)
    scheduler.start()
    atexit.register(lambda: scheduler.shutdown())
    # ───────────────────────────────────────────────────────────

    # ── Refresh / direct link on an SPA page ───────────────────
    # Pages like /offline or /playlist/3 only return a fragment (they are
    # meant for loadPage()). Opening one directly showed an unstyled
    # fragment, so serve the full app shell and let it load that page.
    import re
    from flask import request, render_template
    from flask_login import current_user
    SPA_PAGES = re.compile(r"^/(artists|offline|admin|video/|video/playlist/\d+|playlist/\d+)$")

    @app.before_request
    def spa_full_page():
        if (
            request.method == "GET"
            and request.headers.get("X-Requested-With") != "XMLHttpRequest"
            and SPA_PAGES.match(request.path)
            and current_user.is_authenticated
        ):
            return render_template("base.html", _active_url=request.full_path.rstrip("?"))

    @app.before_request
    def update_last_seen():
        from flask import request
        from flask_login import current_user
        from datetime import datetime
        if request.path.startswith('/static'):
            return
        if current_user.is_authenticated:
            current_user.last_seen = datetime.utcnow()
            db.session.commit()

    return app
