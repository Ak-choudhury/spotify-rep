from app.extensions import db
from datetime import datetime


class ListenEvent(db.Model):
    __tablename__ = 'listen_event'
    id        = db.Column(db.Integer, primary_key=True)
    user_id   = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    track_id  = db.Column(db.Integer, db.ForeignKey('track.id'), nullable=False, index=True)
    played_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
