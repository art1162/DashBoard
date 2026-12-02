import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple


ROOT = Path(__file__).resolve().parent
EXAMPLE_CSV = ROOT / "data" / "example.csv"
SNAPSHOT_TTL = 24 * 60 * 60


class Snapshot(NamedTuple):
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
            connection.execute("PRAGMA foreign_keys = ON")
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
            db.executescript("""
                CREATE TABLE IF NOT EXISTS aid_position (
                    chat_id INTEGER NOT NULL, position_id TEXT NOT NULL, category TEXT NOT NULL,
                    channel TEXT NOT NULL, planned INTEGER NOT NULL, registered TEXT NOT NULL,
                    PRIMARY KEY (chat_id, position_id)
                );
                CREATE TABLE IF NOT EXISTS aid_event (
                    chat_id INTEGER NOT NULL, position_id TEXT NOT NULL, event TEXT NOT NULL,
                    date TEXT NOT NULL, cents INTEGER NOT NULL, quantity INTEGER NOT NULL,
                    PRIMARY KEY (chat_id, position_id, event),
                    FOREIGN KEY (chat_id, position_id) REFERENCES aid_position (chat_id, position_id)
                );
                CREATE TABLE IF NOT EXISTS aid_cancelled (
                    chat_id INTEGER NOT NULL, position_id TEXT NOT NULL, date TEXT NOT NULL,
                    PRIMARY KEY (chat_id, position_id),
                    FOREIGN KEY (chat_id, position_id) REFERENCES aid_position (chat_id, position_id)
                );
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
        return Snapshot(label, records)

    def for_chat(self, chat_id):
        with self.connect() as db:
            row = db.execute(
                "SELECT label, records FROM snapshot WHERE chat_id = ? AND expires_at > ?",
                (chat_id, int(time.time())),
            ).fetchone()
        return Snapshot(row[0], json.loads(row[1])) if row else None

    def clear(self, chat_id):
        with self.connect() as db:
            db.execute("DELETE FROM snapshot WHERE chat_id = ?", (chat_id,))
