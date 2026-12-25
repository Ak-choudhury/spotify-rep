from datetime import datetime

from app.extensions import db


class PageView(db.Model):
    """One page seen by a real browser (sent by visit.js, so bots that don't run
    JavaScript aren't counted). No cookie: `visitor` is a hash of IP + browser with
    a salt that changes every day, so the same person can't be followed across days."""
    id       = db.Column(db.Integer, primary_key=True)
    ts       = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)
    visitor  = db.Column(db.String(16), nullable=False, index=True)
    user_id  = db.Column(db.Integer, nullable=True)
    path     = db.Column(db.String(200), nullable=False)
    referrer = db.Column(db.String(120), nullable=True)     # host only
    country  = db.Column(db.String(2), nullable=True)
    device   = db.Column(db.String(10), nullable=True)      # mobile / tablet / desktop / app
    browser  = db.Column(db.String(20), nullable=True)
    os       = db.Column(db.String(20), nullable=True)
    seconds  = db.Column(db.Integer, nullable=True)         # time on the page
