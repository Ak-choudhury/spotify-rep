#!/usr/bin/env python3
"""
Migration: adds is_admin column to user table, sets akchoudhury2@hotmail.com as admin.
Safe to run multiple times.
Run: python3 migrate_admin.py
"""
import sqlite3
import os

DB_PATH = os.path.join(os.path.dirname(__file__), "data", "music.db")
ADMIN_EMAIL = "akchoudhury2@hotmail.com"


def main():
    conn = sqlite3.connect(DB_PATH)
    cur  = conn.cursor()

    # Add is_admin column if missing
    cur.execute("PRAGMA table_info(user)")
    cols = [r[1] for r in cur.fetchall()]
    if "is_admin" not in cols:
        cur.execute("ALTER TABLE user ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0")
        print("✓ is_admin column added to user")
    else:
        print("✓ is_admin column already exists")

    # Grant admin to the specified email
    cur.execute("UPDATE user SET is_admin = 1 WHERE email = ?", (ADMIN_EMAIL,))
    if cur.rowcount:
        print(f"✓ {ADMIN_EMAIL} granted admin")
    else:
        print(f"  Note: {ADMIN_EMAIL} not found in DB yet — will be granted admin on next login (or re-run after registering)")

    conn.commit()
    conn.close()
    print("Migration complete.")


if __name__ == "__main__":
    main()
