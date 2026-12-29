"""Бизнес-правила: когда заявление нельзя отдавать автоматике.

Здесь нет ни LangChain, ни модели — только Python и Pydantic-модели.
ИНТЕРВЬЮ: это называется «guardrails» / «правила поверх LLM». Модель извлекает
данные, решение принимает код. Такое решение можно объяснить и покрыть тестом —
в отличие от «модель сама решит».
"""

from __future__ import annotations

from .config import settings
from .models import Classification, TicketType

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

    if (
        classification.type in _POLICY_REQUIRED_TYPES
        and not getattr(fields, "policy_number", None)
    ):
        reasons.append("не найден номер полиса")

    # Сверка с базой клиентов: полис должен существовать и действовать.
    facts = payload.get("facts")
    if facts is not None and getattr(fields, "policy_number", None):
        policy = facts.get("policy")
        if policy is None:
            reasons.append("полис не найден в базе")
        elif policy.get("status") != "действует":
            reasons.append(f"полис в статусе «{policy.get('status')}»")
        if facts.get("claim_requested") and not facts.get("claim_found"):
            reasons.append("заявление не найдено в базе")

    if classification.type == TicketType.CLAIM:
        amount = getattr(fields, "damage_amount_rub", None) or 0
        if amount > settings.CLAIM_MANUAL_LIMIT_RUB:
            reasons.append(
                f"сумма ущерба {amount} ₽ выше лимита "
                f"{settings.CLAIM_MANUAL_LIMIT_RUB} ₽ — нужен андеррайтинг"
            )
        if not getattr(fields, "event_date", None):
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
