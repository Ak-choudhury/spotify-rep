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

    # ── Site identity (shown in titles, emails, legal pages, search results) ──
    SITE_NAME        = os.getenv("SITE_NAME", "Mutma'innah")
    SITE_TAGLINE     = os.getenv("SITE_TAGLINE", "Qur'an recitations, beautifully simple")
    SITE_DESCRIPTION = os.getenv(
        "SITE_DESCRIPTION",
        "Listen to Qur'an recitations from renowned reciters. Stream for free, build playlists, "
        "save recitations for offline listening, and read along with the Arabic text and an "
        "English translation of the meanings."
    )
    SITE_URL         = os.getenv("SITE_URL", "https://quran.akdev.uk")
    # Alexa skill (docs/ALEXA.md): off until the skill id is set
    ALEXA_SKILL_ID   = os.getenv("ALEXA_SKILL_ID", "")
    ALEXA_INVOCATION = os.getenv("ALEXA_INVOCATION", "quran recitations")
    OPERATOR_NAME    = os.getenv("OPERATOR_NAME", "Abul Kalam Choudhury")
    CONTACT_EMAIL    = os.getenv("CONTACT_EMAIL", "akdev.uk.projects@gmail.com")
    LEGAL_UPDATED    = "17 December 2026"

