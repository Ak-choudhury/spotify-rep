import os
import fcntl
from app.extensions import db
from app.models import Track, PlaylistTrack
from app.utils.thumbnail import extract_thumbnail
from app.config import Config

AUDIO_EXTS = {'.mp3', '.m4a', '.aac', '.flac', '.wav', '.ogg'}
VIDEO_EXTS = {'.mp4', '.mov', '.mkv', '.webm', '.avi', '.m4v'}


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


def get_video_artist(file_path):
    """Try to read artist from video metadata, fallback to Unknown."""
    try:
        from mutagen.mp4 import MP4
        tags = MP4(file_path)
        artist = tags.get('\xa9ART', [None])[0]
        if artist:
            return str(artist).strip()
    except Exception:
        pass
    return "Unknown"


def extract_video_thumbnail(video_path, thumb_dir):
    """Extract a thumbnail from a video file using ffmpeg."""
    try:
        import subprocess, hashlib
        os.makedirs(thumb_dir, exist_ok=True)
        h = hashlib.md5(video_path.encode()).hexdigest()
        thumb_path = os.path.join(thumb_dir, f"vid_{h}.jpg")
        if os.path.exists(thumb_path):
            return thumb_path
        result = subprocess.run([
            'ffmpeg', '-i', video_path,
            '-ss', '00:00:01',
            '-vframes', '1',
            '-q:v', '2',
            '-y', thumb_path
        ], capture_output=True, timeout=15)
        if os.path.exists(thumb_path):
            return thumb_path
    except Exception as e:
        print(f"Video thumbnail error: {e}")
    return None


class MusicService:
    """
    Handles music and video scanning and database population.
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

            # ── Scan audio files ─────────────────────────────────────
            if os.path.exists(Config.music_path):
                for filename in os.listdir(Config.music_path):
                    ext = os.path.splitext(filename)[1].lower()
                    if ext not in AUDIO_EXTS:
                        continue
                    file_path = os.path.join(Config.music_path, filename)
                    if Track.query.filter_by(file_path=file_path).first():
                        continue
                    track_name = os.path.splitext(filename)[0]
                    thumbnail  = extract_thumbnail(file_path, Config.thumbnail_path)
                    db.session.add(Track(
                        name       = track_name,
                        artist     = get_mp3_artist(file_path),
                        file_path  = file_path,
                        thumbnail_path = thumbnail,
                        media_type = 'audio'
                    ))
            else:
                print("Music folder not found:", Config.music_path)

            # ── Scan video files ─────────────────────────────────────
            video_path = os.path.join(Config.music_path, 'videos')
            if os.path.exists(video_path):
                for filename in os.listdir(video_path):
                    ext = os.path.splitext(filename)[1].lower()
                    if ext not in VIDEO_EXTS:
                        continue
                    file_path = os.path.join(video_path, filename)
                    if Track.query.filter_by(file_path=file_path).first():
                        continue
                    track_name = os.path.splitext(filename)[0]
                    thumb = extract_video_thumbnail(file_path, Config.thumbnail_path)
                    db.session.add(Track(
                        name       = track_name,
                        artist     = get_video_artist(file_path),
                        file_path  = file_path,
                        thumbnail_path = thumb,
                        media_type = 'video'
                    ))
            else:
                print("Video folder not found (will create):", video_path)
                os.makedirs(video_path, exist_ok=True)

            # ── Remove deleted tracks ────────────────────────────────
            for track in Track.query.all():
                if not os.path.exists(track.file_path):
                    PlaylistTrack.query.filter_by(track_id=track.id).delete()
                    db.session.delete(track)
                    print(f"Removed deleted track: {track.name}")

            db.session.commit()
            from app.models.track import assign_share_ids
            assign_share_ids()
            print("Music scan complete.")

        except Exception as e:
            db.session.rollback()
            print("Music scan error:", e)
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)
            lock_file.close()
