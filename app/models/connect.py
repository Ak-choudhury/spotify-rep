"""'Play on another device': each open copy of the site (phone, PC, TV browser, the app)
checks in every few seconds; commands sent from one device wait here for the other."""
from datetime import datetime

from app.extensions import db


class ConnectDevice(db.Model):
    __tablename__ = "connect_device"
    id        = db.Column(db.Integer, primary_key=True)
    user_id   = db.Column(db.Integer, db.ForeignKey("user.id"), index=True, nullable=False)
    device_id = db.Column(db.String(40), nullable=False)
    name      = db.Column(db.String(80), nullable=False)
    kind      = db.Column(db.String(20), default="computer")
    state     = db.Column(db.Text, default="{}")        # what it's playing (JSON)
    last_seen = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    __table_args__ = (db.UniqueConstraint("user_id", "device_id"),)


class ConnectCommand(db.Model):
    __tablename__ = "connect_command"
    id         = db.Column(db.Integer, primary_key=True)
    user_id    = db.Column(db.Integer, index=True, nullable=False)
    target     = db.Column(db.String(40), index=True, nullable=False)
    sender     = db.Column(db.String(80), default="")
    command    = db.Column(db.Text, nullable=False)     # JSON
    created    = db.Column(db.DateTime, default=datetime.utcnow)
