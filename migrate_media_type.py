#!/usr/bin/env python3
"""
Migration: adds media_type column to track table.
Run from project root: python3 migrate_media_type.py
"""
import sqlite3, os

DB_PATH = os.path.join(os.path.dirname(__file__), "data", "music.db")

def main():
    conn = sqlite3.connect(DB_PATH)
    cur  = conn.cursor()
    cur.execute("PRAGMA table_info(track)")
    cols = [row[1] for row in cur.fetchall()]

    if "media_type" in cols:
        print("✓ media_type column already exists")
    else:
        cur.execute("ALTER TABLE track ADD COLUMN media_type TEXT NOT NULL DEFAULT 'audio'")
        conn.commit()
        print("✓ media_type column added, all existing tracks set to 'audio'")

    conn.close()

if __name__ == "__main__":
    main()
