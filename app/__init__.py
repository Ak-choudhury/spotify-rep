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
from app.routes.site_routes import site_bp
from app.routes.quran_routes import quran_bp
from apscheduler.schedulers.background import BackgroundScheduler
import atexit

def create_app() -> Flask:
    app = Flask(__name__)
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)
    app.config.from_object(Config)

    db.init_app(app)

    # SQLite: let pages read while a scan or the aligner is writing (WAL), and wait for
    # a busy database instead of failing straight away.
    from sqlalchemy import event
    with app.app_context():
        @event.listens_for(db.engine, "connect")
        def _sqlite_pragmas(conn, _rec):
            cur = conn.cursor()
            try:
                cur.execute("PRAGMA journal_mode=WAL")
                cur.execute("PRAGMA synchronous=NORMAL")
                # short wait: a long one freezes the whole worker (gevent) while it waits
                cur.execute("PRAGMA busy_timeout=3000")
            finally:
                cur.close()
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"

    @login_manager.unauthorized_handler
    def _unauthorized():
        """Guests hitting an account-only feature: JSON 401 for the app's
        fetch() calls (the page shows a sign-up prompt), redirect otherwise."""
        from flask import request, jsonify, redirect, url_for
        if request.headers.get("X-Requested-With") == "XMLHttpRequest" or request.path.startswith("/api/") \
                or request.method != "GET" or request.accept_mimetypes.best == "application/json":
            return jsonify({"error": "login_required", "message": "Create a free account to use this"}), 401
        return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))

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
    app.register_blueprint(site_bp)
    app.register_blueprint(quran_bp)
    from app.routes.alexa_routes import alexa_bp
    app.register_blueprint(alexa_bp)
    from app.routes.connect_routes import connect_bp
    app.register_blueprint(connect_bp)
    from app.routes.visit_routes import visit_bp
    app.register_blueprint(visit_bp)
    from app.routes.tiktok_routes import tiktok_bp
    app.register_blueprint(tiktok_bp)

    # ── Site identity for every template (name, description, legal) ──
    @app.context_processor
    def inject_site():
        from datetime import date
        from flask_login import current_user
        c = app.config
        return dict(
            site=dict(
                name=c["SITE_NAME"], tagline=c["SITE_TAGLINE"], description=c["SITE_DESCRIPTION"],
                url=c["SITE_URL"].rstrip("/"), operator=c["OPERATOR_NAME"], contact_email=c["CONTACT_EMAIL"],
                legal_updated=c["LEGAL_UPDATED"], year=date.today().year,
            ),
            is_guest=not current_user.is_authenticated,
        )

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

    # ── Add new columns to existing SQLite databases (create_all won't) ──
    with app.app_context():
        from sqlalchemy import inspect, text
        try:
            db.create_all()
            cols = {c["name"] for c in inspect(db.engine).get_columns("track")}
            with db.engine.begin() as conn:
                if "surahs" not in cols:
                    conn.execute(text("ALTER TABLE track ADD COLUMN surahs VARCHAR(200)"))
                if "ayah_timings" not in cols:
                    conn.execute(text("ALTER TABLE track ADD COLUMN ayah_timings TEXT"))
                if "timings_source" not in cols:
                    conn.execute(text("ALTER TABLE track ADD COLUMN timings_source VARCHAR(20)"))
                if "word_timings" not in cols:
                    conn.execute(text("ALTER TABLE track ADD COLUMN word_timings TEXT"))
                if "share_id" not in cols:
                    conn.execute(text("ALTER TABLE track ADD COLUMN share_id VARCHAR(5)"))
                conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_track_share_id ON track (share_id)"))
            from app.models.track import assign_share_ids
            n = assign_share_ids()
            if n:
                print(f"Gave {n} tracks a share id")
        except Exception as e:
            print("Schema check skipped:", e)

    # ── Auto-sync every 5 minutes ──────────────────────────────
    from app.services.music_service import MusicService

    def scheduled_scan():
        with app.app_context():
            MusicService.scan_music_library()

    scheduler = BackgroundScheduler()
    scheduler.add_job(func=scheduled_scan, trigger="interval", hours=24)
    from app.routes.tiktok_routes import auto_make
    scheduler.add_job(func=lambda: auto_make(app), trigger="interval", hours=1)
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
    SPA_PAGES = re.compile(r"^/(artists|offline|admin|mushaf|video/|video/playlist/\d+|playlist/\d+)$")
    GUEST_PAGES = re.compile(r"^/(artists|mushaf|video/)$")

    @app.before_request
    def spa_full_page():
        if (
            request.method == "GET"
            and request.headers.get("X-Requested-With") != "XMLHttpRequest"
            and SPA_PAGES.match(request.path)
            and (current_user.is_authenticated or GUEST_PAGES.match(request.path))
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
            # at most every 5 minutes (it used to write on every request, even each
            # thumbnail and audio chunk), and never let a busy database break a page
            now = datetime.utcnow()
            last = current_user.last_seen
            if last is None or (now - last).total_seconds() > 300:
                try:
                    current_user.last_seen = now
                    db.session.commit()
                except Exception:
                    db.session.rollback()

    return app
