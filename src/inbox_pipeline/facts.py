"""Точные факты по клиенту и полису из SQLite.

Здесь LangChain нет и быть не должно: номер полиса — это ключ, а не запрос
на естественном языке. Если номера нет, пробуем найти клиента по email
отправителя — это единственный безопасный фолбэк.

ИНТЕРВЬЮ: «структурированные данные достаём детерминированно, LLM — только для
нечёткого (текст, намерение). Так ответ можно проверить и объяснить».
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from .config import settings

EMAIL_RX = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")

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


def _email_of(sender: str | None) -> str | None:
    if not sender:
        return None
    match = EMAIL_RX.search(sender)
    return match.group(0).lower() if match else None


def _policy_row(conn: sqlite3.Connection, number: str):
    return conn.execute(
        """
        SELECT p.number, p.product, p.status, p.valid_until, c.name AS client
        FROM policies p
        JOIN clients c ON c.id = p.client_id
        WHERE p.number = ?
        """,
        (number,),
    ).fetchone()


def _policy_by_email(conn: sqlite3.Connection, email: str):
    """Действующий полис клиента с этим email (самый поздний по сроку)."""
    return conn.execute(
        """
        SELECT p.number, p.product, p.status, p.valid_until, c.name AS client
        FROM policies p
        JOIN clients c ON c.id = p.client_id
        WHERE lower(c.email) = ?
        ORDER BY (p.status = 'действует') DESC, p.valid_until DESC
        LIMIT 1
        """,
        (email,),
    ).fetchone()


def lookup_facts(
    policy_number: str | None,
    claim_number: str | None,
    sender: str | None = None,
    db_path: Path | None = None,
) -> dict:
    """Найти полис, клиента и заявления.

    Сначала по номеру полиса; если номера нет или он не найден — по email
    отправителя. Возвращает словарь для промпта и правил.
    """
    facts: dict = {"policy": None, "claims": [], "matched_by": None}

    path = db_path or settings.CLIENTS_DB_PATH
    if not path.exists():
        facts["error"] = "база клиентов не создана (запусти scripts/seed_clients.py)"
        return facts

    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        requested = policy_number
        if requested:
            row = _policy_row(conn, requested)
            if row is not None:
                facts["policy"] = dict(row)
                facts["matched_by"] = "policy"

        if facts["policy"] is None:
            email = _email_of(sender)
            if email:
                row = _policy_by_email(conn, email)
                if row is not None:
                    facts["policy"] = dict(row)
                    facts["matched_by"] = "email"

        if requested and facts["policy"] and facts["policy"]["number"] != requested:
            # В письме один полис, в базе по email — другой: это повод для человека.
            facts["policy_number_mismatch"] = True

        if facts["policy"] is not None:
            claims = conn.execute(
                """
                SELECT number, status, filed_at, amount_claim, amount_paid
                FROM claims
                WHERE policy_number = ?
                ORDER BY filed_at
                """,
                (facts["policy"]["number"],),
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
