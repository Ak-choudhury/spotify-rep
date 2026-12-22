"""Public pages: about, legal, manifest, robots, sitemap, account deletion, Android app."""
import json
import os
import re
from datetime import datetime

from flask import (Blueprint, render_template, current_app, jsonify, request,
                   Response, redirect, url_for, flash, send_file, abort)
from flask_login import login_required, current_user, logout_user
from werkzeug.security import check_password_hash

from app.extensions import db
from app.models import User, Playlist, PlaylistTrack, ListenEvent
from app.models.video_playlist import VideoPlaylist, VideoPlaylistTrack

site_bp = Blueprint("site", __name__)

LEGAL_PAGES = {
    "about":         "About",
    "privacy":       "Privacy notice",
    "cookies":       "Cookies and device storage",
    "terms":         "Terms of use",
    "copyright":     "Copyright, credits and takedown",
    "accessibility": "Accessibility",
}


@site_bp.route("/<any(about, privacy, cookies, terms, copyright, accessibility):page>")
def legal(page):
    return render_template(f"legal/{page}.html", page_title=LEGAL_PAGES[page])


@site_bp.route("/manifest.webmanifest")
def manifest():
    cfg = current_app.config
    data = {
        "name": f"{cfg['SITE_NAME']} — Qur'an recitations",
        "short_name": cfg["SITE_NAME"],
        "description": cfg["SITE_DESCRIPTION"],
        "start_url": "/", "scope": "/", "display": "standalone",
        "background_color": "#0b100e", "theme_color": "#0b100e", "lang": "en-GB",
        "categories": ["education", "music", "lifestyle"],
        "icons": [
            {"src": "/static/img/icon-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": "/static/img/icon-512.png", "sizes": "512x512", "type": "image/png"},
            {"src": "/static/img/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
            {"src": "/static/img/icon.svg", "sizes": "any", "type": "image/svg+xml"},
        ],
    }
    resp = jsonify(data)
    resp.mimetype = "application/manifest+json"
    return resp


@site_bp.route("/robots.txt")
def robots():
    url = current_app.config["SITE_URL"]
    body = ("User-agent: *\n"
            "Disallow: /stream/\nDisallow: /admin\nDisallow: /api/\nDisallow: /reset-password/\nDisallow: /confirm/\n"
            f"Sitemap: {url}/sitemap.xml\n")
    return Response(body, mimetype="text/plain")


# ── Android app ───────────────────────────────────────────────
# tools/build_android.sh builds the APK on the server into data/android/.

def _android_dir():
    data = os.getenv("DATA_PATH") or os.path.join(os.path.dirname(current_app.root_path), "data")
    return os.path.join(data, "android")


def android_info():
    """Version info of the built APK, or None when it hasn't been built yet."""
    d = _android_dir()
    if not os.path.isfile(os.path.join(d, "app.apk")):
        return None
    try:
        with open(os.path.join(d, "app.json")) as f:
            info = json.load(f)
    except (OSError, ValueError):
        info = {}
    info["size"] = os.path.getsize(os.path.join(d, "app.apk"))
    info["size_mb"] = round(info["size"] / 1048576, 1)
    return info


@site_bp.route("/.well-known/assetlinks.json")
def assetlinks():
    # Proves to Android that the app belongs to this site, so it opens without a browser bar.
    path = os.path.join(_android_dir(), "assetlinks.json")
    body = "[]"
    if os.path.isfile(path):
        with open(path) as f:
            body = f.read()
    resp = Response(body, mimetype="application/json")
    resp.headers["Cache-Control"] = "public, max-age=3600"
    return resp


@site_bp.route("/download/android")
def download_android():
    if not android_info():
        abort(404)
    slug = re.sub(r"[^a-z0-9]+", "-", current_app.config["SITE_NAME"].lower().replace("'", "")).strip("-") or "app"
    resp = send_file(os.path.join(_android_dir(), "app.apk"),
                     mimetype="application/vnd.android.package-archive",
                     as_attachment=True, download_name=f"{slug}.apk", max_age=0)
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@site_bp.route("/api/app-info")
def app_info():
    info = android_info()
    return jsonify({"android": bool(info), "version": (info or {}).get("version"),
                    "size_mb": (info or {}).get("size_mb")})


@site_bp.route("/app")
def get_app():
    return render_template("get_app.html", page_title="Get the app", android=android_info(),
                           page_description=f"Install {current_app.config['SITE_NAME']} on your phone or computer.")


@site_bp.route("/sitemap.xml")
def sitemap():
    url = current_app.config["SITE_URL"]
    pages = ["/", "/mushaf", "/app", "/login", "/register"] + [f"/{p}" for p in LEGAL_PAGES]
    items = "".join(f"<url><loc>{url}{p}</loc></url>" for p in pages)
    xml = f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{items}</urlset>'
    return Response(xml, mimetype="application/xml")


@site_bp.route("/account/delete", methods=["GET", "POST"])
@login_required
def delete_account():
    """UK GDPR right to erasure — self-service account deletion."""
    error = None
    if request.method == "POST":
        if not check_password_hash(current_user.password_hash, request.form.get("password", "")):
            error = "That password is not correct."
        else:
            uid = current_user.id
            pl_ids = [p.id for p in Playlist.query.filter_by(user_id=uid).all()]
            if pl_ids:
                PlaylistTrack.query.filter(PlaylistTrack.playlist_id.in_(pl_ids)).delete(synchronize_session=False)
            Playlist.query.filter_by(user_id=uid).delete()
            vpl_ids = [p.id for p in VideoPlaylist.query.filter_by(user_id=uid).all()]
            if vpl_ids:
                VideoPlaylistTrack.query.filter(VideoPlaylistTrack.playlist_id.in_(vpl_ids)).delete(synchronize_session=False)
            VideoPlaylist.query.filter_by(user_id=uid).delete()
            ListenEvent.query.filter_by(user_id=uid).delete()
            user = User.query.get(uid)
            logout_user()
            db.session.delete(user)
            db.session.commit()
            return render_template("login.html", message="Your account and all its data have been deleted.")
    return render_template("account_delete.html", page_title="Delete account", error=error)
