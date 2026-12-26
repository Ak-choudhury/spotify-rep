"""TikTok: the clip bank, sending clips to TikTok, and stats for posted ones.

Needs a TikTok developer app (developers.tiktok.com) with Login Kit and the Content
Posting API, and in .env: TIKTOK_CLIENT_KEY, TIKTOK_CLIENT_SECRET. Redirect URI to
register: <SITE_URL>/admin/tiktok/callback. See docs/TIKTOK.md.
"""
import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from flask import Blueprint, abort, current_app, jsonify, redirect, request, send_file, session

from app.extensions import db
from app.models.site_setting import SiteSetting
from app.models.tiktok_clip import TikTokClip
from app.routes.admin_routes import admin_required

tiktok_bp = Blueprint("tiktok", __name__)

API = os.environ.get("TIKTOK_API", "https://open.tiktokapis.com")   # override only for testing
SCOPES = "user.info.basic,video.upload,video.publish,video.list"
VIDEO_FIELDS = "id,title,create_time,share_url,cover_image_url,view_count,like_count,comment_count,share_count,duration"


def _dir():
    return os.path.join(current_app.config.get("DATA_PATH") or os.environ.get("DATA_PATH", "data"), "tiktok")


def _site():
    return (os.environ.get("SITE_URL") or request.host_url).rstrip("/")


def _redirect_uri():
    return _site() + "/admin/tiktok/callback"


def _keys():
    return os.environ.get("TIKTOK_CLIENT_KEY", ""), os.environ.get("TIKTOK_CLIENT_SECRET", "")


# ── TikTok API ──────────────────────────────────────────────────────────
class TikTokError(Exception):
    pass


def _call(method, url, token=None, body=None, form=None, headers=None, raw=None):
    h = dict(headers or {})
    data = None
    if token:
        h["Authorization"] = "Bearer " + token
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        h["Content-Type"] = "application/x-www-form-urlencoded"
    elif body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json; charset=UTF-8"
    elif raw is not None:
        data = raw
    req = urllib.request.Request(url if url.startswith("http") else API + url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            text = r.read().decode() or "{}"
    except urllib.error.HTTPError as e:
        text = e.read().decode(errors="replace") or "{}"
    try:
        out = json.loads(text)
    except ValueError:
        out = {}
    err = out.get("error")
    if isinstance(err, dict) and err.get("code") not in (None, "ok"):
        raise TikTokError(f"{err.get('code')}: {err.get('message', '')}".strip())
    if isinstance(err, str) and err:                    # the OAuth endpoints answer like this
        raise TikTokError(f"{err}: {out.get('error_description', '')}")
    return out


def _account():
    try:
        return json.loads(SiteSetting.get("tiktok_account") or "{}")
    except ValueError:
        return {}


def _save_account(a):
    row = db.session.get(SiteSetting, "tiktok_account")
    if row is None:
        row = SiteSetting(key="tiktok_account")
        db.session.add(row)
    row.value = json.dumps(a)
    db.session.commit()


def _token():
    """A valid access token, refreshed when it is about to run out."""
    a = _account()
    if not a.get("access_token"):
        raise TikTokError("TikTok account not connected")
    if a.get("expires_at", 0) < time.time() + 300:
        key, secret = _keys()
        out = _call("POST", "/v2/oauth/token/", form={"client_key": key, "client_secret": secret,
                                                       "grant_type": "refresh_token",
                                                       "refresh_token": a["refresh_token"]})
        a.update(access_token=out["access_token"], refresh_token=out.get("refresh_token", a["refresh_token"]),
                 expires_at=time.time() + int(out.get("expires_in", 86400)))
        _save_account(a)
    return a["access_token"]


# ── connecting the account ──────────────────────────────────────────────
@tiktok_bp.route("/admin/tiktok/connect")
@admin_required
def connect():
    key, _ = _keys()
    if not key:
        return "Add TIKTOK_CLIENT_KEY and TIKTOK_CLIENT_SECRET to .env first (see docs/TIKTOK.md).", 400
    session["tiktok_state"] = secrets.token_urlsafe(24)
    return redirect("https://www.tiktok.com/v2/auth/authorize/?" + urllib.parse.urlencode({
        "client_key": key, "scope": SCOPES, "response_type": "code",
        "redirect_uri": _redirect_uri(), "state": session["tiktok_state"]}))


@tiktok_bp.route("/admin/tiktok/callback")
@admin_required
def callback():
    if not request.args.get("state") or request.args.get("state") != session.pop("tiktok_state", None):
        return "Sign-in check failed — try connecting again.", 400
    if request.args.get("error"):
        return redirect("/admin?tab=tiktok&tt=" + urllib.parse.quote(request.args.get("error_description") or "cancelled"))
    key, secret = _keys()
    try:
        out = _call("POST", "/v2/oauth/token/", form={"client_key": key, "client_secret": secret,
                                                       "code": request.args.get("code", ""),
                                                       "grant_type": "authorization_code",
                                                       "redirect_uri": _redirect_uri()})
        a = {"access_token": out["access_token"], "refresh_token": out["refresh_token"],
             "expires_at": time.time() + int(out.get("expires_in", 86400)), "open_id": out.get("open_id"),
             "scope": out.get("scope", "")}
        _save_account(a)
        info = _call("GET", "/v2/user/info/?fields=open_id,display_name,avatar_url", token=a["access_token"])
        u = info.get("data", {}).get("user", {})
        a.update(name=u.get("display_name"), avatar=u.get("avatar_url"))
        _save_account(a)
    except (TikTokError, KeyError) as e:
        return redirect("/admin?tab=tiktok&tt=" + urllib.parse.quote(str(e)))
    return redirect("/admin?tab=tiktok&tt=connected")


@tiktok_bp.route("/api/admin/tiktok/account")
@admin_required
def account():
    key, _ = _keys()
    a = _account()
    out = {"configured": bool(key), "connected": bool(a.get("access_token")), "name": a.get("name"),
           "avatar": a.get("avatar"), "redirect_uri": _redirect_uri(), "scope": a.get("scope", ""),
           "audited": SiteSetting.get("tiktok_audited") == "1",
           "auto_per_day": int(SiteSetting.get("tiktok_auto") or 0),
           "making": os.path.exists(os.path.join(_dir(), ".making")),
           "scenery": len([f for f in os.listdir(os.path.join(_dir(), "scenery"))]) if os.path.isdir(os.path.join(_dir(), "scenery")) else 0,
           "pexels": bool(os.environ.get("PIXABAY_API_KEY") or os.environ.get("PEXELS_API_KEY"))}
    if out["connected"] and request.args.get("creator"):
        try:                                            # needed before every direct post
            c = _call("POST", "/v2/post/publish/creator_info/query/", token=_token(), body={})
            out["creator"] = c.get("data", {})
        except TikTokError as e:
            out["creator_error"] = str(e)
    return jsonify(out)


@tiktok_bp.route("/api/admin/tiktok/disconnect", methods=["POST"])
@admin_required
def disconnect():
    a = _account()
    key, secret = _keys()
    if a.get("access_token"):
        try:
            _call("POST", "/v2/oauth/revoke/", form={"client_key": key, "client_secret": secret, "token": a["access_token"]})
        except TikTokError:
            pass
    _save_account({})
    return jsonify({"ok": True})


@tiktok_bp.route("/api/admin/tiktok/settings", methods=["POST"])
@admin_required
def settings():
    d = request.get_json(silent=True) or {}
    for k, key in (("auto_per_day", "tiktok_auto"), ("audited", "tiktok_audited")):
        if k in d:
            row = db.session.get(SiteSetting, key) or SiteSetting(key=key)
            row.value = str(int(d[k])) if k == "auto_per_day" else ("1" if d[k] else "0")
            db.session.add(row)
    db.session.commit()
    return jsonify({"ok": True})


# ── the bank ────────────────────────────────────────────────────────────
def _clip_json(c):
    try:
        stats = json.loads(c.stats) if c.stats else None
    except ValueError:
        stats = None
    return {"id": c.id, "created": c.created_at.isoformat() + "Z", "track_id": c.track_id, "surah": c.surah,
            "ayah_from": c.ayah_from, "ayah_to": c.ayah_to, "reciter": c.reciter, "style": c.style,
            "duration": c.duration, "caption": c.caption or "", "status": c.status,
            "video": f"/admin/tiktok/clip/{c.id}.mp4", "thumb": f"/admin/tiktok/clip/{c.id}.jpg" if c.thumb else None,
            "sent_at": c.sent_at.isoformat() + "Z" if c.sent_at else None,
            "posted_at": c.posted_at.isoformat() + "Z" if c.posted_at else None,
            "tiktok_url": c.tiktok_url, "stats": stats,
            "stats_at": c.stats_at.isoformat() + "Z" if c.stats_at else None, "note": c.note}


@tiktok_bp.route("/api/admin/tiktok/clips")
@admin_required
def clips():
    st = request.args.get("status", "bank")
    q = TikTokClip.query.filter(TikTokClip.status.in_(st.split(",")))
    q = q.order_by(TikTokClip.posted_at.desc() if st == "posted" else TikTokClip.id.desc())
    counts = dict(db.session.query(TikTokClip.status, db.func.count(TikTokClip.id)).group_by(TikTokClip.status).all())
    return jsonify({"clips": [_clip_json(c) for c in q.limit(200).all()], "counts": counts})


@tiktok_bp.route("/admin/tiktok/clip/<int:cid>.<ext>")
@admin_required
def clip_file(cid, ext):
    c = TikTokClip.query.get_or_404(cid)
    name = c.file if ext == "mp4" else c.thumb if ext == "jpg" else None
    path = os.path.join(_dir(), "clips", name or "")
    if not name or not os.path.exists(path):
        abort(404)
    return send_file(path, mimetype="video/mp4" if ext == "mp4" else "image/jpeg", conditional=True,
                     download_name=f"{c.surah}-{c.ayah_from}-{c.ayah_to}-{re.sub(r'[^A-Za-z0-9]+', '-', c.reciter or 'clip')}.{ext}"
                     if request.args.get("dl") else None, as_attachment=bool(request.args.get("dl")))


@tiktok_bp.route("/api/admin/tiktok/clip/<int:cid>", methods=["PATCH", "DELETE"])
@admin_required
def clip_edit(cid):
    c = TikTokClip.query.get_or_404(cid)
    if request.method == "DELETE":
        for name in (c.file, c.thumb):
            try:
                os.remove(os.path.join(_dir(), "clips", name))
            except (OSError, TypeError):
                pass
        c.status = "rejected"                           # kept so the same ayat aren't made again
        db.session.commit()
        return jsonify({"ok": True})
    d = request.get_json(silent=True) or {}
    if "caption" in d:
        c.caption = str(d["caption"])[:2200]
    if d.get("status") in ("bank", "sent", "posted"):
        c.status = d["status"]
        if d["status"] == "posted" and not c.posted_at:
            c.posted_at = datetime.utcnow()
    db.session.commit()
    return jsonify(_clip_json(c))


@tiktok_bp.route("/api/admin/tiktok/make", methods=["POST"])
@admin_required
def make():
    d = request.get_json(silent=True) or {}
    if os.path.exists(os.path.join(_dir(), ".making")):
        return jsonify({"error": "Clips are already being made"}), 409
    _start_maker(int(d.get("count") or 3), d.get("style") or "any", d.get("reciter"), bool(d.get("pexels")))
    return jsonify({"ok": True})


def _start_maker(count, style, reciter=None, pexels=False):
    os.makedirs(_dir(), exist_ok=True)
    cmd = [sys.executable, "-m", "tools.tiktok.make_clips", "--count", str(max(1, min(count, 20))),
           "--style", style if style in ("reciter", "scenery", "any") else "any"]
    if reciter:
        cmd += ["--reciter", str(reciter)[:80]]
    if pexels:
        cmd += ["--get-scenery"]
    log = open(os.path.join(_dir(), "make.log"), "a")
    log.write(f"\n== {datetime.now():%Y-%m-%d %H:%M} {' '.join(cmd[3:])}\n"); log.flush()
    subprocess.Popen(cmd, cwd=os.path.abspath(os.path.join(current_app.root_path, "..")),
                     stdout=log, stderr=subprocess.STDOUT, start_new_session=True)


@tiktok_bp.route("/api/admin/tiktok/log")
@admin_required
def make_log():
    try:
        with open(os.path.join(_dir(), "make.log"), encoding="utf-8", errors="replace") as f:
            return jsonify({"log": f.read()[-4000:], "making": os.path.exists(os.path.join(_dir(), ".making"))})
    except OSError:
        return jsonify({"log": "", "making": False})


# ── sending to TikTok ───────────────────────────────────────────────────
@tiktok_bp.route("/api/admin/tiktok/clip/<int:cid>/send", methods=["POST"])
@admin_required
def send(cid):
    """mode "inbox": the clip lands in your TikTok inbox as a draft — open TikTok, paste the
    caption and post. mode "direct": posts straight away (public only once your TikTok app
    has passed TikTok's review; before that TikTok makes it private)."""
    c = TikTokClip.query.get_or_404(cid)
    d = request.get_json(silent=True) or {}
    mode = d.get("mode", "inbox")
    path = os.path.join(_dir(), "clips", c.file)
    if not os.path.exists(path):
        return jsonify({"error": "clip file missing"}), 404
    size = os.path.getsize(path)
    if size > 64 * 1024 * 1024:
        return jsonify({"error": "clip too large for a single upload"}), 400
    source = {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": size, "total_chunk_count": 1}
    try:
        token = _token()
        if mode == "direct":
            privacy = d.get("privacy")
            if not privacy:
                return jsonify({"error": "choose who can see it"}), 400
            if not d.get("consent"):
                return jsonify({"error": "agree to TikTok's Music Usage Confirmation first"}), 400
            body = {"post_info": {"title": (d.get("caption") or c.caption or "")[:2200], "privacy_level": privacy,
                                  "disable_comment": not d.get("allow_comment"), "disable_duet": not d.get("allow_duet"),
                                  "disable_stitch": not d.get("allow_stitch"),
                                  "video_cover_timestamp_ms": 1500},
                    "source_info": source}
            out = _call("POST", "/v2/post/publish/video/init/", token=token, body=body)
        else:
            out = _call("POST", "/v2/post/publish/inbox/video/init/", token=token, body={"source_info": source})
        data = out.get("data", {})
        with open(path, "rb") as f:
            _call("PUT", data["upload_url"], raw=f.read(),
                  headers={"Content-Type": "video/mp4", "Content-Length": str(size),
                           "Content-Range": f"bytes 0-{size - 1}/{size}"})
    except (TikTokError, KeyError) as e:
        c.note = f"Send failed: {e}"[:300]
        db.session.commit()
        return jsonify({"error": str(e)}), 502
    c.publish_id = data.get("publish_id")
    c.status, c.sent_at, c.note = "sent", datetime.utcnow(), ("Posting…" if mode == "direct" else
                                                               "In your TikTok inbox — open TikTok, paste the caption and post")
    if d.get("caption"):
        c.caption = d["caption"][:2200]
    db.session.commit()
    return jsonify(_clip_json(c))


def _check_sent(c, token, recent_videos):
    """Has a sent clip been posted? Uses the publish status, then your latest TikTok videos."""
    if c.publish_id:
        try:
            st = _call("POST", "/v2/post/publish/status/fetch/", token=token, body={"publish_id": c.publish_id}).get("data", {})
            ids = st.get("publicaly_available_post_id") or st.get("publicly_available_post_id") or []
            if st.get("status") == "FAILED":
                c.note = f"TikTok: {st.get('fail_reason') or 'failed'}"
            if ids:
                c.tiktok_id = str(ids[0])
        except TikTokError:
            pass
    if not c.tiktok_id and recent_videos:
        ref = f"{c.surah}:{c.ayah_from}"
        sent = (c.sent_at or c.created_at).timestamp() - 60
        taken = {x.tiktok_id for x in TikTokClip.query.filter(TikTokClip.tiktok_id.isnot(None)).all()}
        match = [v for v in recent_videos if v.get("create_time", 0) >= sent and v["id"] not in taken
                 and ref in (v.get("title") or "")]
        if match:
            c.tiktok_id = match[-1]["id"]
    if c.tiktok_id:
        c.status = "posted"
        c.posted_at = c.posted_at or datetime.utcnow()
        c.note = None


def _refresh(force=False):
    token = _token()
    sent = TikTokClip.query.filter_by(status="sent").all()
    vids = []
    if sent:
        try:
            vids = _call("POST", f"/v2/video/list/?fields={VIDEO_FIELDS}", token=token,
                         body={"max_count": 20}).get("data", {}).get("videos", [])
        except TikTokError:
            pass
        for c in sent:
            _check_sent(c, token, vids)
    posted = [c for c in TikTokClip.query.filter_by(status="posted").all() if c.tiktok_id and
              (force or not c.stats_at or c.stats_at < datetime.utcnow() - timedelta(minutes=30))]
    for i in range(0, len(posted), 20):
        batch = posted[i:i + 20]
        try:
            got = _call("POST", f"/v2/video/query/?fields={VIDEO_FIELDS}", token=token,
                        body={"filters": {"video_ids": [c.tiktok_id for c in batch]}}).get("data", {}).get("videos", [])
        except TikTokError:
            continue
        by = {v["id"]: v for v in got}
        for c in batch:
            v = by.get(c.tiktok_id)
            if v:
                c.stats = json.dumps({k: v.get(k) for k in ("view_count", "like_count", "comment_count", "share_count")})
                c.tiktok_url = v.get("share_url") or c.tiktok_url
                c.stats_at = datetime.utcnow()
    db.session.commit()


@tiktok_bp.route("/api/admin/tiktok/refresh", methods=["POST"])
@admin_required
def refresh():
    try:
        _refresh(force=bool((request.get_json(silent=True) or {}).get("force")))
    except TikTokError as e:
        return jsonify({"error": str(e)}), 502
    return jsonify({"ok": True})


@tiktok_bp.route("/api/admin/tiktok/clip/<int:cid>/link", methods=["POST"])
@admin_required
def link(cid):
    """Link a clip to the TikTok video you posted, by pasting its link."""
    c = TikTokClip.query.get_or_404(cid)
    url = str((request.get_json(silent=True) or {}).get("url") or "")
    m = re.search(r"/video/(\d{8,})", url) or re.fullmatch(r"\s*(\d{8,})\s*", url)
    if not m:
        return jsonify({"error": "Paste the video's link (…tiktok.com/@you/video/123…)"}), 400
    c.tiktok_id, c.tiktok_url = m.group(1), url.strip() if url.startswith("http") else None
    c.status, c.posted_at, c.note = "posted", c.posted_at or datetime.utcnow(), None
    db.session.commit()
    try:
        _refresh(force=True)
    except TikTokError:
        pass
    return jsonify(_clip_json(c))


# ── daily clips ─────────────────────────────────────────────────────────
def auto_make(app):
    """Called hourly by the scheduler: make the day's clips once a day if turned on."""
    with app.app_context():
        try:
            n = int(SiteSetting.get("tiktok_auto") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return
        d = _dir()
        os.makedirs(d, exist_ok=True)
        stamp = os.path.join(d, ".auto")
        try:                                            # one worker only: whoever creates the stamp first
            if os.path.exists(stamp) and time.time() - os.path.getmtime(stamp) < 23 * 3600:
                return
            fd = os.open(stamp + ".lock", os.O_CREAT | os.O_EXCL)
            os.close(fd)
        except OSError:
            return
        try:
            open(stamp, "w").write(datetime.now().isoformat())
            if not os.path.exists(os.path.join(d, ".making")):
                _start_maker(n, "any")
        finally:
            os.remove(stamp + ".lock")
        try:
            if _account().get("access_token"):
                _refresh()
        except Exception:
            pass
