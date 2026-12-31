"""Бизнес-правила: когда заявление нельзя отдавать автоматике.

Здесь нет ни LangChain, ни модели — только Python и Pydantic-модели.
ИНТЕРВЬЮ: это называется «guardrails» / «правила поверх LLM». Модель извлекает
данные, решение принимает код. Такое решение можно объяснить и покрыть тестом —
в отличие от «модель сама решит».
"""

from __future__ import annotations

import re

from .config import settings
from .models import Classification, TicketType

REQUISITES_RX = re.compile(
    r"нов(ые|ых) реквизит|смен(ить|а) реквизит|друг(ой|ие) счёт|"
    r"друг(ая|ую) карт|изменить счёт",
    re.IGNORECASE,
)

_POLICY_REQUIRED_TYPES = {
    TicketType.CLAIM,
    TicketType.STATUS,
    TicketType.POLICY,
    TicketType.COMPLAINT,
}


def finalize(payload: dict) -> dict:
    """Собрать итоговую запись обращения из результатов шагов цепочки.

    На вход — словарь, который накопили шаги LCEL:
    text, source, dedupe_key, classification, fields, reply.
    """
    classification: Classification = payload["classification"]
    fields = payload["fields"]

    reasons: list[str] = []

    if classification.confidence < settings.CONFIDENCE_THRESHOLD:
        reasons.append(
            f"низкая уверенность классификации ({classification.confidence:.2f} "
            f"< {settings.CONFIDENCE_THRESHOLD})"
        )

    facts = payload.get("facts") or {}
    policy_number = getattr(fields, "policy_number", None)
    matched_by_email = facts.get("matched_by") == "email"

    if (
        classification.type in _POLICY_REQUIRED_TYPES
        and not policy_number
        and not matched_by_email
    ):
        reasons.append("не найден номер полиса")

    if facts:
        policy = facts.get("policy")
        if policy_number and policy is None:
            reasons.append("полис не найден в базе")
        elif policy is None and not policy_number and not matched_by_email:
            reasons.append("клиент не идентифицирован")
        if policy and policy.get("status") != "действует":
            reasons.append(f"полис в статусе «{policy.get('status')}»")
        if facts.get("policy_number_mismatch"):
            reasons.append("номер полиса в письме не совпал с базой")
        if facts.get("claim_requested") and not facts.get("claim_found"):
            reasons.append("заявление не найдено в базе")

    attachments = payload.get("attachments") or []
    if attachments:
        # Содержимое файлов не проверяем автоматически: это работа человека.
        reasons.append(f"вложения требуют проверки: {len(attachments)} шт.")

    if REQUISITES_RX.search(str(payload.get("text") or "")):
        # Смена реквизитов — только после проверки личности, не автоответом.
        reasons.append("изменение реквизитов — только через проверку личности")

    if classification.type == TicketType.CLAIM:
        amount = getattr(fields, "damage_amount_rub", None) or 0
        if amount > settings.CLAIM_MANUAL_LIMIT_RUB:
            reasons.append(
                f"сумма ущерба {amount} ₽ выше лимита "
                f"{settings.CLAIM_MANUAL_LIMIT_RUB} ₽ — нужен андеррайтинг"
            )
        # Дата не разобрана или позже письма — это не повод звать сотрудника:
        # клиенту уходит черновик с просьбой уточнить дату (см. `_date_hint`
        # в chain.py). Сотрудника зовём, только если даты в письме нет вовсе.
        if not payload.get("date_issue") and not getattr(fields, "event_date", None):
            reasons.append("не указана дата страхового события")
        if not getattr(fields, "documents_mentioned", None):
            reasons.append("клиент не упомянул ни одного документа")

    if classification.type == TicketType.COMPLAINT:
        # Жалобы всегда идут человеку — это политика компании, а не недоверие к модели.
        reasons.append("жалоба — обязательная ручная обработка")

    if classification.type == TicketType.OTHER:
        reasons.append("тип обращения не распознан")

    reply = str(payload.get("reply") or "").strip()
    if not reply:
        # Модель иногда возвращает пустой ответ (лимит токенов, сбой сервера).
        # Пустой черновик хуже шаблонного: человеку всё равно, но клиенту — нет.
        reply = (
            "Здравствуйте! Ваше обращение принято. Специалист проверит данные "
            "и свяжется с вами."
        )
        reasons.append("модель вернула пустой ответ")

    # Пометки: почему ответ просит клиента что-то уточнить. Автоматику
    # не блокируют (это не manual_reasons), но видны в базе и в файле ответа.
    notes: list[str] = []
    if payload.get("date_issue"):
        notes.append(str(payload["date_issue"]))

    # Происхождение данных: что взято из правил, что из базы клиентов.
    knowledge = payload.get("knowledge") or []
    facts = payload.get("facts") or {}
    db_bits: list[str] = []
    if facts.get("policy"):
        policy = facts["policy"]
        db_bits.append(f"полис {policy['number']} ({policy['status']})")
    for claim in facts.get("claims") or []:
        db_bits.append(f"заявление {claim['number']} ({claim['status']})")

    return {
        "source": payload["source"],
        "dedupe_key": payload["dedupe_key"],
        "type": classification.type.value,
        "confidence": classification.confidence,
        "summary": classification.summary,
        "fields": fields.model_dump(),
        "reply": reply,
        "needs_manual": bool(reasons),
        "manual_reasons": reasons,
        "notes": notes,
        "sources": {
            "kb": [
                {
                    "source": chunk.get("source", ""),
                    "section": chunk.get("section", ""),
                    "score": chunk.get("score"),
                }
                for chunk in knowledge
            ],
            "db": db_bits,
        },
    }
