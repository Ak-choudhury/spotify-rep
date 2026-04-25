import sqlite3, os

DB_PATH = os.path.join(os.path.dirname(__file__), "data", "music.db")

def main():
    conn = sqlite3.connect(DB_PATH)
    cur  = conn.cursor()
    cur.execute("PRAGMA table_info(playlist)")
    cols = [row[1] for row in cur.fetchall()]
    if "share_token" in cols:
        print("✓ share_token column already exists — nothing to do.")
    else:
        # Add without UNIQUE constraint first, then create index separately
        cur.execute("ALTER TABLE playlist ADD COLUMN share_token TEXT")
        cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_playlist_share_token ON playlist(share_token)")
        conn.commit()
        print("✓ share_token column + unique index added.")
    conn.close()

if __name__ == "__main__":
    main()
