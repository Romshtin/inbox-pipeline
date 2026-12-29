"""Рендер вывода CLI в HTML для скриншота.

Запуск:
    python scripts/render_demo.py

Читает docs/demo_output.txt и пишет docs/demo.html. Текст не переписывается
руками — скриншот соответствует реальному прогону.
Подсветка: жёлтый — данные из базы клиентов, синий — из базы знаний.
"""

from __future__ import annotations

import html
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT = PROJECT_ROOT / "docs" / "demo_output.txt"
PAGE = PROJECT_ROOT / "docs" / "demo.html"

POLICY_RX = re.compile(r"ПГ-\d{6}")
CLAIM_RX = re.compile(r"З-\d{5}")
TERM_RX = re.compile(r"\d+ рабочих дней")
AMOUNT_RX = re.compile(r"\d{1,3}(?: \d{3})+")

TEMPLATE_HEAD = """<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<title>inbox-pipeline demo</title>
<style>
  html, body {{ margin: 0; padding: 0; background: #0b0c10; }}
  body {{
    font-family: "Cascadia Mono", "JetBrains Mono", Consolas, "Courier New", monospace;
    color: #d6d6cc; padding: 48px 64px 60px;
    -webkit-font-smoothing: antialiased;
  }}
  .bar {{ display: flex; align-items: center; gap: 16px; color: #8a8a80;
          font-size: 24px; margin-bottom: 24px; }}
  .dot {{ width: 20px; height: 20px; border-radius: 50%; display: inline-block; }}
  .r {{ background: #e05a4f; }} .y {{ background: #e0b64f; }} .g {{ background: #56b46a; }}
  .title {{ margin-left: 20px; }}
  .legend {{ font-size: 24px; color: #9a9a90; margin: 0 0 28px; }}
  .chip {{ padding: 2px 14px; border-radius: 6px; margin-right: 16px; }}
  .chip.db {{ background: #e0b64f; color: #17130a; }}
  .chip.kb {{ background: #6fb3ff; color: #08121f; }}
  pre {{ margin: 0; font-size: 30px; line-height: 1.6;
         white-space: pre-wrap; word-break: break-word; }}
  .prompt {{ color: #6fb3ff; }} .cmd {{ color: #f0e6c8; }}
  mark.db {{ background: #e0b64f; color: #17130a; border-radius: 3px; padding: 0 2px; }}
  mark.kb {{ background: #6fb3ff; color: #08121f; border-radius: 3px; padding: 0 2px; }}
  .db-label {{ color: #e0b64f; }} .kb-label {{ color: #6fb3ff; }}
</style>
</head>
<body>
  <div class="bar">
    <span class="dot r"></span><span class="dot y"></span><span class="dot g"></span>
    <span class="title">inbox-pipeline — PowerShell</span>
  </div>
  <div class="legend">
    подсветка:
    <span class="chip db">жёлтый — из базы данных SQL</span>
    <span class="chip kb">синий — из базы знаний (документы)</span>
  </div>
<pre><span class="prompt">PS D:\\CC\\AI\\inbox-pipeline&gt;</span> <span class="cmd">python -m inbox_pipeline process docs\\demo</span>
"""

TEMPLATE_TAIL = """</pre>
</body>
</html>
"""


def _highlight(text: str, db_tokens: set[str], kb_tokens: set[str]) -> str:
    tokens = sorted(
        {token for token in db_tokens | kb_tokens if token},
        key=len,
        reverse=True,
    )
    if not tokens:
        return html.escape(text)

    pattern = re.compile("|".join(re.escape(token) for token in tokens), re.IGNORECASE)
    classes = {token.lower(): "db" for token in db_tokens}
    classes.update({token.lower(): "kb" for token in kb_tokens})

    out: list[str] = []
    pos = 0
    for match in pattern.finditer(text):
        out.append(html.escape(text[pos:match.start()]))
        token = match.group(0)
        cls = classes.get(token.lower(), "db")
        out.append(f'<mark class="{cls}">{html.escape(token)}</mark>')
        pos = match.end()
    out.append(html.escape(text[pos:]))
    return "".join(out)


def _block_tokens(lines: list[str]) -> tuple[set[str], set[str]]:
    db_tokens: set[str] = set()
    kb_tokens: set[str] = set()

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("база знаний (документы):"):
            value = stripped.split("база знаний (документы):", 1)[1]
            for part in value.split(";"):
                section = part.split("·")[-1].strip()
                if section:
                    kb_tokens.add(section)
        elif stripped.startswith("из базы:"):
            value = stripped.split("из базы:", 1)[1]
            db_tokens.update(re.findall(r"\(([^)]+)\)", value))

    return db_tokens, kb_tokens


def _render_block(header: str, body: list[str]) -> str:
    db_tokens, kb_tokens = _block_tokens(body)

    # Номера и суммы ищем в тексте ответа: они пришли из базы.
    reply_text = "\n".join(body)
    db_tokens.update(POLICY_RX.findall(reply_text))
    db_tokens.update(CLAIM_RX.findall(reply_text))
    kb_tokens.update(TERM_RX.findall(reply_text))

    out = [html.escape(header)]
    for line in body:
        stripped = line.strip()
        if stripped.startswith("база знаний (документы):"):
            value = html.escape(stripped.split("база знаний (документы):", 1)[1])
            out.append(f'  <span class="kb-label">база знаний (документы):</span> {value}')
        elif stripped.startswith("база данных SQL:"):
            value = html.escape(stripped.split("база данных SQL:", 1)[1])
            out.append(f'  <span class="db-label">база данных SQL:</span>         {value}')
        elif stripped.startswith("ответ:"):
            value = stripped.split("ответ:", 1)[1].lstrip()
            out.append("  ответ:       " + _highlight(value, db_tokens, kb_tokens))
        else:
            out.append(html.escape(line))
    return "\n".join(out)


def main() -> int:
    if not OUTPUT.exists():
        print(f"Нет файла {OUTPUT}. Сначала прогони process docs\\demo.")
        return 1

    text = OUTPUT.read_text(encoding="utf-8").strip("\n")
    parts = re.split(r"(?m)^(=== .* ===)$", text)

    blocks: list[str] = []
    preamble = parts[0].strip("\n")
    if preamble.strip():
        blocks.append(html.escape(preamble))

    for index in range(1, len(parts), 2):
        header = parts[index]
        body = parts[index + 1].strip("\n").splitlines()
        blocks.append(_render_block(header, body))

    page = TEMPLATE_HEAD.format() + "\n\n".join(blocks) + "\n" + TEMPLATE_TAIL
    PAGE.write_text(page, encoding="utf-8")
    print(f"Готово: {PAGE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
