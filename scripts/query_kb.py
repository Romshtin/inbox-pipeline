"""Проверка поиска по базе знаний.

Запуск:
    python scripts/query_kb.py "какие документы нужны при пожаре"
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from inbox_pipeline.retrieval import get_kb  # noqa: E402


def main() -> int:
    if len(sys.argv) < 2:
        print('Использование: python scripts/query_kb.py "вопрос"')
        return 1

    query = " ".join(sys.argv[1:])
    kb = get_kb()
    if kb is None:
        print("Индекс не найден. Запусти: python scripts/build_index.py")
        return 1

    print(f"Запрос: {query}\n")
    for chunk in kb.search(query):
        print(f"{chunk['score']:.3f}  {chunk['source']} · {chunk['section']}")
        print(f"       {chunk['text'][:160].replace(chr(10), ' ')}…\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
