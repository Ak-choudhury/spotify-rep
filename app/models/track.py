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
