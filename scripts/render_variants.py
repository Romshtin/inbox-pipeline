"""Генерация вариантов Sky: голубой фон + разные акценты.

Берёт docs/infographic.html, подменяет блок :root и пишет файлы в
docs/variants/. Ничего не коммитит — варианты только для выбора.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = ROOT / "docs" / "infographic.html"
OUT_DIR = ROOT / "docs" / "variants"

SKY_PAGE = "#9fd3e0"
SKY_BORDER = "#d7e7ec"
SKY_MUTED = "#41565d"
SKY_ARROW = "#5f7a82"


def sky(accent: str) -> dict[str, str]:
    return {
        "--page": SKY_PAGE,
        "--card": "#ffffff",
        "--accent": accent,
        "--ink": "#142126",
        "--muted": SKY_MUTED,
        "--line": SKY_BORDER,
        "--arrow": SKY_ARROW,
    }


PALETTES: dict[str, dict[str, str]] = {
    "1-sky": sky("#9fd3e0"),
    "2-sky-orange": sky("#f4a261"),
    "3-sky-coral": sky("#e76f51"),
    "4-sky-amber": sky("#f2c94c"),
    "5-sky-lilac": sky("#b9a7e0"),
}


def main() -> int:
    if not BASE.exists():
        print(f"Нет файла {BASE}")
        return 1

    base_html = BASE.read_text(encoding="utf-8")
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    for name, palette in PALETTES.items():
        block = ":root {\n" + "\n".join(
            f"    {key}: {value};" for key, value in palette.items()
        ) + "\n  }"
        html = re.sub(r":root\s*\{.*?\}", block, base_html, count=1, flags=re.S)
        path = OUT_DIR / f"{name}.html"
        path.write_text(html, encoding="utf-8")
        print(f"{path.name}: accent {palette['--accent']}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
