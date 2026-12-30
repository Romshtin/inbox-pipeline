"""Выгрузка ответов из SQLite в папку replies/ — по файлу на заявку.

Нужен, если ответы уже лежат в базе, а файлов ещё нет (например, база
наполнялась до появления replies/). Новые заявки пайплайн пишет сам.

Запуск: python scripts/export_replies.py
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from inbox_pipeline.config import settings  # noqa: E402
from inbox_pipeline.store import format_reply, reply_filename  # noqa: E402


def main() -> int:
    if not settings.DB_PATH.exists():
        print(f"Нет базы {settings.DB_PATH} — сначала прогони пайплайн.")
        return 1

    settings.REPLIES_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(f"file:{settings.DB_PATH.as_posix()}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT id, source, ticket_type, confidence, needs_manual,"
            " manual_reasons, reply, created_at FROM tickets ORDER BY id"
        ).fetchall()
    finally:
        conn.close()

    written = 0
    for (
        ticket_id,
        source,
        ticket_type,
        confidence,
        needs_manual,
        manual_reasons,
        reply,
        created_at,
    ) in rows:
        path = settings.REPLIES_DIR / reply_filename(ticket_id, source)
        path.write_text(
            format_reply(
                ticket_id=ticket_id,
                source=source,
                ticket_type=ticket_type,
                confidence=confidence,
                needs_manual=bool(needs_manual),
                manual_reasons=json.loads(manual_reasons or "[]"),
                reply=reply,
                created_at=created_at,
            ),
            encoding="utf-8",
        )
        written += 1

    print(f"Готово: {written} файлов в {settings.REPLIES_DIR.as_posix()}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
