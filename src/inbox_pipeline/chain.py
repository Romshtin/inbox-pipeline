"""Ядро проекта: LCEL-цепочка «письмо → тип → поля → черновик ответа → решение».

Читать этот файл сверху вниз — здесь вся «магия» LangChain, которой пугают
на собеседованиях. На деле это конвейер:

    classify → [ветка по типу] extract → reply → finalize

Где LangChain, а где нет:
  * LangChain — каждый шаг, внутри которого вызывается модель (classify,
    extract, reply). Там же — промпты, парсеры, ветвление, fallback.
  * Обычный Python — чтение файла (ingest.py), бизнес-правила (rules.py),
    запись в SQLite (store.py).
"""

from __future__ import annotations

import json
import re
from datetime import date

from langchain_core.output_parsers import JsonOutputParser, StrOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import (
    Runnable,
    RunnableBranch,
    RunnableLambda,
    RunnablePassthrough,
)
from pydantic import BaseModel

from .dates import has_day_word, parse_event_date, parse_reference
from .facts import lookup_facts
from .llm import build_llm, with_schema
from .models import (
    ClaimFields,
    Classification,
    ComplaintFields,
    OtherFields,
    PolicyFields,
    StatusFields,
    TicketType,
)
from .retrieval import get_kb
from .rules import finalize

# ---------------------------------------------------------------------------
# Промпты
# ---------------------------------------------------------------------------

CLASSIFY_SYSTEM = """Ты — оператор страховой компании «ПолисГарант».
Определи тип обращения клиента.

Типы:
- claim — заявление о страховом случае (ДТП, затопление, пожар, кража,
  повреждение имущества), клиент просит выплату;
- status — хочет узнать статус уже поданного заявления или выплаты;
- policy — вопрос по полису: продление, изменение, расторжение, условия;
- complaint — жалуется на сроки, сумму выплаты или отказ;
- other — спам, реклама, не про страхование.

confidence — твоя уверенность в типе от 0 до 1. Если текст двусмысленный,
ставь ниже 0.6. Не завышай: честная низкая уверенность полезнее ошибки."""

CLAIM_SYSTEM = """Извлеки данные из заявления о страховом случае.
Номер полиса — формат: ПГ и шесть цифр. Если номера в тексте нет — null,
не подставляй пример.
Дату события приводи к формату ГГГГ-ММ-ДД. Дату могут написать словами
(19 декабря, 12-ого декабря, 12го декабря) или цифрами (19.12, 19.12.2026) —
всё равно верни ГГГГ-ММ-ДД.
Дата получения письма дана отдельно («Письмо получено»). Если год события
не назван, бери год даты письма; если такой день ещё не наступил — прошлый год.
Сумму указывай только если клиент назвал её явно, в рублях.
Если событие названо словами (ДТП, затопление, пожар, кража) — обязательно
заполни event_type, это не необязательное поле.
В documents_mentioned перечисли все документы, которые клиент упомянул
(европротокол, справка ГИБДД, акт управляющей компании, фото повреждений).
Не более пяти пунктов, без повторов. Если документы не упомянуты — оставь
список пустым, не придумывай их.
Не выдумывай: чего нет в тексте — null."""

STATUS_SYSTEM = """Извлеки данные из вопроса о статусе заявления.
Не выдумывай: чего нет в тексте — null."""

POLICY_SYSTEM = """Извлеки данные из вопроса по полису.
Не выдумывай: чего нет в тексте — null."""

COMPLAINT_SYSTEM = """Извлеки данные из жалобы клиента страховой компании.
Не выдумывай: чего нет в тексте — null."""

REPLY_SYSTEM = """Ты — оператор страховой компании «ПолисГарант».
Напиши короткий вежливый ответ клиенту на русском: 2–4 предложения.

Тебе даны два источника:
- КОНТЕКСТ — выдержки из правил страхования с указанием файла и раздела;
- ФАКТЫ — данные из базы: полис, клиент, заявления, суммы.

Правила:
- опирайся только на КОНТЕКСТ и ФАКТЫ, не выдумывай;
- статусы и суммы бери из ФАКТОВ дословно; если в ФАКТАХ данных нет —
  скажи, что вопрос передан специалисту, и не догадывайся;
- при ссылке на правило называй раздел коротко: «по правилам, раздел
  "Сроки рассмотрения"»;
- заявление (claim): подтверди приём и перечисли недостающие документы
  только по типу события из КОНТЕКСТА; не придумывай подробностей дела;
- если в письме есть вложения: подтверди их получение и сообщи, что проверку
  проведёт специалист; не проси документы, которые уже приложены;
- если клиента не удалось найти (нет номера полиса и нет совпадения по email),
  попроси прислать номер полиса или заявления; не выдумывай данные;
- имя клиента бери только из ФАКТОВ (поле client); не вытаскивай имя
  из подписи, темы или адреса почты; если имени нет — «Здравствуйте!»;
- не пиши «комплект документов»; формулируй так: «для рассмотрения заявки
  нужны …» или «чтобы перейти к решению, нужны …»;
- жалоба: извинись и сообщи, что обращение передано руководителю отдела
  урегулирования убытков;
- не по теме: коротко скажи, что не можем помочь по этому вопросу;
- если в «Дата для уточнения» указана проблема с датой события — вежливо
  попроси клиента уточнить число, месяц и год события; свою дату не называй.

Не обещай суммы и сроки, которых нет в данных.
Не упоминай, что ты ИИ или бот."""

# Хвост для запасного, «голого JSON» пути.
JSON_SUFFIX = """

Верни ТОЛЬКО JSON по схеме ниже. Без markdown-обёрток, без пояснений.
Схема:
{schema_hint}"""


def _schema_hint(schema: type[BaseModel]) -> str:
    """JSON-схема Pydantic-модели — её модель читает как инструкцию по формату."""
    return json.dumps(schema.model_json_schema(), ensure_ascii=False, indent=2)


# Точечный запрос к модели, когда код не смог разобрать дату: опечатки
# («12 декбря») и нестандартные формы код не лечит, а модель понимает по смыслу.
DATE_FIX_SYSTEM = """Ты приводишь дату события из письма клиента к формату ГГГГ-ММ-ДД.
В письме бывают опечатки и нестандартные записи: «12 декбря», «12 декбаря»,
«двеннадцатое декабря», «12-ого декобря».
Восстанови дату по смыслу. Если дата невозможна (например, 32 декабря) или её
нельзя понять — верни ровно слово null.
Ответь только датой ГГГГ-ММ-ДД или словом null, без пояснений."""

DATE_FIX_PROMPT = ChatPromptTemplate.from_messages(
    [
        ("system", DATE_FIX_SYSTEM),
        (
            "human",
            (
                "Дата из письма: «{value}»\n"
                "Письмо получено: {received}\n"
                "Сегодня: {today}"
            ),
        ),
    ]
)


# ---------------------------------------------------------------------------
# Шаг с моделью + страховка
# ---------------------------------------------------------------------------


def _structured_step(
    llm: Runnable,
    system: str,
    schema: type[BaseModel],
    step_name: str | None = None,
) -> Runnable:
    """Один шаг «промпт → модель → объект Python по схеме».

    LANGCHAIN: `with_structured_output(Схема)` — главная вещь, которую спрашивают.
    Модель просят вернуть JSON, совпадающий с Pydantic-схемой (через function/tool
    calling или JSON-режим), и LangChain сам превращает ответ в объект `schema`.

    ИНТЕРВЬЮ: «structured output» = типизированный ответ вместо строки; следующий
    шаг получает проверенные поля, а не текст, который надо угадывать регулярками.
    """
    prompt = ChatPromptTemplate.from_messages(
        [
            ("system", system),
            ("human", "Письмо получено: {received}\n\n{text}"),
        ]
    )

    # Дата письма нужна модели: без неё «12 декабря» она разрешает по своим
    # представлениям о «сегодня» — а они устаревшие. Если даты нет (txt-файл
    # без заголовка Date), честно говорим «не указано».
    with_received = RunnablePassthrough.assign(
        received=lambda payload: payload.get("received") or "не указано"
    )

    primary = with_received | prompt | with_schema(llm, schema)
    if step_name:
        # Метка для трейсера: она должна стоять на самой цепочке, иначе
        # обёртка with_fallbacks перекроет имя.
        primary = primary.with_config(
            run_name=step_name, metadata={"step": step_name}
        )

    # LANGCHAIN: запасной путь. Локальные модели иногда не умеют tool calling
    # или возвращают JSON не по схеме. Тогда просим голый JSON, парсим
    # JsonOutputParser'ом и валидируем Pydantic'ом.
    # ИНТЕРВЬЮ: «`.with_fallbacks([...])` — если основной путь упал, идём по
    # резервному»; это стандартная прод-страховка, а не костыль.
    json_prompt = ChatPromptTemplate.from_messages(
        [
            ("system", system + JSON_SUFFIX),
            ("human", "Письмо получено: {received}\n\n{text}"),
        ]
    ).partial(schema_hint=_schema_hint(schema))

    fallback = (
        with_received
        | json_prompt
        | llm
        | JsonOutputParser()
        | RunnableLambda(schema.model_validate)
    )

    return primary.with_fallbacks([fallback])


def _is(ticket_type: TicketType):
    """Условие для ветвления: у нас уже есть classification — сверяем тип."""
    return lambda payload: payload["classification"].type == ticket_type


def _retrieve(payload: dict) -> list[dict]:
    """RAG-шаг: ищем в базе знаний куски, релевантные письму и типу."""
    # Спам и «не про страхование»: правила страхования к такому письму
    # отношения не имеют. Не тратим эмбеддинг и поиск по FAISS впустую.
    if payload["classification"].type == TicketType.OTHER:
        return []
    kb = get_kb()
    if kb is None:
        return []
    return kb.search(f"{payload['classification'].type.value}. {payload['text']}")


def _lookup(payload: dict) -> dict:
    """Точный запрос в базу: по номеру полиса, иначе по email отправителя."""
    # Для other искать нечего: ни полиса, ни заявления там быть не может.
    if payload["classification"].type == TicketType.OTHER:
        return {}
    fields = payload["fields"]
    return lookup_facts(
        getattr(fields, "policy_number", None),
        getattr(fields, "claim_number", None),
        payload.get("sender"),
    )


_ISO_ANSWER_RX = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)")
_WORD_DATE_SHAPE_RX = re.compile(
    r"(?<!\d)\d{1,2}(?:\s*[-‑–]?\s*(?:ого|го|ое|е))?\s+[а-я]+", re.IGNORECASE
)


def _looks_like_word_date(value: str) -> bool:
    """Похоже ли на дату словами — только такие значения чинит модель.

    Числовые формы («12.13.2026») код разбирает сам; если не разобрал, значит
    дата невозможна, и догадка модели тут опаснее ошибки.
    """
    text = str(value or "")
    return bool(_WORD_DATE_SHAPE_RX.search(text)) or has_day_word(text)


def _consistent_with_raw(value: str, parsed: date) -> bool:
    """Модель не должна менять число и год, которые человек написал явно.

    «32 декабря» → модель вернула 2 декабря? Число не совпало — не верим
    такой починке и отправляем обращение человеку.
    """
    day_match = re.search(r"(?<!\d)(\d{1,2})(?!\d)", str(value))
    if day_match and int(day_match.group(1)) != parsed.day:
        return False
    year_match = re.search(r"(?<!\d)(\d{4})(?!\d)", str(value))
    return not (year_match and int(year_match.group(1)) != parsed.year)


def _repair_with_model(llm: Runnable, value: str, reference: date) -> date | None:
    """Один короткий запрос «приведи дату к ISO» — без повторов и циклов."""
    answer = llm.invoke(
        DATE_FIX_PROMPT.format_messages(
            value=value,
            received=reference.isoformat(),
            today=date.today().isoformat(),
        )
    )
    text = str(getattr(answer, "content", answer))
    match = _ISO_ANSWER_RX.search(text)
    if not match:
        return None
    try:
        parsed = date.fromisoformat(match.group(0))
    except ValueError:
        return None
    return parsed if _consistent_with_raw(value, parsed) else None


def _resolve_event_date(payload: dict, repair=None) -> dict:
    """Привести дату события к ISO кодом, а не надеждой на формат модели.

    Модель может вернуть «19 декабря», «12-ого декабря», «19.12» — человеку
    понятно, а колонке в SQLite нет. Опечатку («12 декбря») код не лечит:
    даёт модели один шанс восстановить дату по смыслу (`repair`). Если и это
    не вышло, поле обнуляется, а черновик ответа просит клиента уточнить дату
    (`_date_hint`) — сотрудника не зовём.
    """
    fields = payload.get("fields")
    value = getattr(fields, "event_date", None)
    if not value:
        return payload

    reference = parse_reference(payload.get("received"))
    parsed = parse_event_date(value, reference)

    if parsed is None and repair is not None and _looks_like_word_date(value):
        parsed = repair(value, reference)

    if parsed is None:
        payload["date_issue"] = f"дата события не распознана: «{value}»"
        payload["fields"] = fields.model_copy(update={"event_date": None})
        return payload

    iso = parsed.isoformat()
    if parsed > reference:
        # Событие не может случиться после письма: скорее всего, модель
        # ошиблась с годом. Дату показываем человеку, но автоматике не отдаём.
        payload["date_issue"] = (
            f"дата события {iso} позже даты письма {reference.isoformat()}"
        )
    payload["fields"] = fields.model_copy(update={"event_date": iso})
    return payload


def _format_context(chunks: list[dict]) -> str:
    if not chunks:
        return "нет данных"
    return "\n\n".join(
        f"[{chunk['source']} · {chunk['section']}]\n{chunk['text']}" for chunk in chunks
    )


def _date_hint(payload: dict) -> str:
    """Подсказка в промпт ответа: если с датой беда, клиента просят уточнить."""
    issue = str(payload.get("date_issue") or "")
    if "не распознана" in issue:
        return "дата события написана неразборчиво — её не удалось определить"
    if "позже даты письма" in issue:
        return "дата события позже даты письма — возможно, клиент ошибся с годом"
    return "нет"


def _reply_step(llm: Runnable) -> Runnable:
    """Черновик ответа клиенту на основе правил (RAG) и данных из базы."""
    prompt = ChatPromptTemplate.from_messages(
        [
            ("system", REPLY_SYSTEM),
            (
                "human",
                "Письмо клиента:\n{text}\n\n"
                "Тип: {ticket_type}\n"
                "Извлечённые поля: {fields}\n\n"
                "Вложения: {attachments}\n\n"
                "КОНТЕКСТ (документы):\n{context}\n\n"
                "ФАКТЫ (база):\n{facts}\n\n"
                "Дата для уточнения: {date_hint}",
            ),
        ]
    )
    # Готовим переменные для промпта из того, что накопили предыдущие шаги.
    return (
        RunnablePassthrough.assign(
            ticket_type=lambda p: p["classification"].type.value,
            fields=lambda p: p["fields"].model_dump_json(ensure_ascii=False),
            attachments=lambda p: ", ".join(p.get("attachments") or []) or "нет",
            context=lambda p: _format_context(p.get("knowledge") or []),
            facts=lambda p: json.dumps(p.get("facts") or {}, ensure_ascii=False),
            date_hint=lambda p: _date_hint(p),
        )
        | prompt
        | llm
        | StrOutputParser()  # LANGCHAIN: StrOutputParser — AIMessage → строка
    )


# ---------------------------------------------------------------------------
# Сборка пайплайна
# ---------------------------------------------------------------------------


def build_pipeline(llm: Runnable | None = None) -> Runnable:
    """Собрать всю цепочку. `llm` можно подменить — удобно для тестов."""
    llm = llm or build_llm()

    classify = _structured_step(llm, CLASSIFY_SYSTEM, Classification, "classify")

    # LANGCHAIN: RunnableBranch — ветвление, как if/elif.
    # ИНТЕРВЬЮ: «в LangChain цепочка не обязана быть линейной: RunnableBranch
    # ветвит по условию, RunnableParallel запускает шаги параллельно. Циклы,
    # состояние и паузы на человека — это уже LangGraph, а не chain».
    extract = RunnableBranch(
        (
            _is(TicketType.CLAIM),
            _structured_step(llm, CLAIM_SYSTEM, ClaimFields, "extract"),
        ),
        (
            _is(TicketType.STATUS),
            _structured_step(llm, STATUS_SYSTEM, StatusFields, "extract"),
        ),
        (
            _is(TicketType.POLICY),
            _structured_step(llm, POLICY_SYSTEM, PolicyFields, "extract"),
        ),
        (
            _is(TicketType.COMPLAINT),
            _structured_step(llm, COMPLAINT_SYSTEM, ComplaintFields, "extract"),
        ),
        # default — спам и всё неопознанное: модель не зовём вовсе.
        RunnableLambda(lambda _payload: OtherFields()),
    )

    reply = _reply_step(llm)

    # LANGCHAIN: LCEL (LangChain Expression Language) — запись цепочки через `|`.
    # Каждый элемент справа от `|` получает выход предыдущего. Все элементы —
    # Runnable, поэтому у цепочки тоже есть `.invoke()`, `.batch()`, `.stream()`.
    #
    # RunnablePassthrough.assign(key=step) — «добавь к словарю новый ключ,
    # посчитанный шагом, остальное пропусти как есть». Так по шагам накапливается
    # результат, и каждый следующий шаг видит всё, что собрали раньше.
    #
    # ИНТЕРВЬЮ: «LCEL — декларативная композиция; цепочка сама поддерживает
    # batch, streaming и async, потому что это Runnable, а не набор функций».
    return (
        RunnablePassthrough.assign(
            classification=classify.with_config(
                run_name="classify", metadata={"step": "classify"}
            )
        )
        | RunnablePassthrough.assign(
            fields=extract.with_config(run_name="extract", metadata={"step": "extract"})
        )
        | RunnableLambda(
            # repair — один точечный вызов модели, только если код не разобрал
            # дату, написанную словами (опечатка в месяце и т.п.).
            lambda payload: _resolve_event_date(
                payload,
                lambda value, reference: _repair_with_model(llm, value, reference),
            )
        ).with_config(run_name="dates", metadata={"step": "dates"})
        | RunnablePassthrough.assign(
            knowledge=RunnableLambda(_retrieve).with_config(
                run_name="retrieve", metadata={"step": "retrieve"}
            )
        )
        | RunnablePassthrough.assign(
            facts=RunnableLambda(_lookup).with_config(
                run_name="lookup", metadata={"step": "lookup"}
            )
        )
        | RunnablePassthrough.assign(
            reply=reply.with_config(run_name="reply", metadata={"step": "reply"})
        )
        | RunnableLambda(finalize).with_config(
            run_name="finalize", metadata={"step": "finalize"}
        )
    )
