"""Project history - Repository pattern for Shorts Maker.

Backend-patterns skill (ECC, learned 2026-12-09):
- Repository pattern: data access in one place, business logic
  in service modules (hooks, transcribe, export) stays separate.
- Select only needed columns, never SELECT *.
- One query per list call, no N+1 loop.
- Cache-aside: transcript JSON already cached on disk in
  storage/cache/ and is read before any re-transcription.

SQLite, local only. No server, no Redis, no paid service.
"""

import json
import sqlite3
from pathlib import Path


class HistoryRepository:
    def __init__(self, db_path="storage/history.db"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS projects ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "title TEXT, source_path TEXT, created_at TEXT, "
                "clips_json TEXT)"
            )

    def save_project(self, title, source_path, created_at, clips):
        with sqlite3.connect(self.db_path) as conn:
            cur = conn.execute(
                "INSERT INTO projects (title, source_path, created_at,"
                " clips_json) VALUES (?, ?, ?, ?)",
                (title, source_path, created_at, json.dumps(clips)),
            )
            return cur.lastrowid

    def list_projects(self, limit=20):
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT id, title, source_path, created_at"
                " FROM projects ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(row) for row in rows]

    def get_project(self, project_id):
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT id, title, source_path, created_at, clips_json"
                " FROM projects WHERE id = ?",
                (project_id,),
            ).fetchone()
            if row is None:
                return None
            data = dict(row)
            data["clips"] = json.loads(data.pop("clips_json") or "[]")
            return data
