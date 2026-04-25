import os
import fcntl
from app.extensions import db
from app.models import Track, PlaylistTrack
from app.utils.thumbnail import extract_thumbnail
from app.config import Config

def get_mp3_artist(file_path):
    try:
        from mutagen.id3 import ID3, TPE1, TPE2
        tags = ID3(file_path)
        for tag in [TPE1, TPE2]:
            val = tags.get(tag.__name__)
            if val:
                return str(val).strip()
    except Exception:
        pass
    return "Unknown"

class MusicService:
    """
    Handles music scanning and database population.
    """
    @staticmethod
    def scan_music_library() -> None:
        lock_path = "/tmp/music_scan.lock"
        try:
            lock_file = open(lock_path, "w")
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        try:
            db.create_all()
            if not os.path.exists(Config.music_path):
                print("Music folder not found:", Config.music_path)
                return

            # ── Add new tracks ──────────────────────────────────────
            for filename in os.listdir(Config.music_path):
                if not filename.lower().endswith(".mp3"):
                    continue
                file_path = os.path.join(Config.music_path, filename)
                if Track.query.filter_by(file_path=file_path).first():
                    continue
                track_name = os.path.splitext(filename)[0]
                thumbnail  = extract_thumbnail(file_path, Config.thumbnail_path)
                db.session.add(Track(
                    name           = track_name,
                    artist         = "Unknown",
                    file_path      = file_path,
                    thumbnail_path = thumbnail
                ))

            # ── Remove deleted tracks ───────────────────────────────
            for track in Track.query.all():
                if not os.path.exists(track.file_path):
                    # Remove from playlists first
                    PlaylistTrack.query.filter_by(track_id=track.id).delete()
                    db.session.delete(track)
                    print(f"Removed deleted track: {track.name}")

            db.session.commit()
            print("Music scan complete.")
        except Exception as e:
            db.session.rollback()
            print("Music scan error:", e)
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)
            lock_file.close()
