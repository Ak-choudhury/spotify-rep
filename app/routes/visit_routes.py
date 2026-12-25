"""Visitor statistics: real browsers only, no cookies."""
import hashlib
import os
import re
from collections import Counter
from datetime import datetime, timedelta
from urllib.parse import urlparse

from flask import Blueprint, jsonify, request, current_app
from flask_login import current_user
from sqlalchemy import func

from app.extensions import db
from app.models.page_view import PageView
from app.models.user import User
from app.routes.admin_routes import admin_required

visit_bp = Blueprint("visit", __name__)

BOT = re.compile(r"bot|crawl|spider|slurp|preview|fetch|headless|lighthouse|python|curl|wget|"
                 r"monitor|uptime|scan|facebookexternal|whatsapp|discord|telegram", re.I)


def _salt():
    day = datetime.utcnow().strftime("%Y-%m-%d")
    return (current_app.config.get("SECRET_KEY") or "x") + day


def _ua_bits(ua):
    if re.search(r"iPad|Tablet|SM-T", ua):
        device = "tablet"
    elif re.search(r"Mobi|Android|iPhone", ua):
        device = "mobile"
    else:
        device = "desktop"
    browser = ("Edge" if "Edg/" in ua else "Samsung" if "SamsungBrowser" in ua else
               "Opera" if "OPR/" in ua else "Firefox" if "Firefox/" in ua else
               "Chrome" if "Chrome/" in ua else "Safari" if "Safari/" in ua else "Other")
    os_ = ("Android" if "Android" in ua else "iOS" if re.search(r"iPhone|iPad|iPod", ua) else
           "Windows" if "Windows" in ua else "macOS" if "Mac OS" in ua else
           "Linux" if "Linux" in ua else "Other")
    return device, browser, os_


@visit_bp.route("/api/visit", methods=["POST"])
def visit():
    d = request.get_json(silent=True) or {}
    ua = request.headers.get("User-Agent", "")
    if not ua or BOT.search(ua) or d.get("wd"):
        return jsonify({}), 204
    path = str(d.get("path") or "/")[:200]
    if path.startswith(("/static", "/api")):
        return jsonify({}), 204
    ip = request.headers.get("CF-Connecting-IP") or request.remote_addr or ""
    device, browser, os_ = _ua_bits(ua)
    if d.get("app"):
        device = "app"
    ref = ""
    try:
        host = urlparse(str(d.get("ref") or "")).hostname or ""
        if host and host != request.host:
            ref = host[4:] if host.startswith("www.") else host
    except ValueError:
        pass
    country = (request.headers.get("CF-IPCountry") or "")[:2].upper()
    if country in ("XX", "T1"):
        country = ""
    pv = PageView(visitor=hashlib.sha256((_salt() + ip + ua).encode()).hexdigest()[:16],
                  user_id=current_user.id if current_user.is_authenticated else None,
                  path=path, referrer=ref[:120] or None, country=country or None,
                  device=device, browser=browser, os=os_)
    try:
        db.session.add(pv)
        # keep about a year
        if pv.visitor.startswith("00"):
            PageView.query.filter(PageView.ts < datetime.utcnow() - timedelta(days=400)).delete()
        db.session.commit()
        return jsonify({"id": pv.id})
    except Exception:
        db.session.rollback()
        return jsonify({}), 204


@visit_bp.route("/api/visit/<int:vid>/end", methods=["POST"])
def visit_end(vid):
    d = request.get_json(silent=True, force=True) or {}
    try:
        secs = max(0, min(int(d.get("s") or 0), 4 * 3600))
        pv = db.session.get(PageView, vid)
        if pv and pv.seconds is None and pv.ts > datetime.utcnow() - timedelta(hours=5):
            pv.seconds = secs
            db.session.commit()
    except Exception:
        db.session.rollback()
    return jsonify({}), 204


def _group(path):
    """/t/ab3k9 → /t/…, /playlist/12 → /playlist/…"""
    return re.sub(r"^/(t|playlist|video/playlist|surah)/[^/]+", r"/\1/…", path)


@visit_bp.route("/api/admin/visits")
@admin_required
def visits_stats():
    days = max(1, min(int(request.args.get("days", 7)), 400))
    now = datetime.utcnow()
    since = now - timedelta(days=days)
    rows = PageView.query.filter(PageView.ts >= since).order_by(PageView.ts).all()
    prev_since = since - timedelta(days=days)
    prev = db.session.query(func.count(func.distinct(PageView.visitor + func.date(PageView.ts)))) \
        .filter(PageView.ts >= prev_since, PageView.ts < since).scalar() or 0

    # a visitor is counted once per day (the hash changes daily)
    visitors = {(r.visitor, r.ts.date()) for r in rows}
    users = {r.user_id for r in rows if r.user_id}
    timed = [r.seconds for r in rows if r.seconds]
    per_visit = Counter((r.visitor, r.ts.date()) for r in rows)
    bounce = sum(1 for c in per_visit.values() if c == 1)

    # chart: per day, or per hour for 1 day
    buckets = []
    if days == 1:
        for h in range(24, -1, -1):
            start = (now - timedelta(hours=h)).replace(minute=0, second=0, microsecond=0)
            buckets.append((start, start + timedelta(hours=1), start.strftime("%H:00")))
    else:
        for i in range(days - 1, -1, -1):
            dd = (now - timedelta(days=i)).date()
            start = datetime(dd.year, dd.month, dd.day)
            buckets.append((start, start + timedelta(days=1), start.strftime("%d %b")))
    chart, j = [], 0
    for a, b, label in buckets:
        vs, pv = set(), 0
        for r in rows:
            if a <= r.ts < b:
                vs.add(r.visitor); pv += 1
        chart.append({"label": label, "visitors": len(vs), "views": pv})

    def top(key, n=10):
        c = Counter()
        seen = set()
        for r in rows:                                  # count visitors, not views
            k = key(r)
            if k and (k, r.visitor, r.ts.date()) not in seen:
                seen.add((k, r.visitor, r.ts.date()))
                c[k] += 1
        return c.most_common(n)

    names = {u.id: u.username for u in User.query.filter(User.id.in_(users)).all()} if users else {}
    recent = [{"ts": r.ts.isoformat() + "Z", "path": r.path, "ref": r.referrer or "", "country": r.country or "",
               "device": r.device, "browser": r.browser, "os": r.os, "secs": r.seconds,
               "user": names.get(r.user_id, ""), "visitor": r.visitor[:6]} for r in rows[-60:][::-1]]
    live = len({r.visitor for r in rows if r.ts > now - timedelta(minutes=5)})
    return jsonify({
        "days": days, "visitors": len(visitors), "prev_visitors": prev, "views": len(rows),
        "users": len(users), "live": live,
        "avg_secs": round(sum(timed) / len(timed)) if timed else None,
        "bounce": round(100 * bounce / len(per_visit)) if per_visit else None,
        "chart": chart,
        "pages": top(lambda r: _group(r.path)), "referrers": top(lambda r: r.referrer),
        "countries": top(lambda r: r.country), "devices": top(lambda r: r.device),
        "browsers": top(lambda r: r.browser), "oses": top(lambda r: r.os),
        "recent": recent,
    })
