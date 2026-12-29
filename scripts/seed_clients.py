"""Наполнение демо-базы клиентов.

Запуск: python scripts/seed_clients.py
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from inbox_pipeline.config import settings  # noqa: E402
from inbox_pipeline.facts import connect  # noqa: E402

CLIENTS = [
    (1, "Сергей Кузнецов", "s.kuznetsov@example.com"),
    (2, "Ольга Миронова", "o.mironova@example.com"),
    (3, "Николай Егоров", "n.egorov@example.com"),
    (4, "Артём Лебедев", "a.lebedev@example.com"),
    (5, "Елена Гусева", "e.guseva@example.com"),
    (6, "Виктор Панов", "v.panov@example.com"),
    (7, "ООО «Ромашка»", "office@romashka.example"),
]

POLICIES = [
    ("ПГ-104573", 1, "ОСАГО", "действует", "2027-06-30"),
    ("ПГ-201188", 2, "имущество", "действует", "2027-03-31"),
    ("ПГ-412908", 3, "имущество", "действует", "2027-09-30"),
    ("ПГ-509113", 4, "имущество", "действует", "2027-05-31"),
    ("ПГ-660217", 5, "КАСКО", "действует", "2027-02-28"),
    ("ПГ-330915", 6, "ОСАГО", "действует", "2027-01-15"),
    ("ПГ-770021", 7, "ДМС", "действует", "2027-03-31"),
]

CLAIMS = [
    ("З-00231", "ПГ-104573", "на рассмотрении", "2026-12-13", 85000, 0),
    ("З-00418", "ПГ-201188", "на рассмотрении", "2026-12-19", 340000, 0),
    ("З-00307", "ПГ-412908", "отказ", "2026-12-15", 520000, 0),
]


def main() -> int:
    path = settings.CLIENTS_DB_PATH
    if path.exists():
        path.unlink()

    conn = connect(path)
    try:
        conn.executemany("INSERT INTO clients (id, name, email) VALUES (?, ?, ?)", CLIENTS)
        conn.executemany(
            "INSERT INTO policies (number, client_id, product, status, valid_until)"
            " VALUES (?, ?, ?, ?, ?)",
            POLICIES,
        )
        conn.executemany(
            "INSERT INTO claims (number, policy_number, status, filed_at, amount_claim, amount_paid)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            CLAIMS,
        )
        conn.commit()
    finally:
        conn.close()

    print(f"База клиентов создана: {path}")
    print(f"  клиентов: {len(CLIENTS)}, полисов: {len(POLICIES)}, заявлений: {len(CLAIMS)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
