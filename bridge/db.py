from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator


@dataclass(frozen=True)
class Binding:
    chat_id: int
    thread_id: int
    session_id: str
    directory: str
    title: str
    created_at: int


class BindingStore:
    """Small SQLite store mapping Telegram chat/thread pairs to OpenCode sessions."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS bindings (
                    chat_id INTEGER NOT NULL,
                    thread_id INTEGER NOT NULL,
                    session_id TEXT NOT NULL,
                    directory TEXT NOT NULL,
                    title TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    PRIMARY KEY (chat_id, thread_id)
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_bindings_session ON bindings(session_id)"
            )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def get(self, chat_id: int, thread_id: int) -> Binding | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM bindings WHERE chat_id = ? AND thread_id = ?",
                (chat_id, thread_id),
            ).fetchone()
        return self._row(row) if row else None

    def find_by_session(self, session_id: str) -> Binding | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM bindings WHERE session_id = ? ORDER BY created_at DESC LIMIT 1",
                (session_id,),
            ).fetchone()
        return self._row(row) if row else None

    def list_chat(self, chat_id: int) -> list[Binding]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM bindings WHERE chat_id = ? ORDER BY created_at DESC",
                (chat_id,),
            ).fetchall()
        return [self._row(row) for row in rows]

    def list_all(self) -> list[Binding]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM bindings ORDER BY created_at DESC"
            ).fetchall()
        return [self._row(row) for row in rows]

    def upsert(self, binding: Binding) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO bindings (chat_id, thread_id, session_id, directory, title, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(chat_id, thread_id) DO UPDATE SET
                    session_id = excluded.session_id,
                    directory = excluded.directory,
                    title = excluded.title,
                    created_at = excluded.created_at
                """,
                (
                    binding.chat_id,
                    binding.thread_id,
                    binding.session_id,
                    binding.directory,
                    binding.title,
                    binding.created_at,
                ),
            )

    def delete(self, chat_id: int, thread_id: int) -> None:
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM bindings WHERE chat_id = ? AND thread_id = ?",
                (chat_id, thread_id),
            )

    @staticmethod
    def _row(row: sqlite3.Row) -> Binding:
        return Binding(
            chat_id=row["chat_id"],
            thread_id=row["thread_id"],
            session_id=row["session_id"],
            directory=row["directory"],
            title=row["title"],
            created_at=row["created_at"],
        )


def now_ms() -> int:
    return int(time.time() * 1000)
