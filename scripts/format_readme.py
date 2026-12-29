"""Форматирование README: каждое предложение — с жёстким переносом строки.

В Markdown одиночный перевод строки склеивается в пробел. Два пробела в конце
строки — это hard break, GitHub его уважает.

Запуск:
    python scripts/format_readme.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

README = Path(__file__).resolve().parent.parent / "README.md"
LIST_RX = re.compile(r"^(\d+\.|[-*+>])\s")


def main() -> int:
    lines = README.read_text(encoding="utf-8").splitlines()
    in_code = False
    out: list[str] = []

    for line in lines:
        stripped = line.strip()

        if stripped.startswith("```"):
            in_code = not in_code
            out.append(line)
            continue

        if in_code or not stripped:
            out.append(line)
            continue

        # Заголовки, таблицы и списки в жёстком переносе не нуждаются.
        if line.startswith(("#", "|")) or LIST_RX.match(stripped):
            out.append(line.rstrip())
            continue

        out.append(line.rstrip() + "  ")

    README.write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"Готово: {README}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
