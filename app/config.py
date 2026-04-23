import os

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

class Config:
    """
    Centralized configuration.
    """

    SECRET_KEY = os.getenv("SECRET_KEY", "local_secret_key")

    db_path = os.getenv("DB_PATH", os.path.join(PROJECT_ROOT, "data", "music.db"))
    SQLALCHEMY_DATABASE_URI = f"sqlite:///{db_path}?timeout=30"
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    music_path     = os.getenv("MUSIC_PATH",     os.path.join(PROJECT_ROOT, "music"))
    thumbnail_path = os.getenv("THUMBNAIL_PATH", os.path.join(PROJECT_ROOT, "thumbnails"))

    # ── Gmail SMTP ────────────────────────────────────────────
    MAIL_SERVER   = "smtp.gmail.com"
    MAIL_PORT     = 587
    MAIL_USERNAME = os.getenv("MAIL_USERNAME", "")   # your Gmail address
    MAIL_PASSWORD = os.getenv("MAIL_PASSWORD", "")   # Gmail App Password (not your real password)
