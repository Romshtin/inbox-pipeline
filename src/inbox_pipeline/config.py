"""Настройки проекта. К LangChain отношения не имеет — обычный pydantic-settings."""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Выбор провайдера модели ---
    # "ollama" — локальная Ollama (по умолчанию);
    # "ocak"   — локальный сервер Ocak на порту 8090 (OpenAI-совместимый API).
    #            Для него нужен пакет langchain-openai и запущенный Ocak.
    LLM_PROVIDER: str = "ollama"

    # --- LLM (локальная Ollama) ---
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_MODEL: str = "qwen2.5:7b"
    OLLAMA_EMBED_MODEL: str = "bge-m3"
    OLLAMA_TEMPERATURE: float = 0.0  # 0 — для разбора заявлений важна предсказуемость

    # Потолок длины ответа. Без него локальная модель может «зациклиться»
    # и генерировать до конца контекста. 2048 — с запасом на служебные токены
    # рассуждения у Qwen4: при 512 ответ иногда приходил пустым или обрезанным.
    MAX_OUTPUT_TOKENS: int = 2048

    # --- LLM (Ocak: Qwen4-35B-A3B) ---
    OCAK_BASE_URL: str = "http://127.0.0.1:8090/v1"
    OCAK_MODEL: str = "Qwen4-35B-A3B-UD-IQ3_XXS"
    OCAK_API_KEY: str = "local"  # Ocak без ключа принимает любой

    # --- Бизнес-правила (живут ВНЕ модели) ---
    # ИНТЕРВЬЮ: «бизнес-правила держим в коде, а не в промпте» — если правило
    # можно посчитать (сумма > лимита), пусть его считает Python, а не LLM.
    CONFIDENCE_THRESHOLD: float = 0.6

    # Крупная выплата уходит на ручную проверку (андеррайтинг / СБ).
    CLAIM_MANUAL_LIMIT_RUB: int = 100_000

    # --- Стоимость токенов (для сводки) ---
    # Локальные модели бесплатны: оставь нули. Для облачного провайдера
    # впиши цену за 1M токенов из тарифа — сводка посчитает стоимость прогона.
    COST_INPUT_PER_1M: float = 0.0
    COST_OUTPUT_PER_1M: float = 0.0
    COST_CURRENCY: str = "$"

    # --- Хранилище ---
    DB_PATH: Path = Path("data/pipeline.db")
    TRACE_PATH: Path = Path("out/traces.jsonl")
    # Черновики ответов клиентам — по файлу на заявку (копия из БД для человека).
    REPLIES_DIR: Path = Path("replies")

    # --- База знаний и данные клиентов ---
    KB_DIR: Path = Path("knowledge")
    KB_INDEX_PATH: Path = Path("data/kb.faiss")
    KB_CHUNKS_PATH: Path = Path("data/kb_chunks.json")
    KB_TOP_K: int = 3
    CLIENTS_DB_PATH: Path = Path("data/clients.db")


settings = Settings()
