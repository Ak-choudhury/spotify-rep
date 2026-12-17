import os

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

class Config:
    """
    Centralized configuration.
    """

    # Read from the environment (.env on the server). Never hard-code it here:
    # anyone with this key can forge a login cookie for any account.
    SECRET_KEY = os.getenv("SECRET_KEY")
    if not SECRET_KEY:
        raise RuntimeError("SECRET_KEY is not set - add it to .env (see .env.example)")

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
    MAIL_DEFAULT_SENDER = os.getenv("MAIL_DEFAULT_SENDER") or MAIL_USERNAME
