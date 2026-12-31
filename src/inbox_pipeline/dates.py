"""Разбор даты события: «19 декабря», «12-ого декабря», «двенадцатое декабря».

LangChain здесь нет — это детерминированный код. Модель возвращает дату в той
форме, в какой её написал человек, а приводить её к ISO должен код: иначе
в базе окажется «19 декабря» рядом с «2026-12-12», и по колонке нельзя ни
отсортировать, ни отфильтровать.

Разбор в два прохода:
  1. Свой парсер — русские порядковые формы («12-ого», «12го», «двенадцатое
     декабря») и обычные числовые. `dateparser` такие формы не понимает.
  2. `dateparser` — только относительные выражения («два дня назад», «неделю
     назад»), которые регулярками не перечислить. Зовём его узко: лишь когда
     в значении есть явный маркер относительности, иначе он разберёт даже
     голое «12» как дату.

Ключевая мысль: у модели нет календаря. Год, который человек подразумевает
(«12 декабря» — значит, в этом году), модель угадывает. Поэтому дата письма
(`received`) код передаёт сюда как точку отсчёта.

ИНТЕРВЬЮ: «дату нормализует код, а не модель — модель только находит её в тексте;
если год не назван, он разрешается относительно даты письма, а не "текущего года"».
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

import dateparser

_MONTHS = {
    "января": 1,
    "январь": 1,
    "февраля": 2,
    "февраль": 2,
    "марта": 3,
    "март": 3,
    "апреля": 4,
    "апрель": 4,
    "мая": 5,
    "май": 5,
    "июня": 6,
    "июнь": 6,
    "июля": 7,
    "июль": 7,
    "августа": 8,
    "август": 8,
    "сентября": 9,
    "сентябрь": 9,
    "октября": 10,
    "октябрь": 10,
    "ноября": 11,
    "ноябрь": 11,
    "декабря": 12,
    "декабрь": 12,
}

# Дни словами: «двенадцатое декабря», «первого января», «двадцать первое мая».
_UNIT_DAY_WORDS = {
    1: ("первое", "первого"),
    2: ("второе", "второго"),
    3: ("третье", "третьего"),
    4: ("четвертое", "четвертого", "четвёртое", "четвёртого"),
    5: ("пятое", "пятого"),
    6: ("шестое", "шестого"),
    7: ("седьмое", "седьмого"),
    8: ("восьмое", "восьмого"),
    9: ("девятое", "девятого"),
    10: ("десятое", "десятого"),
    11: ("одиннадцатое", "одиннадцатого"),
    12: ("двенадцатое", "двенадцатого"),
    13: ("тринадцатое", "тринадцатого"),
    14: ("четырнадцатое", "четырнадцатого"),
    15: ("пятнадцатое", "пятнадцатого"),
    16: ("шестнадцатое", "шестнадцатого"),
    17: ("семнадцатое", "семнадцатого"),
    18: ("восемнадцатое", "восемнадцатого"),
    19: ("девятнадцатое", "девятнадцатого"),
    20: ("двадцатое", "двадцатого"),
    30: ("тридцатое", "тридцатого"),
}

_DAY_WORDS: dict[str, int] = {}
for _number, _forms in _UNIT_DAY_WORDS.items():
    for _form in _forms:
        _DAY_WORDS[_form] = _number
for _tens, _prefix in ((20, "двадцать"), (30, "тридцать")):
    for _unit in range(1, 10):
        for _form in _UNIT_DAY_WORDS[_unit]:
            _DAY_WORDS[f"{_prefix} {_form}"] = _tens + _unit

_DAY_PATTERN = "|".join(
    re.escape(phrase) for phrase in sorted(_DAY_WORDS, key=len, reverse=True)
)

# ГГГГ-ММ-ДД
_ISO_RX = re.compile(r"(?<!\d)(?P<y>\d{4})-(?P<m>\d{1,2})-(?P<d>\d{1,2})(?!\d)")
# ДД.ММ.ГГГГ / ДД.ММ.ГГГГ / ДД.ММ (год необязателен)
_DMY_RX = re.compile(
    r"(?<!\d)(?P<d>\d{1,2})[.\-/](?P<m>\d{1,2})(?:[.\-/](?P<y>\d{4}|\d{2}))?(?!\d)"
)
# 12 декабря, 12-го декабря, 12-ого декабря, 12ого декабря, 12го декабря,
# 12-е декабря, «12 декабря 2026»
_WORD_RX = re.compile(
    r"(?<!\d)(?P<d>\d{1,2})(?:\s*[-‑–]?\s*(?:ого|го|ое|е))?"
    r"\s+(?P<m>[а-я]+)"
    r"(?:\s+(?P<y>\d{4}))?"
)
# «двенадцатое декабря», «двадцать первое декабря 2026»
_SPELLED_RX = re.compile(
    rf"(?P<d>{_DAY_PATTERN})\s+(?P<m>[а-я]+)(?:\s+(?P<y>\d{{4}}))?"
)

def has_day_word(text: str) -> bool:
    """Есть ли в значении день, написанный словом («двенадцатое»)."""
    text = str(text or "").lower()
    return any(word in text for word in _DAY_WORDS)


_RELATIVE = {"позавчера": 2, "вчера": 1, "сегодня": 0}
# Маркеры, при которых имеет смысл отдавать значение dateparser'у.
_RELATIVE_HINT_RX = re.compile(
    r"\b(назад|через|прошл\w*|позапрошл\w*|будущ\w*)", re.IGNORECASE
)


def _build(day: int, month: int, year: int | None, reference: date) -> date | None:
    """Собрать дату; без года — ближайшее прошлое относительно даты письма."""
    try:
        if year is not None:
            return date(year, month, day)
        candidate = date(reference.year, month, day)
        if candidate > reference:
            # Письмо от 3 января про «28 декабря» — это прошлый год.
            candidate = date(reference.year - 1, month, day)
        return candidate
    except ValueError:  # 31 февраля, 29 февраля в невисокосный год
        return None


def _parse_with_dateparser(text: str, reference: date) -> date | None:
    """Второй проход: относительные выражения вроде «два дня назад»."""
    if not _RELATIVE_HINT_RX.search(text):
        # Без явного «назад/через/прошлый» dateparser разберёт и голое «12»
        # как дату — это хуже, чем честное «не распознано».
        return None
    parsed = dateparser.parse(
        text,
        languages=["ru"],
        settings={
            "RELATIVE_BASE": datetime.combine(reference, datetime.min.time()),
            "PREFER_DATES_FROM": "past",
            "DATE_ORDER": "DMY",
        },
    )
    return parsed.date() if parsed else None


def parse_event_date(value: str | None, reference: date | None = None) -> date | None:
    """Разобрать дату события. `reference` — дата письма (по умолчанию сегодня)."""
    if not value:
        return None

    text = str(value).strip().lower()
    reference = reference or date.today()

    for word, days in _RELATIVE.items():
        if re.search(rf"\b{word}\b", text):
            return reference - timedelta(days=days)

    match = _ISO_RX.search(text)
    if match:
        return _build(int(match["d"]), int(match["m"]), int(match["y"]), reference)

    match = _DMY_RX.search(text)
    if match:
        year = None
        if match["y"]:
            year = int(match["y"])
            if year < 100:  # 19.12.26 → 2026
                year += 2000
        return _build(int(match["d"]), int(match["m"]), year, reference)

    for match in _WORD_RX.finditer(text):
        month = _MONTHS.get(match["m"])
        if month:
            year = int(match["y"]) if match["y"] else None
            return _build(int(match["d"]), month, year, reference)

    for match in _SPELLED_RX.finditer(text):
        month = _MONTHS.get(match["m"])
        if month:
            year = int(match["y"]) if match["y"] else None
            return _build(_DAY_WORDS[match["d"]], month, year, reference)

    return _parse_with_dateparser(text, reference)


def parse_reference(value: str | None) -> date:
    """Дата письма из заголовка Date (ISO). Если её нет — сегодняшний день."""
    if value:
        try:
            return date.fromisoformat(str(value)[:10])
        except ValueError:
            pass
    return date.today()
