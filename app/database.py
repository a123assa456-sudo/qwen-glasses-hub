"""SQLite persistence for tasks, per-engine CLI runs, and notification logs."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from app.paths import get_db_path


def _now() -> float:
    return time.time()


class Database:
    """Thread-safe SQLite wrapper."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.path = db_path or get_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    raw_instruction TEXT NOT NULL,
                    rendered_prompt TEXT NOT NULL,
                    matched_rule_id TEXT DEFAULT '',
                    matched_rule_name TEXT DEFAULT '',
                    matched_keyword TEXT DEFAULT '',
                    workdir TEXT NOT NULL,
                    status TEXT NOT NULL,
                    ack_text TEXT DEFAULT '',
                    summary_text TEXT DEFAULT '',
                    error_text TEXT DEFAULT '',
                    metadata_json TEXT DEFAULT '{}',
                    created_at REAL NOT NULL,
                    started_at REAL,
                    finished_at REAL
                );

                CREATE TABLE IF NOT EXISTS task_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    engine_id TEXT NOT NULL,
                    engine_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    exit_code INTEGER,
                    stdout_text TEXT DEFAULT '',
                    stderr_text TEXT DEFAULT '',
                    summary_text TEXT DEFAULT '',
                    duration_ms INTEGER DEFAULT 0,
                    started_at REAL,
                    finished_at REAL,
                    FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS notify_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    channel_id TEXT NOT NULL,
                    channel_name TEXT NOT NULL,
                    success INTEGER NOT NULL,
                    detail TEXT DEFAULT '',
                    created_at REAL NOT NULL,
                    FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS task_attachments (
                    id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    direction TEXT NOT NULL DEFAULT 'output',
                    kind TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    mime_type TEXT DEFAULT 'application/octet-stream',
                    size_bytes INTEGER DEFAULT 0,
                    storage_path TEXT NOT NULL,
                    original_path TEXT DEFAULT '',
                    sha256 TEXT DEFAULT '',
                    created_at REAL NOT NULL,
                    FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_tasks_created_at ON tasks(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_task_runs_task_id ON task_runs(task_id);
                CREATE INDEX IF NOT EXISTS idx_notify_logs_task_id ON notify_logs(task_id);
                CREATE INDEX IF NOT EXISTS idx_task_attachments_task_id ON task_attachments(task_id);
                """
            )

    def create_task(
        self,
        task_id: str,
        source: str,
        raw_instruction: str,
        rendered_prompt: str,
        workdir: str,
        status: str,
        ack_text: str,
        matched_rule_id: str = "",
        matched_rule_name: str = "",
        matched_keyword: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = _now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO tasks (
                    id, source, raw_instruction, rendered_prompt,
                    matched_rule_id, matched_rule_name, matched_keyword,
                    workdir, status, ack_text, metadata_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    source,
                    raw_instruction,
                    rendered_prompt,
                    matched_rule_id,
                    matched_rule_name,
                    matched_keyword,
                    workdir,
                    status,
                    ack_text,
                    json.dumps(metadata or {}, ensure_ascii=False),
                    now,
                ),
            )
        return self.get_task(task_id) or {}

    def update_task(self, task_id: str, **fields: Any) -> None:
        if not fields:
            return
        allowed = {
            "status",
            "ack_text",
            "summary_text",
            "error_text",
            "started_at",
            "finished_at",
        }
        items = [(k, v) for k, v in fields.items() if k in allowed]
        if not items:
            return
        set_clause = ", ".join(f"{k} = ?" for k, _ in items)
        values = [v for _, v in items] + [task_id]
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE tasks SET {set_clause} WHERE id = ?", values)

    def create_task_run(self, task_id: str, engine_id: str, engine_name: str, status: str = "queued") -> int:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO task_runs (task_id, engine_id, engine_name, status, started_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (task_id, engine_id, engine_name, status, _now()),
            )
            return int(cur.lastrowid)

    def update_task_run(self, run_id: int, **fields: Any) -> None:
        allowed = {
            "status",
            "exit_code",
            "stdout_text",
            "stderr_text",
            "summary_text",
            "duration_ms",
            "started_at",
            "finished_at",
        }
        items = [(k, v) for k, v in fields.items() if k in allowed]
        if not items:
            return
        set_clause = ", ".join(f"{k} = ?" for k, _ in items)
        values = [v for _, v in items] + [run_id]
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE task_runs SET {set_clause} WHERE id = ?", values)

    def add_notify_log(
        self, task_id: str, channel_id: str, channel_name: str, success: bool, detail: str
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO notify_logs (task_id, channel_id, channel_name, success, detail, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (task_id, channel_id, channel_name, 1 if success else 0, detail, _now()),
            )

    @staticmethod
    def _format_attachment_row(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        tid = item["task_id"]
        aid = item["id"]
        item["url"] = f"/api/tasks/{tid}/attachments/{aid}"
        item["download_url"] = f"/api/tasks/{tid}/attachments/{aid}?download=1"
        return item

    def add_task_attachment(
        self,
        task_id: str,
        attachment_id: str,
        kind: str,
        filename: str,
        mime_type: str,
        size_bytes: int,
        storage_path: str,
        original_path: str = "",
        sha256: str = "",
        direction: str = "output",
        created_at: float | None = None,
    ) -> dict[str, Any]:
        ts = _now() if created_at is None else created_at
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO task_attachments (
                    id, task_id, direction, kind, filename, mime_type,
                    size_bytes, storage_path, original_path, sha256, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    attachment_id,
                    task_id,
                    direction,
                    kind,
                    filename,
                    mime_type,
                    int(size_bytes),
                    storage_path,
                    original_path,
                    sha256,
                    ts,
                ),
            )
            row = conn.execute("SELECT * FROM task_attachments WHERE id = ?", (attachment_id,)).fetchone()
            return self._format_attachment_row(row) if row else {}

    def list_task_attachments(self, task_id: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM task_attachments WHERE task_id = ? ORDER BY created_at ASC, id ASC",
                (task_id,),
            ).fetchall()
            return [self._format_attachment_row(r) for r in rows]

    def get_task_attachment(self, task_id: str, attachment_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM task_attachments WHERE task_id = ? AND id = ?",
                (task_id, attachment_id),
            ).fetchone()
            return self._format_attachment_row(row) if row else None

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not row:
                return None
            task = dict(row)
            try:
                task["metadata"] = json.loads(task.pop("metadata_json") or "{}")
            except Exception:
                task["metadata"] = {}
            runs = conn.execute(
                "SELECT * FROM task_runs WHERE task_id = ? ORDER BY id ASC", (task_id,)
            ).fetchall()
            task["runs"] = [dict(r) for r in runs]
            logs = conn.execute(
                "SELECT * FROM notify_logs WHERE task_id = ? ORDER BY id ASC", (task_id,)
            ).fetchall()
            task["notify_logs"] = [
                {**dict(n), "success": bool(n["success"])} for n in logs
            ]
            atts = conn.execute(
                "SELECT * FROM task_attachments WHERE task_id = ? ORDER BY created_at ASC, id ASC",
                (task_id,),
            ).fetchall()
            task["attachments"] = [self._format_attachment_row(a) for a in atts]
            return task

    def list_tasks(self, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM tasks ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
            result: list[dict[str, Any]] = []
            for row in rows:
                t = dict(row)
                try:
                    t["metadata"] = json.loads(t.pop("metadata_json") or "{}")
                except Exception:
                    t["metadata"] = {}
                runs = conn.execute(
                    "SELECT id, engine_id, engine_name, status, exit_code, duration_ms, summary_text, stdout_text, stderr_text FROM task_runs WHERE task_id = ? ORDER BY id ASC",
                    (t["id"],),
                ).fetchall()
                t["runs"] = [dict(r) for r in runs]
                logs = conn.execute(
                    "SELECT id, channel_id, channel_name, success, detail FROM notify_logs WHERE task_id = ? ORDER BY id ASC",
                    (t["id"],),
                ).fetchall()
                t["notify_logs"] = [{**dict(n), "success": bool(n["success"])} for n in logs]
                atts = conn.execute(
                    "SELECT * FROM task_attachments WHERE task_id = ? ORDER BY created_at ASC, id ASC",
                    (t["id"],),
                ).fetchall()
                t["attachments"] = [self._format_attachment_row(a) for a in atts]
                result.append(t)
            return result

    def clear_tasks(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM tasks")
