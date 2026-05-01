from app.extensions import db


class Track(db.Model):
    """
    Represents a single audio or video track stored on disk.
    media_type: 'audio' or 'video'
    """
    id             = db.Column(db.Integer, primary_key=True)
    name           = db.Column(db.String(150), nullable=False)
    artist         = db.Column(db.String(150), nullable=False)
    file_path      = db.Column(db.String(300), nullable=False)
    thumbnail_path = db.Column(db.String(300))
    media_type     = db.Column(db.String(10), nullable=False, default='audio')
