"""Чтение входящих файлов (.eml / .txt).

Важно: здесь LangChain НЕТ и быть не должно. Это обычный Python: разбор письма,
склейка темы и тела, нормализация, хеш для дедупликации.
ИНТЕРВЬЮ: «LangChain — только для шагов с моделью; парсинг и правила — обычный код»
звучит сильнее, чем «я всё завернул во фреймворк».
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from email import message_from_bytes, policy
from email.utils import parsedate_to_datetime
from pathlib import Path

_WS_RX = re.compile(r"[ \t\u00a0]+")
_BLANK_LINES_RX = re.compile(r"\n{3,}")


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _WS_RX.sub(" ", text)
    text = _BLANK_LINES_RX.sub("\n\n", text)
    return text.strip()


def _normalize_for_hash(text: str) -> str:
    """Регистр и лишние пробелы не должны влиять на дедупликацию."""
    return _WS_RX.sub(" ", text.lower()).strip()


@dataclass(frozen=True)
class IncomingMessage:
    source: str  # имя файла — чтобы в отчёте было видно, откуда заявка
    subject: str
    sender: str
    body: str
    attachments: tuple[str, ...] = ()  # имена вложений, без содержимого
    # Дата получения письма (заголовок Date), ISO: ГГГГ-ММ-ДД.
    # Нужна модели и парсеру дат: «12 декабря» без года человек понимает
    # относительно даты письма, а у модели календаря нет.
    received: str = ""

    @property
    def text(self) -> str:
        """То, что уходит в модель: тема + тело письма."""
        return "\n\n".join(part for part in (self.subject, self.body) if part)

    @property
    def dedupe_key(self) -> str:
        """ИНТЕРВЬЮ: «идемпотентность» — повторная обработка того же письма
        не должна создавать вторую заявку. Ключ считаем по содержимому."""
        return hashlib.sha256(_normalize_for_hash(self.text).encode("utf-8")).hexdigest()


def _extract_body(msg) -> str:  # noqa: ANN001 — email.message.Message
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain":
                try:
                    return str(part.get_content())
                except Exception:  # битая кодировка во вложении — пропускаем
                    continue
        return ""
    try:
        return str(msg.get_content())
    except Exception:
        return ""


def _received(msg) -> str:  # noqa: ANN001 — email.message.Message
    """Дата письма из заголовка Date в виде ГГГГ-ММ-ДД (или пусто)."""
    raw = msg.get("Date")
    if not raw:
        return ""
    try:
        return parsedate_to_datetime(str(raw)).date().isoformat()
    except (TypeError, ValueError):
        return ""


def _extract_attachments(msg) -> tuple[str, ...]:  # noqa: ANN001
    """Имена вложений. Содержимое не читаем: проверять файлы должен человек."""
    names: list[str] = []
    for part in msg.walk():
        filename = part.get_filename()
        if filename:
            names.append(_clean(str(filename)))
    return tuple(names)


def read_message(path: Path) -> IncomingMessage:
    """Прочитать письмо (.eml) или текстовый файл (.txt)."""
    raw = path.read_bytes()

    if path.suffix.lower() == ".eml":
        msg = message_from_bytes(raw, policy=policy.default)
        return IncomingMessage(
            source=path.name,
            subject=_clean(str(msg.get("Subject", "") or "")),
            sender=_clean(str(msg.get("From", "") or "")),
            body=_clean(_extract_body(msg)),
            attachments=_extract_attachments(msg),
            received=_received(msg),
        )

    text = raw.decode("utf-8", errors="replace")
    return IncomingMessage(source=path.name, subject="", sender="", body=_clean(text))


def load_inbox(folder: Path) -> list[IncomingMessage]:
    """Все входящие файлы из папки, по алфавиту."""
    files = sorted(
        p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in {".eml", ".txt"}
    )
    return [read_message(p) for p in files]
