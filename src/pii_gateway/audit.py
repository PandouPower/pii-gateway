"""SQLite-backed audit log.

Only entity types, counts and timings are stored; masked plaintext never reaches
the audit database.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any


class AuditLogger:
    """Thread-safe audit logger with a lazily opened SQLite connection."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None

    def record(
        self,
        *,
        request_id: str,
        session_id: str,
        model: str | None,
        stream: bool,
        status: int,
        entity_types: dict[str, int],
        latency_ms: float,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
    ) -> None:
        with self._lock:
            conn = self._connect()
            conn.execute(
                """
                INSERT INTO audit_log (
                    request_id, created_at, session_id, model, stream, status,
                    entity_types, entity_count, latency_ms, prompt_tokens, completion_tokens
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    request_id,
                    time.time(),
                    session_id,
                    model,
                    int(stream),
                    status,
                    json.dumps(entity_types, ensure_ascii=False),
                    sum(entity_types.values()),
                    round(latency_ms, 2),
                    prompt_tokens,
                    completion_tokens,
                ),
            )
            conn.commit()

    def recent(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connect().execute(
                "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        items: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["entity_types"] = json.loads(item["entity_types"])
            item["stream"] = bool(item["stream"])
            items.append(item)
        return items

    def _connect(self) -> sqlite3.Connection:
        if self._conn is None:
            if self.db_path != ":memory:":
                Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self.db_path, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    request_id TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    session_id TEXT NOT NULL,
                    model TEXT,
                    stream INTEGER NOT NULL,
                    status INTEGER NOT NULL,
                    entity_types TEXT NOT NULL,
                    entity_count INTEGER NOT NULL,
                    latency_ms REAL NOT NULL,
                    prompt_tokens INTEGER,
                    completion_tokens INTEGER
                )
                """
            )
            conn.commit()
            self._conn = conn
        return self._conn
