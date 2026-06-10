#!/usr/bin/env python3
"""
Migration: creates listen_event and artist_order tables.
Safe to run multiple times — uses IF NOT EXISTS.
Run once: python3 migrate_listen_tracking.py
"""
import sqlite3
import os

DB_PATH = os.path.join(os.path.dirname(__file__), "data", "music.db")


def main():
    conn = sqlite3.connect(DB_PATH)
    cur  = conn.cursor()

    # ── listen_event ─────────────────────────────────────────────
    cur.execute("""
        CREATE TABLE IF NOT EXISTS listen_event (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id   INTEGER NOT NULL,
            track_id  INTEGER NOT NULL,
            played_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS ix_le_user  ON listen_event(user_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS ix_le_track ON listen_event(track_id)")
    print("✓ listen_event table ready")

    # ── artist_order ──────────────────────────────────────────────
    cur.execute("""
        CREATE TABLE IF NOT EXISTS artist_order (
            id       INTEGER PRIMARY KEY AUTOINCREMENT,
            artist   TEXT NOT NULL UNIQUE,
            position INTEGER NOT NULL DEFAULT 9999
        )
    """)
    print("✓ artist_order table ready")

    conn.commit()
    conn.close()
    print("Migration complete.")


if __name__ == "__main__":
    main()
