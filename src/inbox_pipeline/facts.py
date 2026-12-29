"""Точные факты по клиенту и полису из SQLite.

Здесь LangChain нет и быть не должно: номер полиса — это ключ, а не запрос
на естественном языке. Модель не должна «искать» в базе: код делает SELECT,
а модель получает готовые факты.

ИНТЕРВЬЮ: «структурированные данные достаём детерминированно, LLM — только для
нечёткого (текст, намерение). Так ответ можно проверить и объяснить».
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS clients (
    id      INTEGER PRIMARY KEY,
    name    TEXT NOT NULL,
    email   TEXT
);

CREATE TABLE IF NOT EXISTS policies (
    number      TEXT PRIMARY KEY,
    client_id   INTEGER NOT NULL REFERENCES clients(id),
    product     TEXT NOT NULL,
    status      TEXT NOT NULL,
    valid_until TEXT
);

CREATE TABLE IF NOT EXISTS claims (
    number        TEXT PRIMARY KEY,
    policy_number TEXT NOT NULL REFERENCES policies(number),
    status        TEXT NOT NULL,
    filed_at      TEXT,
    amount_claim  INTEGER,
    amount_paid   INTEGER
);
"""


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or settings.CLIENTS_DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def lookup_facts(
    policy_number: str | None,
    claim_number: str | None,
    db_path: Path | None = None,
) -> dict:
    """Найти полис, клиента и заявления. Возвращает словарь для промпта."""
    facts: dict = {"policy": None, "claims": []}

    if not policy_number:
        return facts

    path = db_path or settings.CLIENTS_DB_PATH
    if not path.exists():
        facts["error"] = "база клиентов не создана (запусти scripts/seed_clients.py)"
        return facts

    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            """
            SELECT p.number, p.product, p.status, p.valid_until, c.name AS client
            FROM policies p
            JOIN clients c ON c.id = p.client_id
            WHERE p.number = ?
            """,
            (policy_number,),
        ).fetchone()
        if row is not None:
            facts["policy"] = dict(row)

        claims = conn.execute(
            """
            SELECT number, status, filed_at, amount_claim, amount_paid
            FROM claims
            WHERE policy_number = ?
            ORDER BY filed_at
            """,
            (policy_number,),
        ).fetchall()
        facts["claims"] = [dict(claim) for claim in claims]

        if claim_number:
            facts["claim_requested"] = claim_number
            facts["claim_found"] = any(
                claim["number"] == claim_number for claim in facts["claims"]
            )
    finally:
        conn.close()

    return facts
