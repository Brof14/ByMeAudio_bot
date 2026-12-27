"""SQLite statistics and manually managed access list."""
from __future__ import annotations

import sqlite3
from pathlib import Path


class StatsRepository:
    """Small persistent store: one row per user, not one row per message."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), timeout=20)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout=20000")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        # Keep SQLite's transient memory and write-ahead log bounded.
        self.conn.execute("PRAGMA cache_size=-8192")
        self.conn.execute("PRAGMA temp_store=MEMORY")
        self.conn.execute("PRAGMA wal_autocheckpoint=500")
        self.conn.execute("PRAGMA journal_size_limit=8388608")

    def initialize(self) -> None:
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                total_conversions INTEGER NOT NULL DEFAULT 0,
                total_voice INTEGER NOT NULL DEFAULT 0,
                total_video INTEGER NOT NULL DEFAULT 0,
                total_audio INTEGER NOT NULL DEFAULT 0,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                last_active TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(users)")}
        migrations = {
            "username": "TEXT",
            "first_name": "TEXT",
            "total_conversions": "INTEGER NOT NULL DEFAULT 0",
            "total_voice": "INTEGER NOT NULL DEFAULT 0",
            "total_video": "INTEGER NOT NULL DEFAULT 0",
            "total_audio": "INTEGER NOT NULL DEFAULT 0",
            "created_at": "TEXT",
            "last_active": "TEXT",
        }
        for name, declaration in migrations.items():
            if name not in columns:
                self.conn.execute(f"ALTER TABLE users ADD COLUMN {name} {declaration}")

        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS access_grants (
                user_id INTEGER PRIMARY KEY,
                granted_by INTEGER NOT NULL,
                granted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS bot_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_users_username_lower ON users(lower(username))"
        )
        self.conn.commit()
        self.conn.execute("PRAGMA optimize")

    def ensure_user(self, user_id: int, username: str | None, first_name: str | None) -> None:
        self.conn.execute("""
            INSERT INTO users (user_id, username, first_name, last_active)
            VALUES (?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(user_id) DO UPDATE SET
                username = excluded.username,
                first_name = excluded.first_name,
                last_active = CURRENT_TIMESTAMP
        """, (user_id, username or "", first_name or ""))
        self.conn.commit()

    def record_conversion(self, user_id: int, username: str | None, first_name: str | None,
                          media_type: str) -> None:
        voice = int(media_type == "voice")
        video = int(media_type in ("video", "video_note"))
        audio = int(media_type == "audio")
        self.conn.execute("""
            INSERT INTO users (
                user_id, username, first_name, total_conversions,
                total_voice, total_video, total_audio, last_active
            ) VALUES (?, ?, ?, 1, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(user_id) DO UPDATE SET
                username = excluded.username,
                first_name = excluded.first_name,
                total_conversions = users.total_conversions + 1,
                total_voice = users.total_voice + excluded.total_voice,
                total_video = users.total_video + excluded.total_video,
                total_audio = users.total_audio + excluded.total_audio,
                last_active = CURRENT_TIMESTAMP
        """, (user_id, username or "", first_name or "", voice, video, audio))
        self.conn.commit()

    def user_stats(self, user_id: int) -> dict:
        row = self.conn.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
        return dict(row) if row else {}

    def global_stats(self) -> dict:
        row = self.conn.execute("""
            SELECT COUNT(*) AS users,
                   COALESCE(SUM(total_conversions), 0) AS total,
                   COALESCE(SUM(total_voice), 0) AS voice,
                   COALESCE(SUM(total_video), 0) AS video,
                   COALESCE(SUM(total_audio), 0) AS audio
            FROM users
        """).fetchone()
        return dict(row)

    def users_by_username(self, username: str) -> list[dict]:
        rows = self.conn.execute("""
            SELECT user_id, username, first_name, last_active
            FROM users
            WHERE lower(username)=lower(?) AND username <> ''
            ORDER BY last_active DESC
            LIMIT 3
        """, (username.lstrip("@"),)).fetchall()
        return [dict(row) for row in rows]

    def grant_access(self, user_id: int, granted_by: int) -> None:
        self.conn.execute("""
            INSERT INTO access_grants (user_id, granted_by)
            VALUES (?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                granted_by=excluded.granted_by,
                granted_at=CURRENT_TIMESTAMP
        """, (user_id, granted_by))
        self.conn.commit()

    def revoke_access(self, user_id: int) -> bool:
        cursor = self.conn.execute("DELETE FROM access_grants WHERE user_id=?", (user_id,))
        self.conn.commit()
        return cursor.rowcount > 0

    def has_access(self, user_id: int) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM access_grants WHERE user_id=?", (user_id,)
        ).fetchone()
        return row is not None

    def access_user_ids(self) -> list[int]:
        return [
            row["user_id"]
            for row in self.conn.execute(
                "SELECT user_id FROM access_grants ORDER BY granted_at"
            )
        ]

    def access_count(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM access_grants").fetchone()[0])

    def access_list(self, limit: int = 25) -> list[dict]:
        rows = self.conn.execute("""
            SELECT u.user_id, u.username, u.first_name, u.total_conversions,
                   a.granted_at
            FROM access_grants AS a
            JOIN users AS u ON u.user_id=a.user_id
            ORDER BY a.granted_at DESC
            LIMIT ?
        """, (limit,)).fetchall()
        return [dict(row) for row in rows]

    def owner_admin_id(self) -> int | None:
        row = self.conn.execute(
            "SELECT value FROM bot_settings WHERE key='owner_admin_id'"
        ).fetchone()
        return int(row["value"]) if row else None

    def bind_owner_admin(self, user_id: int) -> int:
        self.conn.execute("""
            INSERT OR IGNORE INTO bot_settings (key, value)
            VALUES ('owner_admin_id', ?)
        """, (str(user_id),))
        self.conn.commit()
        owner_id = self.owner_admin_id()
        if owner_id is None:
            raise RuntimeError("Could not persist the owner admin ID")
        return owner_id

    def delete_user(self, user_id: int) -> None:
        self.conn.execute("DELETE FROM access_grants WHERE user_id=?", (user_id,))
        self.conn.execute("DELETE FROM users WHERE user_id=?", (user_id,))
        self.conn.commit()

    def close(self) -> None:
        try:
            self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            self.conn.execute("PRAGMA optimize")
        finally:
            self.conn.close()
