"""Eval-скрипт: прогоняет пайплайн по golden set и считает точность.

ИНТЕРВЬЮ: «eval» / «golden set» — фиксированный набор примеров с ожидаемым
результатом. Без него нельзя сказать «стало лучше» после правки промпта
или смены модели: каждая правка лечила один кейс и ломала другой.

Запуск (из корня проекта, при работающей модели):
    python evals/score.py
    $env:LLM_PROVIDER='ocak'; python evals/score.py   # Qwen4-35B через Ocak
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from inbox_pipeline.chain import build_pipeline  # noqa: E402
from inbox_pipeline.ingest import read_message  # noqa: E402
from inbox_pipeline.llm import provider_hint  # noqa: E402


def _mark(ok: bool) -> str:
    return "OK  " if ok else "FAIL"


def _norm(value: object) -> str:
    return str(value or "").strip().lower()


def main() -> int:
    cases_path = PROJECT_ROOT / "evals" / "cases.jsonl"
    cases = [
        json.loads(line)
        for line in cases_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    hint = provider_hint()
    if hint:
        print(hint)
        return 1

    pipeline = build_pipeline()

    type_ok = policy_ok = manual_ok = 0
    field_ok = field_total = 0
    total_time = 0.0

    print(f"{'файл':<28} {'тип':<11} {'полис':<14} {'поля':<6} {'ручная':<9} время")
    print("-" * 84)

    for case in cases:
        message = read_message(PROJECT_ROOT / case["file"])

        started = time.perf_counter()
        result = pipeline.invoke(
            {
                "text": message.text,
                "source": message.source,
                "dedupe_key": message.dedupe_key,
                "received": message.received,
            }
        )
        elapsed = time.perf_counter() - started
        total_time += elapsed

        expected_type = case["expect_type"]
        expected_policy = case.get("expect_policy")
        expected_manual = case.get("expect_manual")

        got_type = result["type"]
        got_policy = (result["fields"] or {}).get("policy_number")
        got_manual = bool(result["needs_manual"])

        type_hit = got_type == expected_type
        policy_hit = expected_policy is None or got_policy == expected_policy
        manual_hit = expected_manual is None or got_manual == expected_manual

        expected_fields = case.get("expect_fields") or {}
        hits = []
        for key, expected in expected_fields.items():
            got = (result["fields"] or {}).get(key)
            hit = _norm(expected) in _norm(got)
            hits.append(hit)
            field_ok += hit
        field_total += len(hits)

        type_ok += type_hit
        policy_ok += policy_hit
        manual_ok += manual_hit

        fields_cell = f"{sum(hits)}/{len(hits)}" if hits else "—"

        print(
            f"{message.source:<28} "
            f"{_mark(type_hit)} {got_type:<7} "
            f"{_mark(policy_hit)} {str(got_policy):<8} "
            f"{fields_cell:<6} "
            f"{_mark(manual_hit)} {str(got_manual):<4} "
            f"{elapsed:5.1f}s"
        )

    n = len(cases) or 1
    print("-" * 84)
    print(f"Тип обращения:        {type_ok}/{n} ({type_ok / n:.0%})")
    print(f"Номер полиса:         {policy_ok}/{n} ({policy_ok / n:.0%})")
    if field_total:
        print(f"Доп. поля:            {field_ok}/{field_total} ({field_ok / field_total:.0%})")
    print(f"Решение «на ручную»:  {manual_ok}/{n} ({manual_ok / n:.0%})")
    print(f"Среднее время:        {total_time / n:.1f}s / обращение")

    return 0 if type_ok == len(cases) else 1


if __name__ == "__main__":
    sys.exit(main())
