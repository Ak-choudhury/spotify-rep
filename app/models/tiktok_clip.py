from datetime import datetime

from app.extensions import db


class TikTokClip(db.Model):
    """A clip made by tools/tiktok/make_clips.py. status: bank → sent (in TikTok, waiting
    to be posted) → posted (stats tracked); or rejected."""
    __tablename__ = "tiktok_clip"
    id         = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    track_id   = db.Column(db.Integer, nullable=False)
    surah      = db.Column(db.Integer, nullable=False)
    ayah_from  = db.Column(db.Integer, nullable=False)
    ayah_to    = db.Column(db.Integer, nullable=False)
    reciter    = db.Column(db.String(150))
    style      = db.Column(db.String(20))
    file       = db.Column(db.String(200), nullable=False)
    thumb      = db.Column(db.String(200))
    duration   = db.Column(db.Float)
    caption    = db.Column(db.Text)
    status     = db.Column(db.String(20), nullable=False, default="bank")
    sent_at    = db.Column(db.DateTime)
    posted_at  = db.Column(db.DateTime)
    publish_id = db.Column(db.String(80))
    tiktok_id  = db.Column(db.String(40))
    tiktok_url = db.Column(db.String(200))
    stats      = db.Column(db.Text)
    stats_at   = db.Column(db.DateTime)
    note       = db.Column(db.String(300))
