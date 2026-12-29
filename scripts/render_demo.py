"""Рендер вывода CLI в HTML для скриншота.

Запуск:
    python scripts/render_demo.py

Читает docs/demo_output.txt и пишет docs/demo.html. Текст не переписывается
руками — скриншот всегда соответствует реальному прогону.
"""

from __future__ import annotations

import html
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT = PROJECT_ROOT / "docs" / "demo_output.txt"
PAGE = PROJECT_ROOT / "docs" / "demo.html"

TEMPLATE = """<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<title>inbox-pipeline demo</title>
<style>
  html, body {{ margin: 0; padding: 0; background: #0b0c10; }}
  body {{
    font-family: Consolas, "Cascadia Mono", "Courier New", monospace;
    color: #d6d6cc; padding: 24px 30px 30px;
  }}
  .bar {{ display: flex; align-items: center; gap: 8px; color: #8a8a80;
          font-size: 12px; margin-bottom: 14px; }}
  .dot {{ width: 10px; height: 10px; border-radius: 50%; display: inline-block; }}
  .r {{ background: #e05a4f; }} .y {{ background: #e0b64f; }} .g {{ background: #56b46a; }}
  .title {{ margin-left: 10px; }}
  pre {{ margin: 0; font-size: 14px; line-height: 1.5;
         white-space: pre-wrap; word-break: break-word; }}
  .prompt {{ color: #6fb3ff; }} .cmd {{ color: #f0e6c8; }}
</style>
</head>
<body>
  <div class="bar">
    <span class="dot r"></span><span class="dot y"></span><span class="dot g"></span>
    <span class="title">inbox-pipeline — PowerShell</span>
  </div>
<pre><span class="prompt">PS D:\\CC\\AI\\inbox-pipeline&gt;</span> <span class="cmd">python -m inbox_pipeline process docs\\demo</span>
{body}</pre>
</body>
</html>
"""


def main() -> int:
    if not OUTPUT.exists():
        print(f"Нет файла {OUTPUT}. Сначала прогони process docs\\demo.")
        return 1

    text = OUTPUT.read_text(encoding="utf-8").strip("\n")
    PAGE.write_text(TEMPLATE.format(body=html.escape(text)), encoding="utf-8")
    print(f"Готово: {PAGE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
