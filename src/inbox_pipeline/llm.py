"""Фабрика LLM: один интерфейс — два локальных провайдера.

LANGCHAIN: `ChatOllama` и `ChatOpenAI` — разные обёртки, но одинаковый интерфейс
(`.invoke()`, `.with_structured_output()`), поэтому цепочка в chain.py их не
различает. Меняется только эта функция и переменная LLM_PROVIDER.

ИНТЕРВЬЮ: ровно это и продаёт LangChain — смена провайдера не трогает пайплайн.
"""

from __future__ import annotations

from langchain_core.runnables import Runnable
from langchain_ollama import ChatOllama
from pydantic import BaseModel

from .config import settings


def build_llm() -> Runnable:
    provider = settings.LLM_PROVIDER.lower()

    if provider == "ocak":
        # Импорт внутри функции: без пакета langchain-openai проект на Ollama
        # продолжает работать, а не падает при старте.
        try:
            from langchain_openai import ChatOpenAI
        except ImportError as exc:  # pragma: no cover - зависит от окружения
            raise RuntimeError(
                "Для LLM_PROVIDER=ocak нужен пакет langchain-openai. "
                'Установи: pip install "langchain-openai>=0.2"'
            ) from exc

        return ChatOpenAI(
            model=settings.OCAK_MODEL,
            base_url=settings.OCAK_BASE_URL,
            api_key=settings.OCAK_API_KEY,  # Ocak без ключа принимает любой
            temperature=settings.OLLAMA_TEMPERATURE,
            max_tokens=settings.MAX_OUTPUT_TOKENS,
        )

    return ChatOllama(
        model=settings.OLLAMA_MODEL,
        base_url=settings.OLLAMA_BASE_URL,
        temperature=settings.OLLAMA_TEMPERATURE,
        num_predict=settings.MAX_OUTPUT_TOKENS,
    )


def with_schema(llm: Runnable, schema: type[BaseModel]) -> Runnable:
    """Structured output с учётом провайдера.

    Для OpenAI-совместимого Ocak надёжнее явный `json_schema`: llama.cpp
    ограничивает декодирование по схеме. Ollama-обёртка выбирает режим сама.
    """
    if settings.LLM_PROVIDER.lower() == "ocak":
        return llm.with_structured_output(schema, method="json_schema")
    return llm.with_structured_output(schema)


def provider_hint() -> str | None:
    """Понятная подсказка, если выбранный провайдер недоступен.

    Лучше один раз проверить порт и сказать «запусти Ocak», чем получать
    пятистрочный traceback от httpx на каждом письме.
    """
    if settings.LLM_PROVIDER.lower() != "ocak":
        return None

    import socket
    from urllib.parse import urlparse

    parsed = urlparse(settings.OCAK_BASE_URL)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 80

    try:
        with socket.create_connection((host, port), timeout=1.5):
            return None
    except OSError:
        return (
            f"Ocak не отвечает на {host}:{port}.\n"
            "Запусти сервер ярлыком «Ocak» в меню Пуск или переключи "
            "LLM_PROVIDER=ollama в .env."
        )
