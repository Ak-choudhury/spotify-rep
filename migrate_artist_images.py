#!/usr/bin/env python3
"""
Migration: adds image_path to artist_order, creates site_setting table.
Safe to run multiple times.
"""
import sqlite3, os

DB_PATH = os.path.join(os.path.dirname(__file__), "data", "music.db")

DEFAULT_LAYOUT = '[{"id":"artists","label":"Artists","enabled":true},{"id":"recent","label":"Jump Back In","enabled":true},{"id":"top","label":"Your Top Tracks","enabled":true},{"id":"popular","label":"Popular with Everyone","enabled":true}]'


def main():
    conn = sqlite3.connect(DB_PATH)
    cur  = conn.cursor()

    # image_path on artist_order
    cur.execute("PRAGMA table_info(artist_order)")
    cols = [r[1] for r in cur.fetchall()]
    if "image_path" not in cols:
        cur.execute("ALTER TABLE artist_order ADD COLUMN image_path TEXT")
        print("✓ image_path added to artist_order")
    else:
        print("✓ image_path already exists")

    # site_setting table
    cur.execute("""
        CREATE TABLE IF NOT EXISTS site_setting (
            key   TEXT PRIMARY KEY,
            value TEXT
        )
    """)
    print("✓ site_setting table ready")

    # seed default settings if missing
    defaults = {
        "artist_circle_size":    "96",          # px
        "artist_label_position": "bottom",
        "home_layout":           DEFAULT_LAYOUT,
    }
    for k, v in defaults.items():
        cur.execute("INSERT OR IGNORE INTO site_setting(key,value) VALUES(?,?)", (k, v))
    conn.commit()
    conn.close()
    print("Migration complete.")


if __name__ == "__main__":
    main()
