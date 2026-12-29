# Пайплайн разбора обращений страховой

Петпроект: входящее письмо клиента страховой компании превращается в **структурированную запись** (тип обращения, номер полиса, поля, черновик ответа, решение «автоматически или человеку») и сохраняется в SQLite.
Перед генерацией ответа пайплайн ищет правила в базе знаний (RAG) и достаёт данные по полису и заявлениям из базы данных SQL.

Сделан на **LangChain (LCEL)** с локальной моделью Ollama.
Домен — страхование: заявления о выплате, статусы, вопросы по полису, жалобы.

## Демо

![Как формируется ответ](docs/demo.png)

Схема показывает путь одного обращения: письмо клиента → правила страхования → данные из базы → готовый ответ.
Технический вывод CLI с подсветкой источников — [docs/demo-cli.png](docs/demo-cli.png).

## Почему страхование

По российским обзорам страхование входит в лидеров внедрения ИИ в клиентском сервисе, а контакт-центры и поддержка — самая частая точка применения (75% компаний по исследованию «Инфосистемы Джет» / Smart Ranking).
Обращения по выплатам дают богатый набор полей и правил, на которых видно разницу между «чатом с моделью» и настоящей автоматизацией процесса.

Источники: [НАКЦ/BSS](https://companies.rbc.ru/news/S84pKaFIcv/kak-genii-menyaet-klientskij-servis-issledovanie-nakts-i-bss/),
[TAdviser: рынок агентных ИИ-систем](https://www.tadviser.ru/index.php/%D0%A1%D1%82%D0%B0%D1%82%D1%8C%D1%8F:%D0%A0%D1%8B%D0%BD%D0%BE%D0%BA_%D0%B0%D0%B3%D0%B5%D0%BD%D1%82%D0%BD%D1%8B%D1%85_%D0%98%D0%98-%D1%81%D0%B8%D1%81%D1%82%D0%B5%D0%BC_%D0%A0%D0%BE%D1%81%D1%81%D0%B8%D0%B8._%D0%9E%D0%B1%D0%B7%D0%BE%D1%80_TAdviser),
[TAdviser: рынок ботов](https://www.tadviser.ru/index.php/%D0%A1%D1%82%D0%B0%D1%82%D1%8C%D1%8F:%D0%A0%D0%BE%D1%81%D1%81%D0%B8%D0%B9%D1%81%D0%BA%D0%B8%D0%B9_%D1%80%D1%8B%D0%BD%D0%BE%D0%BA_%D0%B3%D0%BE%D0%BB%D0%BE%D1%81%D0%BE%D0%B2%D1%8B%D1%85_%D0%B8_%D1%87%D0%B0%D1%82-%D0%B1%D0%BE%D1%82%D0%BE%D0%B2._%D0%9E%D0%B1%D0%B7%D0%BE%D1%80_TAdviser).

## Как это работает

```mermaid
flowchart LR
    A[inbox/*.eml, *.txt] --> B[ingest<br/>текст + dedupe_key]
    B --> C[classify<br/>with_structured_output]
    C -->|claim| D1[extract ClaimFields]
    C -->|status| D2[extract StatusFields]
    C -->|policy| D3[extract PolicyFields]
    C -->|complaint| D4[extract ComplaintFields]
    C -->|other| D5[заглушка, без модели]
    D1 & D2 & D3 & D4 & D5 --> E[retrieve<br/>правила, top-k]
    E --> F[lookup<br/>полис и заявления]
    F --> G[draft reply<br/>по фактам и цитатам]
    G --> H[finalize<br/>правила + эскалация]
    H --> I[(SQLite)]
    H --> J[ручная проверка]
```

Шаги:

1. **ingest** — читаем `.eml`/`.txt`, склеиваем тему и тело, считаем хеш содержимого.
2. **classify** — модель определяет тип обращения и уверенность (0–1).
3. **extract** — ветка по типу: своя Pydantic-схема и свой промпт.
4. **retrieve** — поиск в базе знаний по тексту и типу, top-3 раздела правил.
5. **lookup** — полис, клиент и заявления из базы данных SQL по номеру.
6. **reply** — черновик ответа по фактам и цитатам из правил.
7. **finalize** — бизнес-правила: низкая уверенность, нет полиса, полис не найден или не действует, ущерб выше лимита, нет даты события, не упомянуты документы, жалоба → ручная проверка.
8. **store** — запись в SQLite; повторный запуск не создаёт дублей.

## База знаний и данные клиента

Два источника контекста — два разных механизма:

- **Правила** (`knowledge/*.md`, 9 документов) — нечёткий поиск: нарезка по разделам, эмбеддинги `bge-m3`, FAISS-индекс, top-3 в промпт с указанием файла и раздела.
- **Данные клиента** (`data/clients.db`) — точные запросы по номеру полиса: статус, клиент, заявления, суммы.
  Их достаёт код, а не модель.

В выводе CLI видно происхождение: строка `база знаний (документы)` — какие разделы попали в контекст, `база данных SQL` — какие полисы и заявления найдены.

Подготовка демо-данных:

```powershell
python scripts/seed_clients.py    # база клиентов: 7 клиентов, 7 полисов, 3 заявления
python scripts/build_index.py     # индекс базы знаний (нужна Ollama с bge-m3)
python scripts/query_kb.py "какие документы нужны при пожаре"
```

## Где здесь LangChain, а где обычный Python

| LangChain | Обычный Python |
|---|---|
| `ChatOllama` — обёртка модели (`llm.py`) | чтение `.eml` и дедупликация (`ingest.py`) |
| `ChatPromptTemplate` — шаблоны промптов (`chain.py`) | бизнес-правила (`rules.py`) |
| `with_structured_output(Схема)` — типизированный ответ | запись в SQLite (`store.py`) |
| `RunnableBranch` — ветвление по типу | CLI (`cli.py`) |
| `RunnablePassthrough.assign` — накопление результата | eval-счёт (`evals/score.py`) |
| `StrOutputParser`, `JsonOutputParser` — парсинг ответа | поиск по FAISS (`retrieval.py`) |
| `.with_fallbacks([...])` — запасной путь | SQL по ключу (`facts.py`) |
| `RunnableLambda` для шагов `retrieve` и `lookup` | сборка индекса (`scripts/`) |

Главный принцип: **фреймворк нужен только там, где есть модель**;
парсинг, правила и хранение — обычный код, который легко тестировать.

## Модели и провайдеры

Провайдер выбирается переменной `LLM_PROVIDER` в `.env`: `ollama` (по умолчанию) или `ocak`.
Цепочка от этого не меняется — меняется только `llm.py`.

| Провайдер | Модель | Тип / полис / решение | Доп. поля | Время на обращение |
|---|---|---|---|---|
| Ollama | `qwen2.5:7b` (Q4_K_M) | 18/18 · 18/18 · 18/18 | **2 из 10** | 3.5 с |
| Ocak | `Qwen4-35B-A3B-UD-IQ3_XXS` | 18/18 · 18/18 · 18/18 | **10 из 10** | ~11 с (тёплый) |

Замеры 29.12.2026 на локальном железе, eval из 18 обращений (с RAG и данными клиента).
35B точнее на необязательных полях (тип события, номер заявления), но первый запрос после старта сервера — это загрузка модели (5–6 минут), дальше ~11 с на обращение.
7B быстрее (4 с), но теряет поля.

Включить Ocak:

```powershell
# 1) запустить сервер Ocak (ярлык «Ocak» в меню Пуск или ocakd)
# 2) поставить клиент и переключить провайдер
pip install "langchain-openai>=0.2"
# в .env: LLM_PROVIDER=ocak
```

## Запуск

```powershell
git clone https://github.com/Romshtin/inbox-pipeline.git
cd inbox-pipeline
py -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
copy .env.example .env

python scripts/seed_clients.py     # демо-база клиентов
python scripts/build_index.py      # индекс базы знаний (нужна Ollama с bge-m3)

ollama pull qwen2.5:7b     # если модели ещё нет
python -m inbox_pipeline process inbox
python -m inbox_pipeline process inbox --batch   # пачкой через .batch()
```

Результат — в `data/pipeline.db` (таблица `tickets`) и в консоли.

Пример вывода:

```
=== dtp_claim.eml ===
  тип:         claim (уверенность 1.00)
  поля:        {'policy_number': 'ПГ-104573', 'event_type': 'ДТП',
                'event_date': '2026-12-12', 'damage_amount_rub': 85000,
                'documents_mentioned': ['европротокол', 'фотографии повреждений']}
  на проверку: нет
  база знаний (документы): documents.md · Документы по ДТП; osago.md · Сроки рассмотрения
  база данных SQL:         полис ПГ-104573 (действует); заявление З-00231 (на рассмотрении)
  -> сохранено, id=2
```

## Проверка качества

```powershell
pytest                    # юнит-тесты без модели: ingest, dedupe, правила
python evals/score.py     # 18 писем: тип, полис, доп. поля, решение
```

Golden set — `evals/cases.jsonl`.
Метрики намеренно разные: тип обращения (классификация), номер полиса (извлечение), дополнительные поля (тип события, номер заявления) и решение правил.
Скрипт возвращает код 1, если тип не совпал хотя бы в одном кейсе — так его можно ставить в CI.

## Трейсинг

Каждый прогон пишет `out/traces.jsonl`: по каждому письму — шаги `classify`, `extract`, `retrieve`, `lookup`, `reply`, `finalize` с длительностью и расходом токенов.

```json
{"source": "dtp_claim.eml", "event": "chain", "name": "classify", "ok": true, "ms": 1834}
{"source": "dtp_claim.eml", "event": "llm", "ok": true, "tokens": {"input_tokens": 210, "output_tokens": 40}}
```

Это локальная замена LangSmith: тот же механизм callbacks, но без аккаунта и сети.
Позволяет увидеть, какой шаг тормозит и сколько стоит обращение.

В конце прогона CLI печатает сводку:

```
--- Сводка: 4 обращений за 21.7 с ---
  extract     4 вызовов, среднее  9899 мс
  reply       4 вызовов, среднее  4351 мс
  classify    4 вызовов, среднее  1742 мс
  токены:   вход 4818, выход 2031
```

Пакетный режим (`--batch`) запускает обращения параллельно через `Runnable.batch()` и сохраняет порядок.
На локальной видеокарте выигрыш по общему времени есть (4 письма: ~22 с вместо ~60 с последовательно), но латентность каждого вызова растёт — GPU один.
На облачном API выигрыш больше.

## Docker и CI

- `Dockerfile` — образ на `python:3.12-slim`; Ollama на хосте доступна как `host.docker.internal`.
  Сборка проверяется в GitHub Actions (job `docker`).
- `.github/workflows/tests.yml` — pytest и сборка Docker-образа на каждый push.

## Структура

```
src/inbox_pipeline/
├── ingest.py    # файл → текст + dedupe_key
├── llm.py       # ChatOllama / ChatOpenAI
├── chain.py     # LCEL: classify → extract → retrieve → lookup → reply → finalize
├── models.py    # Pydantic-схемы обращений
├── retrieval.py # нарезка, эмбеддинги, FAISS, поиск
├── facts.py     # SQLite: полис, клиент, заявления
├── rules.py     # бизнес-правила «когда человеку»
├── store.py     # SQLite + дедупликация
├── tracing.py   # callbacks → out/traces.jsonl
└── cli.py       # командная строка
knowledge/       # правила страхования (9 документов)
scripts/         # seed_clients, build_index, query_kb, render_demo
evals/           # golden set + score.py
tests/           # юнит-тесты без Ollama
inbox/           # примеры входящих писем
```

## Roadmap

- сравнение на облачном провайдере в том же eval;
- веб-интерфейс для ручной проверки заявок;
- очередь заданий для обработки потока писем.
