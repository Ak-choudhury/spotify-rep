from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_user, logout_user, current_user
from app.services.auth_service import AuthService
from app.models import User
from app.extensions import db

auth_bp = Blueprint("auth", __name__)


# ── Login ──────────────────────────────────────────────────────────────────
@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("library.index"))
    error = None
    if request.method == "POST":
        user = AuthService.verify_credentials(
            request.form["email"],
            request.form["password"]
        )
        if user:
            if not user.email_confirmed:
                error = "Please confirm your email before logging in. Check your inbox."
            else:
                login_user(user)
                return redirect(url_for("library.index"))
        else:
            error = "Invalid email or password"
    return render_template("login.html", error=error)


# ── Register ───────────────────────────────────────────────────────────────
@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    error = None
    if request.method == "POST":
        username = request.form["username"].strip()
        email    = request.form["email"].strip().lower()
        password = request.form["password"]
        confirm  = request.form["confirm_password"]

        if not request.form.get("agree"):
            error = "Please confirm you agree to the Terms and have read the Privacy notice"
        elif not username or len(username) > 150:
            error = "Please choose a username (max 150 characters)"
        elif len(password) < 8:
            error = "Password must be at least 8 characters"
        elif password != confirm:
            error = "Passwords do not match"
        elif User.query.filter_by(username=username).first():
            error = "Username already taken"
        elif User.query.filter_by(email=email).first():
            error = "An account with that email already exists"
        else:
            user = AuthService.create_user(username, email, password)
            try:
                AuthService.send_confirmation_email(user)
                return render_template("confirm_pending.html", email=email)
            except Exception as e:
                # If email fails, still created — show error but don't crash
                error = f"Account created but couldn't send confirmation email: {e}"

    return render_template("register.html", error=error)


# ── Email confirmation ─────────────────────────────────────────────────────
@auth_bp.route("/confirm/<token>", methods=["GET"])
def confirm_email(token):
    user = User.query.filter_by(confirm_token=token).first()
    if not user:
        return render_template("login.html", error="Invalid or expired confirmation link.")
    user.email_confirmed = True
    user.confirm_token   = None
    db.session.commit()
    login_user(user)
    return redirect(url_for("library.index"))


# ── Forgot password ────────────────────────────────────────────────────────
@auth_bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    message = None
    if request.method == "POST":
        email = request.form["email"].strip().lower()
        user  = User.query.filter_by(email=email).first()
        # Always show same message to avoid email enumeration
        message = "If that email exists, a reset link has been sent."
        if user:
            try:
                AuthService.send_reset_email(user)
            except Exception:
                pass  # silently fail to avoid enumeration
    return render_template("forgot_password.html", message=message)


# ── Reset password ─────────────────────────────────────────────────────────
@auth_bp.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    user = User.query.filter_by(reset_token=token).first()
    if not user or not user.reset_token_valid():
        return render_template("login.html", error="Reset link is invalid or has expired.")

    error = None
    if request.method == "POST":
        password = request.form["password"]
        confirm  = request.form["confirm_password"]
        if len(password) < 8:
            error = "Password must be at least 8 characters"
        elif password != confirm:
            error = "Passwords do not match"
        else:
            AuthService.reset_password(token, password)
            return render_template("login.html", message="Password reset! You can now log in.")

    return render_template("reset_password.html", token=token, error=error)


# ── Logout ─────────────────────────────────────────────────────────────────
@auth_bp.route("/logout")
def logout():
    logout_user()
    return redirect("/")
