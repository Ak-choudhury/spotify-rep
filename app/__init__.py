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
