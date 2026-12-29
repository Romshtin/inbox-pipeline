"""Сохранение заявок в SQLite. LangChain здесь нет — обычный sqlite3.

ИНТЕРВЬЮ: «уникальный ключ dedupe_key с UNIQUE-индексом + INSERT OR IGNORE» —
это идемпотентность на уровне базы, а не «проверю в Python, вдруг дубль».
Если пайплайн запустят дважды на одной папке, второй прогон ничего не сломает.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    dedupe_key     TEXT NOT NULL UNIQUE,
    source         TEXT NOT NULL,
    ticket_type    TEXT NOT NULL,
    confidence     REAL NOT NULL,
    needs_manual   INTEGER NOT NULL,
    manual_reasons TEXT NOT NULL,
    fields_json    TEXT NOT NULL,
    reply          TEXT NOT NULL,
    created_at     TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def save_ticket(conn: sqlite3.Connection, result: dict) -> int | None:
    """Сохранить заявку. Возвращает id или None, если такой уже есть."""
    cursor = conn.execute(
        """
        INSERT OR IGNORE INTO tickets
            (dedupe_key, source, ticket_type, confidence,
             needs_manual, manual_reasons, fields_json, reply)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            result["dedupe_key"],
            result["source"],
            result["type"],
            result["confidence"],
            int(result["needs_manual"]),
            json.dumps(result["manual_reasons"], ensure_ascii=False),
            json.dumps(result["fields"], ensure_ascii=False),
            result["reply"],
        ),
    )
    conn.commit()
    return cursor.lastrowid if cursor.rowcount else None
