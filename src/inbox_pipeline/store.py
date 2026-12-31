"""Сохранение заявок в SQLite. LangChain здесь нет — обычный sqlite3.

ИНТЕРВЬЮ: «уникальный ключ dedupe_key с UNIQUE-индексом + INSERT OR IGNORE» —
это идемпотентность на уровне базы, а не «проверю в Python, вдруг дубль».
Если пайплайн запустят дважды на одной папке, второй прогон ничего не сломает.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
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
    notes_json     TEXT NOT NULL DEFAULT '[]',
    created_at     TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def _migrate(conn: sqlite3.Connection) -> None:
    """Добавить новые колонки в базу, созданную до их появления.

    `CREATE TABLE IF NOT EXISTS` не меняет существующую таблицу, поэтому
    схему доводим вручную. Пометки (`notes_json`) появились после первого
    прогона — без этого старые базы падали бы на INSERT.
    """
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(tickets)")}
    if "notes_json" not in columns:
        conn.execute(
            "ALTER TABLE tickets ADD COLUMN notes_json TEXT NOT NULL DEFAULT '[]'"
        )
        conn.commit()


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def save_ticket(conn: sqlite3.Connection, result: dict) -> int | None:
    """Сохранить заявку. Возвращает id или None, если такой уже есть."""
    cursor = conn.execute(
        """
        INSERT OR IGNORE INTO tickets
            (dedupe_key, source, ticket_type, confidence,
             needs_manual, manual_reasons, fields_json, reply, notes_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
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
            json.dumps(result.get("notes") or [], ensure_ascii=False),
        ),
    )
    conn.commit()
    return cursor.lastrowid if cursor.rowcount else None


def reply_filename(ticket_id: int, source: str) -> str:
    """Имя файла ответа: номер заявки + имя исходного письма."""
    stem = Path(source).stem.strip() or "ticket"
    return f"{ticket_id:03d}-{stem}.txt"


def format_reply(
    *,
    ticket_id: int,
    source: str,
    ticket_type: str,
    confidence: float,
    needs_manual: bool,
    manual_reasons: list[str],
    reply: str,
    notes: list[str] | None = None,
    created_at: str | None = None,
) -> str:
    """Текст файла ответа: шапка для человека + сам ответ клиенту.

    Ответ клиенту отделён чертой, чтобы его можно было скопировать
    без служебных строк.
    """
    stamp = created_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    reasons = "; ".join(manual_reasons) if manual_reasons else "—"
    notes_text = "; ".join(notes) if notes else "—"
    return (
        f"Заявка #{ticket_id}\n"
        f"Источник: {source}\n"
        f"Тип: {ticket_type} · уверенность {confidence:.2f}\n"
        f"Ручная проверка: {'да' if needs_manual else 'нет'}\n"
        f"Причины: {reasons}\n"
        f"Пометки: {notes_text}\n"
        f"Обработано: {stamp}\n"
        f"\n---\n\n"
        f"{reply.strip()}\n"
    )


def save_reply(reply_dir: Path, ticket_id: int, result: dict) -> Path:
    """Положить черновик ответа отдельным файлом в `replies/`.

    Файл — копия для человека (проверить и отправить); источник истины всё
    равно строка в `tickets`. Дубликаты не перезаписывают чужой файл.
    """
    reply_dir.mkdir(parents=True, exist_ok=True)
    path = reply_dir / reply_filename(ticket_id, result["source"])
    path.write_text(
        format_reply(
            ticket_id=ticket_id,
            source=result["source"],
            ticket_type=result["type"],
            confidence=result["confidence"],
            needs_manual=result["needs_manual"],
            manual_reasons=result["manual_reasons"],
            reply=result["reply"],
            notes=result.get("notes"),
        ),
        encoding="utf-8",
    )
    return path
