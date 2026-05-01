from datetime import datetime
from app.extensions import db


class VideoPlaylist(db.Model):
    """User-owned video playlist."""
    id          = db.Column(db.Integer, primary_key=True)
    user_id     = db.Column(db.Integer, nullable=False)
    name        = db.Column(db.String(150), nullable=False)
    created     = db.Column(db.DateTime, default=datetime.utcnow)
    share_token = db.Column(db.String(32), unique=True, nullable=True)


class VideoPlaylistTrack(db.Model):
    """Association between video playlists and tracks."""
    id          = db.Column(db.Integer, primary_key=True)
    playlist_id = db.Column(db.Integer, nullable=False)
    track_id    = db.Column(db.Integer, nullable=False)
