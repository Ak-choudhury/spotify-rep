from app.extensions import db


class ArtistOrder(db.Model):
    __tablename__ = 'artist_order'
    id         = db.Column(db.Integer, primary_key=True)
    artist     = db.Column(db.String(255), unique=True, nullable=False)
    position   = db.Column(db.Integer, default=9999, nullable=False)
    image_path = db.Column(db.String(500), nullable=True)   # custom artist portrait
