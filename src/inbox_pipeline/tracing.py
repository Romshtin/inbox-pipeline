"""Локальный трейсинг шагов цепочки: JSONL-лог вместо LangSmith.

ИНТЕРВЬЮ: LangSmith/Langfuse — облачные трейсеры, но тот же принцип работает
через callbacks: LangChain на каждое событие (старт/конец шага, вызов модели)
зовёт хендлер. Здесь хендлер пишет в файл: какой шаг, сколько занял, сколько
токенов. Этого хватает, чтобы понять, где пайплайн тормозит, без аккаунтов
и сети.

`run_name` в `with_config()` — то, под каким именем шаг попадёт в трейс.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler


class JsonlTracer(BaseCallbackHandler):
    """Пишет события цепочки в JSONL: шаг, длительность, токены."""

    def __init__(self, path: Path, source: str) -> None:
        self.path = path
        self.source = source
        self.events: list[dict[str, Any]] = []
        self._starts: dict[UUID, tuple[str, float]] = {}
        self._names: dict[UUID, str] = {}
        self._parents: dict[UUID, UUID | None] = {}

    def _write(self, event: dict[str, Any]) -> None:
        record = {"source": self.source, **event}
        self.events.append(record)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    def on_chain_start(
        self,
        serialized: dict[str, Any] | None,
        inputs: dict[str, Any],
        *,
        run_id: UUID,
        **kwargs: Any,
    ) -> None:
        # run_name до callbacks в этой версии не доходит, поэтому имя шага
        # передаём через metadata={"step": ...} в with_config.
        metadata = kwargs.get("metadata") or {}
        name = metadata.get("step") or (serialized or {}).get("name") or "chain"
        self._starts[run_id] = (name, time.perf_counter())
        self._names[run_id] = name
        self._parents[run_id] = kwargs.get("parent_run_id")

    def _is_inner_duplicate(self, run_id: UUID, name: str) -> bool:
        """Вложенные обёртки того же шага и безымянные wrapper'ы не логируем."""
        parent = self._parents.get(run_id)
        if name == "chain" and parent is not None:
            return True
        while parent is not None:
            if self._names.get(parent) == name:
                return True
            parent = self._parents.get(parent)
        return False

    def on_chain_end(self, outputs: Any, *, run_id: UUID, **kwargs: Any) -> None:
        start = self._starts.pop(run_id, None)
        if start is None:
            return
        name, started = start
        if self._is_inner_duplicate(run_id, name):
            return
        ms = round((time.perf_counter() - started) * 1000)
        if ms < 5:
            return  # служебные обёртки на 0–1 мс только засоряют лог
        self._write({"event": "chain", "name": name, "ok": True, "ms": ms})

    def on_chain_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        start = self._starts.pop(run_id, None)
        name = start[0] if start else "chain"
        self._write(
            {"event": "chain", "name": name, "ok": False, "error": str(error)[:300]}
        )

    def on_llm_end(self, response: Any, *, run_id: UUID, **kwargs: Any) -> None:
        output = getattr(response, "llm_output", None) or {}
        raw = output.get("token_usage") or {}
        if not raw:
            generations = getattr(response, "generations", None) or []
            if generations and generations[0]:
                message = getattr(generations[0][0], "message", None)
                raw = getattr(message, "usage_metadata", None) or {}

        # У разных провайдеров разные имена ключей: OpenAI — prompt/completion,
        # LangChain-сообщения — input/output. Приводим к одному виду.
        tokens_in = raw.get("input_tokens") or raw.get("prompt_tokens") or 0
        tokens_out = raw.get("output_tokens") or raw.get("completion_tokens") or 0
        usage = {
            "input_tokens": int(tokens_in),
            "output_tokens": int(tokens_out),
            "total_tokens": int(tokens_in) + int(tokens_out),
        }
        self._write({"event": "llm", "ok": True, "tokens": usage})


def estimate_cost(
    tokens_in: int,
    tokens_out: int,
    price_in_per_1m: float,
    price_out_per_1m: float,
) -> float:
    """Стоимость прогона по тарифу за 1M токенов.

    ИНТЕРВЬЮ: «стоимость считаю по usage из ответа модели, а не по длине текста» —
    провайдер сам сообщает токены, это единственный честный источник.
    """
    return (
        tokens_in / 1_000_000 * price_in_per_1m
        + tokens_out / 1_000_000 * price_out_per_1m
    )


def summarize(tracers: list[JsonlTracer]) -> dict[str, Any]:
    """Сводка по прогону: время шагов и расход токенов.

    Считаем по событиям в памяти, а не по всему файлу: в `traces.jsonl` лежат
    и прошлые запуски, а сводка нужна только по текущему.
    """
    steps: dict[str, list[int]] = {}
    tokens_in = tokens_out = 0

    for tracer in tracers:
        for event in tracer.events:
            if event["event"] == "chain" and event.get("ok"):
                # Корневой «chain» — это всё обращение целиком; его время
                # уже показано отдельно, в сводку шагов не берём.
                if event["name"] == "chain":
                    continue
                steps.setdefault(event["name"], []).append(int(event["ms"]))
            elif event["event"] == "llm":
                usage = event.get("tokens") or {}
                tokens_in += int(usage.get("input_tokens") or 0)
                tokens_out += int(usage.get("output_tokens") or 0)

    return {
        "steps": {
            name: {
                "count": len(values),
                "avg_ms": sum(values) // len(values),
                "total_ms": sum(values),
            }
            for name, values in steps.items()
        },
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
    }
