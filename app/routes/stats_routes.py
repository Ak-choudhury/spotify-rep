from flask import Blueprint, jsonify, request, url_for
from flask_login import login_required, current_user
from sqlalchemy import func, desc

from app.extensions import db
from app.models import Track
from app.models.listen_event import ListenEvent
from app.models.artist_order import ArtistOrder

stats_bp = Blueprint("stats", __name__)


# ── Record a listen event ──────────────────────────────────────────
@stats_bp.route("/api/listen", methods=["POST"])
@login_required
def record_listen():
    data     = request.get_json(force=True) or {}
    track_id = data.get("track_id")
    if not track_id:
        return jsonify({"error": "track_id required"}), 400
    db.session.add(ListenEvent(user_id=current_user.id, track_id=int(track_id)))
    db.session.commit()
    return jsonify({"ok": True})


# ── Recently listened (current user, last 10 unique tracks) ───────
@stats_bp.route("/api/stats/recent")
@login_required
def recent_listens():
    subq = (
        db.session.query(
            ListenEvent.track_id,
            func.max(ListenEvent.played_at).label("last_played")
        )
        .filter(ListenEvent.user_id == current_user.id)
        .group_by(ListenEvent.track_id)
        .order_by(desc("last_played"))
        .limit(10)
        .subquery()
    )
    rows = (
        db.session.query(Track, subq.c.last_played)
        .join(subq, Track.id == subq.c.track_id)
        .order_by(desc(subq.c.last_played))
        .all()
    )
    return jsonify([
        {
            "id":       t.id,
            "name":     t.name,
            "artist":   t.artist or "",
            "audioUrl": url_for("stream.stream",     track_id=t.id),
            "thumbUrl": url_for("stream.thumbnail",  track_id=t.id),
        }
        for t, _ in rows
    ])


# ── Top tracks (current user, top 10 by play count) ───────────────
@stats_bp.route("/api/stats/top")
@login_required
def top_listens():
    rows = (
        db.session.query(Track, func.count(ListenEvent.id).label("cnt"))
        .join(ListenEvent, Track.id == ListenEvent.track_id)
        .filter(ListenEvent.user_id == current_user.id)
        .group_by(Track.id)
        .order_by(desc("cnt"))
        .limit(10)
        .all()
    )
    return jsonify([
        {
            "id":       t.id,
            "name":     t.name,
            "artist":   t.artist or "",
            "audioUrl": url_for("stream.stream",     track_id=t.id),
            "thumbUrl": url_for("stream.thumbnail",  track_id=t.id),
            "count":    cnt,
        }
        for t, cnt in rows
    ])


# ── Popular globally (all users, top 10 by play count) ────────────
@stats_bp.route("/api/stats/popular")
@login_required
def popular_tracks():
    rows = (
        db.session.query(Track, func.count(ListenEvent.id).label("cnt"))
        .join(ListenEvent, Track.id == ListenEvent.track_id)
        .group_by(Track.id)
        .order_by(desc("cnt"))
        .limit(10)
        .all()
    )
    return jsonify([
        {
            "id":       t.id,
            "name":     t.name,
            "artist":   t.artist or "",
            "audioUrl": url_for("stream.stream",     track_id=t.id),
            "thumbUrl": url_for("stream.thumbnail",  track_id=t.id),
            "count":    cnt,
        }
        for t, cnt in rows
    ])


# ── Artists list (distinct artists, ordered by ArtistOrder) ───────
@stats_bp.route("/api/artists")
@login_required
def get_artists():
    rows = (
        db.session.query(
            Track.artist,
            func.count(Track.id).label("cnt"),
            ArtistOrder.position,
            ArtistOrder.image_path
        )
        .outerjoin(ArtistOrder, Track.artist == ArtistOrder.artist)
        .filter(Track.artist.isnot(None), Track.artist != "")
        .group_by(Track.artist)
        .order_by(db.case((ArtistOrder.position.isnot(None), ArtistOrder.position), else_=9999), Track.artist)
        .all()
    )
    result = []
    for artist, cnt, pos, img_path in rows:
        t = Track.query.filter_by(artist=artist).first()
        result.append({
            "artist":    artist,
            "count":     cnt,
            "position":  pos if pos is not None else 9999,
            "thumbUrl":  url_for("stream.thumbnail", track_id=t.id) if t else "",
            "imageUrl":  img_path or "",   # custom artist portrait (overrides thumbUrl in UI)
        })
    return jsonify(result)


# ── Save artist sort order ─────────────────────────────────────────
@stats_bp.route("/api/artists/order", methods=["POST"])
@login_required
def update_artist_order():
    items = request.get_json(force=True) or []
    for item in items:
        artist = (item.get("artist") or "").strip()
        pos    = int(item.get("position", 9999))
        if not artist:
            continue
        row = ArtistOrder.query.filter_by(artist=artist).first()
        if row:
            row.position = pos
        else:
            db.session.add(ArtistOrder(artist=artist, position=pos))
    db.session.commit()
    return jsonify({"ok": True})
