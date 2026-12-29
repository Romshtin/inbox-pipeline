"""Pydantic-схемы страховых обращений: то, что модель обязана вернуть «структурой».

ИНТЕРВЬЮ: «structured output» = модель возвращает не свободный текст, а JSON,
совпадающий со схемой. В LangChain это `модель.with_structured_output(Схема)`.
Описания полей (`description`) модель тоже видит и по ним понимает, что куда класть.
"""

from __future__ import annotations

import re
from enum import Enum

from pydantic import BaseModel, Field, field_validator

# Номера в демо-домене страховой «ПолисГарант»: ПГ-104573, заявление З-00231.
POLICY_RX = re.compile(r"ПГ-\d{6}", re.IGNORECASE)
CLAIM_RX = re.compile(r"З-\d{5}", re.IGNORECASE)
DATE_DMY_RX = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})")


class TicketType(str, Enum):
    """Тип обращения. Enum, а не строка, — чтобы модель физически не могла
    написать «claimm» и проскочить дальше по пайплайну."""

    CLAIM = "claim"  # заявление о страховом случае / выплате
    STATUS = "status"  # статус уже поданного заявления
    POLICY = "policy"  # вопрос по полису: продление, изменение, расторжение
    COMPLAINT = "complaint"  # жалоба на сроки, сумму или отказ
    OTHER = "other"  # спам, реклама, не про страхование


class Classification(BaseModel):
    """Шаг 1: что это за обращение."""

    type: TicketType = Field(description="Тип обращения клиента")
    confidence: float = Field(
        ge=0.0,
        le=1.0,
        description="Уверенность в типе от 0 до 1. Если непонятно — ниже 0.6",
    )
    summary: str = Field(description="Одна короткая фраза: суть обращения")


class _WithPolicy(BaseModel):
    """Общая часть схем: номер полиса."""

    policy_number: str | None = Field(
        default=None,
        description=(
            "Номер полиса, только если он явно написан в тексте. "
            "Формат: две буквы, дефис, шесть цифр. Если номера нет — null, "
            "не подставляй пример."
        ),
    )

    @field_validator("policy_number")
    @classmethod
    def _normalize_policy(cls, value: str | None) -> str | None:
        # Модель может вернуть «полис пг-104573.» — вытаскиваем номер регуляркой.
        if not value:
            return None
        match = POLICY_RX.search(value)
        return match.group(0).upper() if match else None


class _WithClaimNumber(BaseModel):
    claim_number: str | None = Field(
        default=None,
        description=(
            "Номер заявления, только если он явно написан в тексте. "
            "Формат: буква З, дефис, пять цифр. Если номера нет — null, "
            "не подставляй пример."
        ),
    )

    @field_validator("claim_number")
    @classmethod
    def _normalize_claim(cls, value: str | None) -> str | None:
        if not value:
            return None
        match = CLAIM_RX.search(value)
        return match.group(0).upper() if match else None


class ClaimFields(_WithPolicy):
    """Шаг 2, ветка «заявление о страховом случае»."""

    event_type: str | None = Field(
        default=None,
        description="Тип события: ДТП, затопление, пожар, кража, повреждение имущества",
    )
    event_date: str | None = Field(
        default=None,
        description="Дата события в формате ГГГГ-ММ-ДД. Если не названа — null",
    )
    damage_amount_rub: int | None = Field(
        default=None,
        description="Сумма ущерба или требуемая выплата в рублях, если названа. Иначе null",
    )
    documents_mentioned: list[str] = Field(
        default_factory=list,
        description=(
            "Документы, которые клиент упомянул: европротокол, справка ГИБДД, "
            "акт управляющей компании, фото повреждений и т.п. Если ничего — пустой список"
        ),
    )

    @field_validator("documents_mentioned")
    @classmethod
    def _clean_documents(cls, value: list[str]) -> list[str]:
        # Локальные модели любят повторять один и тот же пункт десятки раз
        # и дописывать «на всякий случай». Оставляем уникальные, максимум пять.
        seen: set[str] = set()
        cleaned: list[str] = []
        for item in value:
            text = str(item).strip().strip(".,;")
            key = text.lower()
            if not text or key in seen:
                continue
            seen.add(key)
            cleaned.append(text)
            if len(cleaned) >= 5:
                break
        return cleaned

    @field_validator("event_date")
    @classmethod
    def _normalize_date(cls, value: str | None) -> str | None:
        # Модель часто отдаёт 12.12.2026 — приводим к ISO, чтобы даты были сравнимы.
        if not value:
            return None
        match = DATE_DMY_RX.search(value)
        if match:
            day, month, year = match.groups()
            return f"{year}-{month}-{day}"
        return value


class StatusFields(_WithPolicy, _WithClaimNumber):
    """Шаг 2, ветка «статус заявления»."""

    question: str = Field(description="Что именно клиент хочет узнать про статус")


class PolicyFields(_WithPolicy):
    """Шаг 2, ветка «вопрос по полису»."""

    request: str = Field(
        description="Что хочет сделать клиент: продлить, изменить, расторгнуть, узнать условия",
    )
    question: str = Field(description="Вопрос клиента в одном предложении")


class ComplaintFields(_WithPolicy, _WithClaimNumber):
    """Шаг 2, ветка «жалоба»."""

    what_happened: str = Field(description="На что жалуется клиент, по его словам")


class OtherFields(BaseModel):
    """Заглушка для спама: модель здесь не нужна."""

    note: str = "не относится к страховым услугам"
