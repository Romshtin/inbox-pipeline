"""Командная строка: python -m inbox_pipeline process inbox/ [--batch]"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from .chain import build_pipeline
from .config import settings
from .ingest import load_inbox
from .llm import provider_hint
from .store import connect, save_reply, save_ticket
from .tracing import JsonlTracer, estimate_cost, summarize


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="inbox", description="Разбор входящих обращений в структуру и SQLite"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    process = sub.add_parser("process", help="Обработать все .eml/.txt из папки")
    process.add_argument("folder", nargs="?", default="inbox")
    process.add_argument("--limit", type=int, default=None, help="Взять только первые N файлов")
    process.add_argument(
        "--batch",
        action="store_true",
        help="Пакетный режим: прогнать все обращения параллельно через .batch()",
    )

    args = parser.parse_args(argv)
    if args.command == "process":
        return _process(Path(args.folder), args.limit, args.batch)
    return 1


def _process(folder: Path, limit: int | None, batch: bool) -> int:
    if not folder.is_dir():
        print(f"Папка не найдена: {folder}")
        return 1

    messages = load_inbox(folder)
    if limit:
        messages = messages[:limit]
    if not messages:
        print(f"В папке {folder} нет файлов .eml/.txt")
        return 1

    hint = provider_hint()
    if hint:
        print(hint)
        return 1

    pipeline = build_pipeline()
    conn = connect(settings.DB_PATH)

    inputs = [
        {
            "text": message.text,
            "source": message.source,
            "dedupe_key": message.dedupe_key,
            "sender": message.sender,
            "attachments": list(message.attachments),
            "received": message.received,
        }
        for message in messages
    ]
    tracers = [JsonlTracer(settings.TRACE_PATH, message.source) for message in messages]
    configs = [{"callbacks": [tracer]} for tracer in tracers]

    started = time.perf_counter()

    # LANGCHAIN: `.batch()` у Runnable сам раздаёт входы по потокам и сохраняет
    # порядок результатов. `return_exceptions=True` — одно плохое письмо
    # не роняет всю пачку.
    if batch:
        print(f"Пакетный режим: {len(inputs)} обращений параллельно")
        results = pipeline.batch(inputs, config=configs, return_exceptions=True)
    else:
        results = []
        for item, config in zip(inputs, configs):
            try:
                results.append(pipeline.invoke(item, config=config))
            except Exception as exc:  # noqa: BLE001 — показываем и идём дальше
                results.append(exc)

    elapsed = time.perf_counter() - started

    saved = skipped = manual = 0
    for index, (message, result) in enumerate(zip(messages, results)):
        if index:
            print()
        print(f"=== {message.source} ===")

        if isinstance(result, Exception):
            print(f"  ОШИБКА: {result.__class__.__name__}: {result}")
            continue

        print(f"  тип:         {result['type']} (уверенность {result['confidence']:.2f})")
        print(f"  поля:        {result['fields']}")
        print(f"  на проверку: {'да' if result['needs_manual'] else 'нет'}"
              f" {result['manual_reasons'] or ''}")
        if result.get("notes"):
            print(f"  пометки:     {'; '.join(result['notes'])}")

        sources = result.get("sources") or {}
        kb = sources.get("kb") or []
        db = sources.get("db") or []
        if kb:
            kb_text = "; ".join(f"{item['source']} · {item['section']}" for item in kb)
            print(f"  база знаний (документы): {kb_text}")
        if db:
            print(f"  база данных SQL:         {'; '.join(db)}")
        if message.attachments:
            print(f"  вложения:    {', '.join(message.attachments)}")

        print(f"  ответ:       {result['reply']}")

        ticket_id = save_ticket(conn, result)
        if ticket_id is None:
            skipped += 1
            print("  -> дубликат, не сохранён")
        else:
            saved += 1
            manual += int(result["needs_manual"])
            reply_path = save_reply(settings.REPLIES_DIR, ticket_id, result)
            print(f"  -> сохранено, id={ticket_id}, ответ: {reply_path.as_posix()}")

    print(
        f"\nИтого: сохранено {saved}, дубликатов {skipped}, "
        f"на ручную проверку {manual} из {saved}"
    )
    _print_summary(tracers, elapsed)
    return 0


def _print_summary(tracers: list[JsonlTracer], elapsed: float) -> None:
    """Сводка по прогону: где ушло время и сколько токенов."""
    summary = summarize(tracers)
    if not summary["steps"]:
        return

    print(f"\n--- Сводка: {len(tracers)} обращений за {elapsed:.1f} с ---")
    steps = sorted(
        summary["steps"].items(), key=lambda item: item[1]["avg_ms"], reverse=True
    )
    for name, stat in steps:
        print(f"  {name:<9} {stat['count']:>3} вызовов, среднее {stat['avg_ms']:>5} мс")
    print(f"  токены:   вход {summary['tokens_in']}, выход {summary['tokens_out']}")

    cost = estimate_cost(
        summary["tokens_in"],
        summary["tokens_out"],
        settings.COST_INPUT_PER_1M,
        settings.COST_OUTPUT_PER_1M,
    )
    if settings.COST_INPUT_PER_1M or settings.COST_OUTPUT_PER_1M:
        print(f"  стоимость: {cost:.4f} {settings.COST_CURRENCY}")
    else:
        print("  стоимость: 0 (локальная модель; для облака задай COST_* в .env)")


if __name__ == "__main__":
    sys.exit(main())
