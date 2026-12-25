"""Play on another device (like Spotify Connect, for your own phones, computers and TVs).

Each signed-in copy of the site posts a heartbeat every few seconds with what it's playing
and picks up any commands sent to it. Nothing leaves your server."""
import json
from datetime import datetime, timedelta

from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required

from app.extensions import db
from app.models import Track
from app.models.connect import ConnectCommand, ConnectDevice

connect_bp = Blueprint("connect", __name__)

ONLINE = timedelta(seconds=20)       # a device counts as online if seen this recently
COMMANDS = {"play", "pause", "resume", "next", "prev", "seek", "stop"}


def _clean_state(s):
    s = s if isinstance(s, dict) else {}
    out = {}
    for k in ("track_id", "position", "duration", "playing", "volume"):
        v = s.get(k)
        if isinstance(v, (int, float, bool)) or v is None:
            out[k] = v
    for k in ("title", "artist", "thumb"):
        if isinstance(s.get(k), str):
            out[k] = s[k][:200]
    return out


@connect_bp.route("/api/connect/heartbeat", methods=["POST"])
@login_required
def heartbeat():
    d = request.get_json(silent=True) or {}
    dev_id = str(d.get("device_id") or "")[:40]
    if len(dev_id) < 8:
        return jsonify({"error": "device_id"}), 400
    try:
        return _heartbeat(d, dev_id)
    except Exception:
        db.session.rollback()          # busy database: try again on the next check-in
        return jsonify({"commands": []})


def _heartbeat(d, dev_id):
    now = datetime.utcnow()
    with db.session.no_autoflush:
        dev = ConnectDevice.query.filter_by(user_id=current_user.id, device_id=dev_id).first()
        cmds = ConnectCommand.query.filter_by(user_id=current_user.id, target=dev_id) \
            .order_by(ConnectCommand.id).all()
    name = (str(d.get("name") or "Device").strip() or "Device")[:80]
    kind = str(d.get("kind") or "computer")[:20]
    state = json.dumps(_clean_state(d.get("state")))
    # only write when something changed, or every 10 s to show it's still online
    if dev and not cmds and dev.name == name and dev.kind == kind and dev.state == state \
            and now - dev.last_seen < timedelta(seconds=10):
        return jsonify({"commands": []})
    if not dev:
        dev = ConnectDevice(user_id=current_user.id, device_id=dev_id, name="Device")
        db.session.add(dev)
    dev.name, dev.kind, dev.state, dev.last_seen = name, kind, state, now
    fresh = [c for c in cmds if datetime.utcnow() - c.created < timedelta(seconds=60)]
    out = []
    for c in fresh:
        try:
            out.append({**json.loads(c.command), "from": c.sender})
        except ValueError:
            pass
    for c in cmds:
        db.session.delete(c)
    db.session.commit()
    return jsonify({"commands": out})


@connect_bp.route("/api/connect/devices")
@login_required
def devices():
    me = request.args.get("me", "")
    cutoff = datetime.utcnow() - ONLINE
    rows = ConnectDevice.query.filter(ConnectDevice.user_id == current_user.id,
                                      ConnectDevice.last_seen >= cutoff) \
        .order_by(ConnectDevice.last_seen.desc()).all()
    out = []
    for r in rows:
        try:
            st = json.loads(r.state or "{}")
        except ValueError:
            st = {}
        out.append({"id": r.device_id, "name": r.name, "kind": r.kind, "me": r.device_id == me, "state": st})
    return jsonify({"devices": out})


@connect_bp.route("/api/connect/command", methods=["POST"])
@login_required
def command():
    d = request.get_json(silent=True) or {}
    target = str(d.get("target") or "")[:40]
    cmd = str(d.get("cmd") or "")
    if cmd not in COMMANDS:
        return jsonify({"error": "unknown command"}), 400
    dev = ConnectDevice.query.filter_by(user_id=current_user.id, device_id=target).first()
    if not dev or datetime.utcnow() - dev.last_seen > ONLINE:
        return jsonify({"error": "That device isn't online"}), 404
    payload = {"cmd": cmd}
    if cmd == "play":
        t = Track.query.get(int(d.get("track_id") or 0))
        if not t:
            return jsonify({"error": "track"}), 404
        payload.update(track_id=t.id, position=float(d.get("position") or 0),
                       queue=[int(x) for x in (d.get("queue") or [])[:200] if str(x).isdigit()],
                       index=int(d.get("index") or 0))
    if cmd == "seek":
        payload["position"] = float(d.get("position") or 0)
    db.session.add(ConnectCommand(user_id=current_user.id, target=target,
                                  sender=str(d.get("sender") or "")[:80], command=json.dumps(payload)))
    db.session.commit()
    return jsonify({"ok": True})


@connect_bp.route("/api/connect/tracks")
@login_required
def tracks():
    """Details for a queue sent from another device."""
    ids = [int(x) for x in request.args.get("ids", "").split(",") if x.isdigit()][:200]
    found = {t.id: t for t in Track.query.filter(Track.id.in_(ids)).all()} if ids else {}
    from flask import url_for
    out = []
    for i in ids:
        t = found.get(i)
        if t and t.media_type != "video":
            out.append({"id": t.id, "name": t.name, "artist": t.artist or "",
                        "audioUrl": url_for("stream.stream", track_id=t.id),
                        "thumbUrl": url_for("stream.thumbnail", track_id=t.id)})
    return jsonify({"tracks": out})
