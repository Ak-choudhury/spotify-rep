from flask_login import UserMixin
from app.extensions import db
import secrets
from datetime import datetime, timedelta


class User(UserMixin, db.Model):
    """
    Application user.
    Authentication is handled via Flask-Login.
    """
    id                    = db.Column(db.Integer, primary_key=True)
    username              = db.Column(db.String(150), unique=True, nullable=False)
    email                 = db.Column(db.String(255), unique=True, nullable=False)
    password_hash         = db.Column(db.String(255), nullable=False)

    # Email confirmation
    email_confirmed       = db.Column(db.Boolean, default=False, nullable=False)
    confirm_token         = db.Column(db.String(100), unique=True, nullable=True)

    # Password reset
    reset_token           = db.Column(db.String(100), unique=True, nullable=True)
    reset_token_expiry    = db.Column(db.DateTime, nullable=True)
    last_seen             = db.Column(db.DateTime, nullable=True)
    is_admin              = db.Column(db.Boolean, default=False, nullable=False)

    # ── helpers ──────────────────────────────────────────────
    def generate_confirm_token(self):
        self.confirm_token = secrets.token_urlsafe(32)
        db.session.commit()
        return self.confirm_token

    def generate_reset_token(self):
        self.reset_token        = secrets.token_urlsafe(32)
        self.reset_token_expiry = datetime.utcnow() + timedelta(hours=1)
        db.session.commit()
        return self.reset_token

    def reset_token_valid(self):
        return (
            self.reset_token is not None
            and self.reset_token_expiry is not None
            and datetime.utcnow() < self.reset_token_expiry
        )
