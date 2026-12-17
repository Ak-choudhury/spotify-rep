from werkzeug.security import generate_password_hash, check_password_hash
from app.models import User
from app.extensions import db
from flask import url_for, current_app
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart


class AuthService:
    """
    Authentication and user creation logic.
    """

    # ── Email sending ─────────────────────────────────────────
    @staticmethod
    def _send_email(to_email: str, subject: str, html_body: str) -> None:
        cfg = current_app.config
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        # CHANGE 1: Use MAIL_DEFAULT_SENDER for the display header
        msg["From"]    = cfg.get("MAIL_DEFAULT_SENDER", cfg["MAIL_USERNAME"])
        msg["To"]      = to_email
        msg.attach(MIMEText(html_body, "html"))

        with smtplib.SMTP(cfg["MAIL_SERVER"], cfg["MAIL_PORT"]) as server:
            server.ehlo()
            server.starttls()
            server.login(cfg["MAIL_USERNAME"], cfg["MAIL_PASSWORD"])
            # CHANGE 2: Enforce the alias in the SMTP envelope
            server.sendmail(cfg.get("MAIL_DEFAULT_SENDER", cfg["MAIL_USERNAME"]), to_email, msg.as_string())

    # ── Registration ──────────────────────────────────────────
    @staticmethod
    def create_user(username: str, email: str, password: str) -> User:
        user = User(
            username      = username,
            email         = email.lower().strip(),
            password_hash = generate_password_hash(password),
            email_confirmed = False
        )
        db.session.add(user)
        db.session.commit()
        return user

    @staticmethod
    def send_confirmation_email(user: User) -> None:
        token = user.generate_confirm_token()
        link  = url_for("auth.confirm_email", token=token, _external=True)
        html  = f"""
        <div style="font-family:Arial,sans-serif;background:#0b100e;color:#fff;padding:30px;">
          <h2 style="color:#1f9d74;">Confirm your email</h2>
          <p>Thanks for registering! Click below to confirm your email address.</p>
          <a href="{link}"
             style="display:inline-block;margin-top:12px;padding:12px 24px;
                    background:#1f9d74;color:#000;border-radius:999px;
                    text-decoration:none;font-weight:bold;">
            Confirm Email
          </a>
          <p style="margin-top:20px;color:#aaa;font-size:12px;">
            If you didn't create an account, ignore this email.
          </p>
        </div>
        """
        AuthService._send_email(user.email, f"Confirm your {current_app.config['SITE_NAME']} account", html)

    # ── Login ─────────────────────────────────────────────────
    @staticmethod
    def verify_credentials(email: str, password: str) -> "User | None":
        user = User.query.filter_by(email=email.lower().strip()).first()
        if user and check_password_hash(user.password_hash, password):
            return user
        return None

    # ── Password reset ────────────────────────────────────────
    @staticmethod
    def send_reset_email(user: User) -> None:
        token = user.generate_reset_token()
        link  = url_for("auth.reset_password", token=token, _external=True)
        html  = f"""
        <div style="font-family:Arial,sans-serif;background:#0b100e;color:#fff;padding:30px;">
          <h2 style="color:#1f9d74;">Reset your password</h2>
          <p>Click below to reset your password. This link expires in <strong>1 hour</strong>.</p>
          <a href="{link}"
             style="display:inline-block;margin-top:12px;padding:12px 24px;
                    background:#1f9d74;color:#000;border-radius:999px;
                    text-decoration:none;font-weight:bold;">
            Reset Password
          </a>
          <p style="margin-top:20px;color:#aaa;font-size:12px;">
            If you didn't request this, ignore this email.
          </p>
        </div>
        """
        AuthService._send_email(user.email, f"Reset your {current_app.config['SITE_NAME']} password", html)

    @staticmethod
    def reset_password(token: str, new_password: str) -> bool:
        user = User.query.filter_by(reset_token=token).first()
        if not user or not user.reset_token_valid():
            return False
        user.password_hash      = generate_password_hash(new_password)
        user.reset_token        = None
        user.reset_token_expiry = None
        db.session.commit()
        return True
