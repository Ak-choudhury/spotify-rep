#!/usr/bin/env python3
"""
Migration: creates video_playlist and video_playlist_track tables,
adds video_thumbnail_path to track table.
Run: python3 migrate_video_playlists.py
"""
import sqlite3, os

DB_PATH = os.path.join(os.path.dirname(__file__), "data", "music.db")

def main():
    conn = sqlite3.connect(DB_PATH)
    cur  = conn.cursor()

    # Add video_thumbnail_path to track
    cur.execute("PRAGMA table_info(track)")
    cols = [row[1] for row in cur.fetchall()]
    if "video_thumbnail_path" not in cols:
        cur.execute("ALTER TABLE track ADD COLUMN video_thumbnail_path TEXT")
        print("✓ video_thumbnail_path added to track")
    else:
        print("✓ video_thumbnail_path already exists")

    # Create video_playlist table
    cur.execute("""
        CREATE TABLE IF NOT EXISTS video_playlist (
            id          INTEGER PRIMARY KEY,
            user_id     INTEGER NOT NULL,
            name        TEXT NOT NULL,
            created     DATETIME DEFAULT CURRENT_TIMESTAMP,
            share_token TEXT UNIQUE
        )
    """)
    print("✓ video_playlist table ready")

    # Create video_playlist_track table
    cur.execute("""
        CREATE TABLE IF NOT EXISTS video_playlist_track (
            id          INTEGER PRIMARY KEY,
            playlist_id INTEGER NOT NULL,
            track_id    INTEGER NOT NULL
        )
    """)
    print("✓ video_playlist_track table ready")

    conn.commit()
    conn.close()
    print("Migration complete.")

if __name__ == "__main__":
    main()
