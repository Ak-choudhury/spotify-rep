import secrets

from app.extensions import db

# Short public id for share links (/t/<id>): 5 characters, at least one letter and one
# digit, no look-alikes (0/o, 1/l/i) so it can be read out or typed by hand.
SHARE_ALPHABET = "23456789abcdefghjkmnpqrstuvwxyz"
SHARE_LEN = 5


def new_share_id():
    while True:
        s = "".join(secrets.choice(SHARE_ALPHABET) for _ in range(SHARE_LEN))
        if any(c.isdigit() for c in s) and any(c.isalpha() for c in s):
            return s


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

    # Read-along: which surah(s) this recording contains, e.g. "67" or "56,67".
    # Filled automatically from the track name (see app/services/quran_service.py);
    # an admin can correct it. NULL = not detected yet, "" = not a single surah.
    surahs         = db.Column(db.String(200), nullable=True)
    # Optional exact ayah start times (JSON list of [surah, ayah, seconds]).
    # Without it the reader estimates position from the length of each ayah.
    ayah_timings   = db.Column(db.Text, nullable=True)
    # Where ayah_timings came from: "auto" (aligner), "admin" (taps), "auto-failed"
    timings_source = db.Column(db.String(20), nullable=True)
    # Per-word start times from the aligner: JSON {"surah:ayah": [seconds or null, ...]}
    word_timings   = db.Column(db.Text, nullable=True)
    # Public id used in share links, e.g. https://site/t/k7m2q
    share_id       = db.Column(db.String(SHARE_LEN), unique=True, index=True, nullable=True)


def assign_share_ids():
    """Give every track without one a unique share id. Safe to call repeatedly."""
    missing = Track.query.filter(Track.share_id.is_(None)).all()
    if not missing:
        return 0
    used = {r[0] for r in db.session.query(Track.share_id).filter(Track.share_id.isnot(None))}
    for t in missing:
        s = new_share_id()
        while s in used:
            s = new_share_id()
        used.add(s)
        t.share_id = s
    db.session.commit()
    return len(missing)
