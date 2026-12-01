import json
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple


ROOT = Path(__file__).resolve().parent
EXAMPLE_CSV = ROOT / "data" / "example.csv"
SNAPSHOT_TTL = 24 * 60 * 60
KEY_PATTERN = re.compile(r"[A-Za-z0-9_-]{32}")


class Snapshot(NamedTuple):
    key: str
    label: str
    records: list


class SnapshotStore:
    def __init__(self, path):
        self.path = Path(path)

    @classmethod
    def from_env(cls):
        return cls(os.environ.get("SNAPSHOT_DB") or ROOT / "instance" / "snapshots.sqlite3")

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path, timeout=5)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS snapshot (
                    chat_id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE,
                    label TEXT NOT NULL, records TEXT NOT NULL, expires_at INTEGER NOT NULL
                )
            """)

    def save(self, chat_id, label, records):
        key = secrets.token_urlsafe(24)
        now = int(time.time())
        payload = json.dumps(records, ensure_ascii=False, separators=(",", ":"))
        with self.connect() as db:
            db.execute("DELETE FROM snapshot WHERE expires_at <= ?", (now,))
            db.execute("""
                INSERT INTO snapshot (chat_id, key, label, records, expires_at) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET key = excluded.key, label = excluded.label,
                    records = excluded.records, expires_at = excluded.expires_at
            """, (chat_id, key, label, payload, now + SNAPSHOT_TTL))
        return Snapshot(key, label, records)

    def for_chat(self, chat_id):
        return self.find(chat_id=chat_id)

    def for_link(self, key):
        if not KEY_PATTERN.fullmatch(key) or not self.path.is_file():
            return None
        return self.find(key=key)

    def find(self, *, chat_id=None, key=None):
        with self.connect() as db:
            row = db.execute(
                "SELECT key, label, records FROM snapshot WHERE (chat_id = ? OR key = ?) AND expires_at > ?",
                (chat_id, key, int(time.time())),
            ).fetchone()
        return Snapshot(row[0], row[1], json.loads(row[2])) if row else None

    def clear(self, chat_id):
        with self.connect() as db:
            db.execute("DELETE FROM snapshot WHERE chat_id = ?", (chat_id,))
