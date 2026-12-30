"""Быстрый осмотр SQLite-баз проекта: схема, число строк, примеры."""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def peek(path: Path) -> None:
    print(f"== {path} ({path.stat().st_size} B) ==")
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    tables = conn.execute(
        "select name, sql from sqlite_master where type in ('table','view') order by name"
    ).fetchall()
    for name, sql in tables:
        print(sql)
        try:
            n = conn.execute(f'select count(*) from "{name}"').fetchone()[0]
            print(f"  rows: {n}")
            cur = conn.execute(f'select * from "{name}" limit 2')
            cols = [d[0] for d in cur.description]
            print("  cols:", cols)
            for row in cur.fetchall():
                print("  ", row)
        except Exception as exc:  # noqa: BLE001
            print("  err:", exc)
    conn.close()
    print()


def main(argv: list[str]) -> int:
    paths = [Path(a) for a in argv[1:]] or [
        ROOT / "data" / "pipeline.db",
        ROOT / "data" / "clients.db",
    ]
    for p in paths:
        if p.exists():
            peek(p)
        else:
            print(f"нет файла: {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
