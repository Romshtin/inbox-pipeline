"""Юнит-тесты ядра: разбор файлов, дедупликация, бизнес-правила.

Модель здесь не нужна — тесты идут без Ollama и проверяют то, что должно
работать детерминированно. ИНТЕРВЬЮ: «LLM-шаги тестируем eval-набором,
а обычный код — юнит-тестами» — это правильный ответ на вопрос
«как вы тестируете LLM-приложение».
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest

from inbox_pipeline import chain
from inbox_pipeline.dates import parse_event_date
from inbox_pipeline.ingest import IncomingMessage, read_message
from inbox_pipeline.models import (
    ClaimFields,
    Classification,
    ComplaintFields,
    OtherFields,
    PolicyFields,
    StatusFields,
    TicketType,
)
from inbox_pipeline.rules import finalize
from inbox_pipeline.store import connect, save_reply, save_ticket
from inbox_pipeline.tracing import JsonlTracer

INBOX = Path(__file__).resolve().parent.parent / "inbox"


def _payload(classification: Classification, fields, reply: str = "Здравствуйте!") -> dict:
    return {
        "text": "текст",
        "source": "test.eml",
        "dedupe_key": "dedupe",
        "classification": classification,
        "fields": fields,
        "reply": reply,
    }


# --- ingest ---------------------------------------------------------------


def test_dedupe_key_ignores_case_and_spaces() -> None:
    first = IncomingMessage(source="a", subject="Где полис", sender="", body="Полис  ПГ-104573")
    second = IncomingMessage(source="b", subject="где полис", sender="", body="полис пг-104573")
    assert first.dedupe_key == second.dedupe_key


def test_read_eml(tmp_path: Path) -> None:
    path = tmp_path / "letter.eml"
    path.write_bytes(
        (
            "From: Клиент <c@example.com>\n"
            "Subject: Вопрос по полису\n"
            "MIME-Version: 1.0\n"
            'Content-Type: text/plain; charset="utf-8"\n'
            "\n"
            "Здравствуйте, полис ПГ-330915.\n"
        ).encode("utf-8")
    )

    message = read_message(path)

    assert message.subject == "Вопрос по полису"
    assert "ПГ-330915" in message.body
    assert "ПГ-330915" in message.text


def test_read_eml_takes_received_date(tmp_path: Path) -> None:
    path = tmp_path / "letter.eml"
    path.write_bytes(
        (
            "From: Клиент <c@example.com>\n"
            "Subject: ДТП\n"
            "Date: Mon, 29 Dec 2026 10:22:00 +0300\n"
            "MIME-Version: 1.0\n"
            'Content-Type: text/plain; charset="utf-8"\n'
            "\n"
            "12 декабря попал в ДТП.\n"
        ).encode("utf-8")
    )

    message = read_message(path)

    assert message.received == "2026-12-29"
    # Дата письма — не часть текста: модель получает её отдельным полем.
    assert "2026-12-29" not in message.text


def test_read_attachments(tmp_path: Path) -> None:
    path = tmp_path / "letter.eml"
    path.write_bytes(
        (
            "From: Клиент <c@example.com>\n"
            "Subject: Документы\n"
            "MIME-Version: 1.0\n"
            'Content-Type: multipart/mixed; boundary="B"\n'
            "\n"
            "--B\n"
            'Content-Type: text/plain; charset="utf-8"\n'
            "\n"
            "Досылаю документы.\n"
            "\n"
            "--B\n"
            "Content-Type: application/pdf\n"
            'Content-Disposition: attachment; filename="scan.pdf"\n'
            "\n"
            "data\n"
            "--B--\n"
        ).encode("utf-8")
    )

    message = read_message(path)

    assert message.attachments == ("scan.pdf",)


# --- store ----------------------------------------------------------------


def test_store_deduplicates(tmp_path: Path) -> None:
    conn = connect(tmp_path / "db.sqlite")
    classification = Classification(type=TicketType.POLICY, confidence=0.9, summary="продление")
    from inbox_pipeline.models import PolicyFields

    result = finalize(_payload(classification, PolicyFields(policy_number="ПГ-330915",
                                                           request="продлить",
                                                           question="как?")))

    first_id = save_ticket(conn, result)
    second_id = save_ticket(conn, result)

    assert first_id is not None
    assert second_id is None  # дубликат отсечён UNIQUE-индексом
    assert conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 1


def test_store_migrates_old_db_and_keeps_notes(tmp_path: Path) -> None:
    db = tmp_path / "old.db"
    legacy = sqlite3.connect(db)
    legacy.executescript(
        "CREATE TABLE tickets ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " dedupe_key TEXT NOT NULL UNIQUE, source TEXT NOT NULL,"
        " ticket_type TEXT NOT NULL, confidence REAL NOT NULL,"
        " needs_manual INTEGER NOT NULL, manual_reasons TEXT NOT NULL,"
        " fields_json TEXT NOT NULL, reply TEXT NOT NULL,"
        " created_at TEXT NOT NULL DEFAULT (datetime('now')));"
    )
    legacy.commit()
    legacy.close()

    conn = connect(db)  # миграция добавляет notes_json в старую базу
    classification = Classification(
        type=TicketType.POLICY, confidence=0.95, summary="продление"
    )
    payload = _payload(
        classification,
        PolicyFields(policy_number="ПГ-330915", request="продлить", question="как?"),
    )
    payload["date_issue"] = "дата события не распознана: «давно»"

    save_ticket(conn, finalize(payload))

    row = conn.execute("SELECT notes_json FROM tickets").fetchone()
    assert json.loads(row[0]) == ["дата события не распознана: «давно»"]


# --- rules ----------------------------------------------------------------


def test_small_claim_with_documents_is_auto() -> None:
    classification = Classification(type=TicketType.CLAIM, confidence=0.9, summary="ДТП")
    fields = ClaimFields(
        policy_number="ПГ-104573",
        event_type="ДТП",
        event_date="12.12.2026",
        damage_amount_rub=85_000,
        documents_mentioned=["европротокол"],
    )

    result = finalize(_payload(classification, fields))

    assert result["needs_manual"] is False
    assert result["fields"]["event_date"] == "2026-12-12"  # дата нормализована


def test_large_claim_goes_to_manual() -> None:
    classification = Classification(type=TicketType.CLAIM, confidence=0.9, summary="затопление")
    fields = ClaimFields(
        policy_number="ПГ-201188",
        event_type="затопление",
        event_date="2026-11-25",
        damage_amount_rub=340_000,
        documents_mentioned=["акт УК"],
    )

    result = finalize(_payload(classification, fields))

    assert result["needs_manual"] is True
    assert any("лимит" in reason for reason in result["manual_reasons"])


def test_claim_without_documents_goes_to_manual() -> None:
    classification = Classification(type=TicketType.CLAIM, confidence=0.9, summary="кража")
    fields = ClaimFields(policy_number="ПГ-104573", event_date="2026-12-01")

    result = finalize(_payload(classification, fields))

    assert result["needs_manual"] is True
    assert any("документ" in reason for reason in result["manual_reasons"])


def test_complaint_always_manual() -> None:
    classification = Classification(type=TicketType.COMPLAINT, confidence=0.99, summary="сумма")
    fields = ComplaintFields(policy_number="ПГ-104573", what_happened="занизили выплату")

    result = finalize(_payload(classification, fields))

    assert result["needs_manual"] is True


def test_status_without_policy_goes_to_manual() -> None:
    classification = Classification(type=TicketType.STATUS, confidence=0.95, summary="статус")
    fields = StatusFields(claim_number="З-00231", question="где выплата?")

    result = finalize(_payload(classification, fields))

    assert result["needs_manual"] is True
    assert "полис" in " ".join(result["manual_reasons"])


def test_low_confidence_goes_to_manual() -> None:
    classification = Classification(type=TicketType.POLICY, confidence=0.3, summary="неясно")
    from inbox_pipeline.models import PolicyFields

    result = finalize(
        _payload(classification, PolicyFields(policy_number="ПГ-330915",
                                             request="неясно", question="неясно"))
    )

    assert result["needs_manual"] is True


# --- tracing --------------------------------------------------------------


def test_tracer_writes_step_name_and_duration(tmp_path: Path, monkeypatch) -> None:
    import inbox_pipeline.tracing as tracing_mod

    path = tmp_path / "traces.jsonl"
    tracer = JsonlTracer(path, "letter.eml")
    run_id = uuid4()

    ticks = iter([100.0, 100.5])  # 500 мс между стартом и концом шага
    monkeypatch.setattr(tracing_mod.time, "perf_counter", lambda: next(ticks))

    tracer.on_chain_start({"name": "classify"}, {"text": "..."}, run_id=run_id)
    tracer.on_chain_end({"classification": "claim"}, run_id=run_id)

    lines = path.read_text(encoding="utf-8").splitlines()

    assert len(lines) == 1
    assert '"name": "classify"' in lines[0]
    assert '"ok": true' in lines[0]
    assert '"source": "letter.eml"' in lines[0]


def test_summarize_aggregates_steps_and_tokens() -> None:
    from types import SimpleNamespace

    from inbox_pipeline.tracing import summarize

    first = SimpleNamespace(
        events=[
            {"event": "chain", "name": "classify", "ok": True, "ms": 100},
            {"event": "llm", "ok": True, "tokens": {"input_tokens": 10, "output_tokens": 5}},
        ]
    )
    second = SimpleNamespace(
        events=[
            {"event": "chain", "name": "classify", "ok": True, "ms": 300},
            {"event": "chain", "name": "reply", "ok": True, "ms": 200},
        ]
    )

    summary = summarize([first, second])

    assert summary["steps"]["classify"] == {"count": 2, "avg_ms": 200, "total_ms": 400}
    assert summary["steps"]["reply"]["count"] == 1
    assert summary["tokens_in"] == 10
    assert summary["tokens_out"] == 5


def test_claim_documents_are_deduplicated_and_capped() -> None:
    fields = ClaimFields(
        documents_mentioned=[
            "акт УК",
            "Акт УК",
            "",
            "фото",
            "справка",
            "полис",
            "паспорт",
            "лишний",
        ]
    )

    assert fields.documents_mentioned == ["акт УК", "фото", "справка", "полис", "паспорт"]


def test_estimate_cost() -> None:
    from inbox_pipeline.tracing import estimate_cost

    assert estimate_cost(1_000_000, 0, 0.15, 0.60) == pytest.approx(0.15)
    assert estimate_cost(0, 2_000_000, 0.15, 0.60) == pytest.approx(1.20)
    assert estimate_cost(500_000, 250_000, 0.15, 0.60) == pytest.approx(0.075 + 0.15)


# --- knowledge base and client facts --------------------------------------


def test_chunk_markdown_splits_sections() -> None:
    from inbox_pipeline.retrieval import chunk_markdown

    text = "# Документ\n\n## Первый раздел\nтекст один\n\n## Второй раздел\nтекст два"
    chunks = chunk_markdown(text, "doc.md")

    assert [chunk["section"] for chunk in chunks] == ["Первый раздел", "Второй раздел"]
    assert "текст один" in chunks[0]["text"]
    assert chunks[0]["source"] == "doc.md"


def test_lookup_facts_finds_policy_and_claim(tmp_path: Path) -> None:
    from inbox_pipeline.facts import connect as facts_connect
    from inbox_pipeline.facts import lookup_facts

    db = tmp_path / "clients.db"
    conn = facts_connect(db)
    conn.execute("INSERT INTO clients VALUES (1, 'Тестовый Клиент', 't@example.com')")
    conn.execute(
        "INSERT INTO policies VALUES ('ПГ-000001', 1, 'ОСАГО', 'действует', '2027-01-01')"
    )
    conn.execute(
        "INSERT INTO claims VALUES ('З-00001', 'ПГ-000001', 'на рассмотрении',"
        " '2026-12-01', 1000, 0)"
    )
    conn.commit()
    conn.close()

    facts = lookup_facts("ПГ-000001", "З-00001", db_path=db)

    assert facts["policy"]["client"] == "Тестовый Клиент"
    assert facts["claim_found"] is True
    assert facts["claims"][0]["status"] == "на рассмотрении"


def test_lookup_facts_unknown_policy(tmp_path: Path) -> None:
    from inbox_pipeline.facts import connect as facts_connect
    from inbox_pipeline.facts import lookup_facts

    db = tmp_path / "clients.db"
    facts_connect(db).close()

    facts = lookup_facts("ПГ-999999", None, None, db)

    assert facts["policy"] is None


def test_lookup_facts_by_sender_email(tmp_path: Path) -> None:
    from inbox_pipeline.facts import connect as facts_connect
    from inbox_pipeline.facts import lookup_facts

    db = tmp_path / "clients.db"
    conn = facts_connect(db)
    conn.execute("INSERT INTO clients VALUES (1, 'Сергей', 's.kuznetsov@example.com')")
    conn.execute(
        "INSERT INTO policies VALUES ('ПГ-104573', 1, 'ОСАГО', 'действует', '2027-06-30')"
    )
    conn.execute(
        "INSERT INTO claims VALUES ('З-00231', 'ПГ-104573', 'на рассмотрении',"
        " '2026-12-05', 85000, 0)"
    )
    conn.commit()
    conn.close()

    facts = lookup_facts(None, None, "Сергей Кузнецов <s.kuznetsov@example.com>", db)

    assert facts["matched_by"] == "email"
    assert facts["policy"]["number"] == "ПГ-104573"
    assert facts["claims"][0]["number"] == "З-00231"


def test_identified_by_email_is_not_manual() -> None:
    classification = Classification(
        type=TicketType.CLAIM, confidence=0.9, summary="документы"
    )
    payload = _payload(
        classification,
        ClaimFields(
            policy_number=None,
            event_type="ДТП",
            event_date="2026-12-12",
            damage_amount_rub=85000,
            documents_mentioned=["европротокол"],
        ),
    )
    payload["facts"] = {
        "policy": {"number": "ПГ-104573", "status": "действует"},
        "claims": [],
        "matched_by": "email",
    }

    result = finalize(payload)

    assert result["needs_manual"] is False


def test_unidentified_client_goes_to_manual() -> None:
    classification = Classification(
        type=TicketType.CLAIM, confidence=0.9, summary="документы"
    )
    payload = _payload(
        classification,
        ClaimFields(
            policy_number=None,
            event_type="ДТП",
            event_date="2026-12-12",
            documents_mentioned=["европротокол"],
        ),
    )
    payload["facts"] = {"policy": None, "claims": [], "matched_by": None}

    result = finalize(payload)

    assert result["needs_manual"] is True
    assert "клиент не идентифицирован" in result["manual_reasons"]


def test_unknown_policy_in_base_goes_to_manual() -> None:
    classification = Classification(
        type=TicketType.POLICY, confidence=0.95, summary="продление"
    )
    payload = _payload(
        classification,
        PolicyFields(policy_number="ПГ-999999", request="продлить", question="как?"),
    )
    payload["facts"] = {"policy": None, "claims": []}

    result = finalize(payload)

    assert result["needs_manual"] is True
    assert "полис не найден в базе" in result["manual_reasons"]


def test_finalize_reports_sources() -> None:
    classification = Classification(
        type=TicketType.POLICY, confidence=0.95, summary="продление"
    )
    payload = _payload(
        classification,
        PolicyFields(policy_number="ПГ-330915", request="продлить", question="как?"),
    )
    payload["knowledge"] = [
        {"source": "osago.md", "section": "Продление и изменение полиса", "score": 0.71}
    ]
    payload["facts"] = {
        "policy": {"number": "ПГ-330915", "status": "действует"},
        "claims": [],
    }

    result = finalize(payload)

    assert result["sources"]["kb"][0]["section"] == "Продление и изменение полиса"
    assert "ПГ-330915" in result["sources"]["db"][0]


def test_attachments_go_to_manual() -> None:
    classification = Classification(
        type=TicketType.CLAIM, confidence=0.95, summary="документы"
    )
    payload = _payload(
        classification, ClaimFields(policy_number="ПГ-104573")
    )
    payload["attachments"] = ["europrotokol.pdf", "photo_1.jpg"]

    result = finalize(payload)

    assert result["needs_manual"] is True
    assert "вложения" in " ".join(result["manual_reasons"])


def test_requisites_change_goes_to_manual() -> None:
    classification = Classification(
        type=TicketType.POLICY, confidence=0.95, summary="реквизиты"
    )
    payload = _payload(
        classification,
        PolicyFields(policy_number="ПГ-330915", request="выплата", question="куда?"),
    )
    payload["text"] = "Прошу перевести выплату на новые реквизиты"

    result = finalize(payload)

    assert result["needs_manual"] is True
    assert "реквизит" in " ".join(result["manual_reasons"])


def test_empty_reply_gets_fallback_and_manual_flag() -> None:
    classification = Classification(
        type=TicketType.POLICY, confidence=0.95, summary="продление"
    )
    result = finalize(
        _payload(
            classification,
            PolicyFields(policy_number="ПГ-330915", request="продлить", question="как?"),
            reply="   ",
        )
    )

    assert result["reply"].startswith("Здравствуйте!")
    assert result["needs_manual"] is True
    assert "пустой ответ" in " ".join(result["manual_reasons"])


# --- other: без базы знаний и без SQL -------------------------------------


class _FakeKB:
    def __init__(self) -> None:
        self.queries: list[str] = []

    def search(self, query: str) -> list[dict]:
        self.queries.append(query)
        return [{"source": "osago.md", "section": "ДТП", "text": "…", "score": 0.9}]


def _other_payload() -> dict:
    return {
        "text": "Кредит под 0%! Жмите ссылку.",
        "source": "spam.txt",
        "dedupe_key": "d",
        "classification": Classification(
            type=TicketType.OTHER, confidence=0.95, summary="реклама"
        ),
        "fields": OtherFields(),
    }


def test_other_skips_knowledge_base(monkeypatch) -> None:
    kb = _FakeKB()
    monkeypatch.setattr(chain, "get_kb", lambda: kb)

    assert chain._retrieve(_other_payload()) == []
    assert kb.queries == []


def test_other_skips_database_lookup(monkeypatch) -> None:
    calls: list[tuple] = []
    monkeypatch.setattr(chain, "lookup_facts", lambda *a, **k: calls.append(a) or {})

    assert chain._lookup(_other_payload()) == {}
    assert calls == []


def test_policy_still_queries_kb_and_db(monkeypatch) -> None:
    kb = _FakeKB()
    monkeypatch.setattr(chain, "get_kb", lambda: kb)
    monkeypatch.setattr(
        chain, "lookup_facts", lambda *a, **k: {"policy": {"number": "ПГ-330915"}}
    )
    payload = {
        "text": "Хочу продлить полис ПГ-330915",
        "source": "policy.eml",
        "dedupe_key": "d2",
        "classification": Classification(
            type=TicketType.POLICY, confidence=0.9, summary="продление"
        ),
        "fields": PolicyFields(policy_number="ПГ-330915", request="продлить", question="как?"),
        "sender": "client@example.com",
    }

    chunks = chain._retrieve(payload)
    facts = chain._lookup(payload)

    assert kb.queries and chunks[0]["section"] == "ДТП"
    assert facts["policy"]["number"] == "ПГ-330915"


# --- replies/ -------------------------------------------------------------


def test_save_reply_shows_notes(tmp_path: Path) -> None:
    classification = Classification(
        type=TicketType.POLICY, confidence=0.95, summary="продление"
    )
    payload = _payload(
        classification,
        PolicyFields(policy_number="ПГ-330915", request="продлить", question="как?"),
        reply="Здравствуйте! Уточните, пожалуйста, дату.",
    )
    payload["date_issue"] = "дата события не распознана: «давно»"

    path = save_reply(tmp_path / "replies", 8, finalize(payload))

    assert "Пометки: дата события не распознана: «давно»" in path.read_text(encoding="utf-8")


def test_save_reply_writes_file(tmp_path: Path) -> None:
    classification = Classification(type=TicketType.POLICY, confidence=0.95, summary="продление")
    result = finalize(
        _payload(
            classification,
            PolicyFields(policy_number="ПГ-330915", request="продлить", question="как?"),
            reply="Здравствуйте! Полис можно продлить.",
        )
    )

    path = save_reply(tmp_path / "replies", 7, result)

    assert path.name == "007-test.txt"
    text = path.read_text(encoding="utf-8")
    assert "Заявка #7" in text
    assert "Источник: test.eml" in text
    assert "Полис можно продлить." in text


# --- дата события: код приводит к ISO, модель только находит ---------------


@pytest.mark.parametrize(
    "written",
    [
        "19 декабря",
        "19-го декабря",
        "19-ого декабря",
        "19ого декабря",
        "19го декабря",
        "19-е декабря",
        "19 декабря 2025",
    ],
)
def test_parse_word_date_variants(written: str) -> None:
    expected = date(2025, 12, 19) if "2025" in written else date(2026, 12, 19)
    assert parse_event_date(written, date(2026, 12, 29)) == expected


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("19.12", date(2026, 12, 19)),
        ("19.12.2026", date(2026, 12, 19)),
        ("19.12.26", date(2026, 12, 19)),
        ("2026-12-19", date(2026, 12, 19)),
        ("вчера", date(2026, 12, 28)),
    ],
)
def test_parse_numeric_and_relative_dates(written: str, expected: date) -> None:
    assert parse_event_date(written, date(2026, 12, 29)) == expected


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("двенадцатое декабря", date(2026, 12, 12)),
        ("двенадцатого декабря", date(2026, 12, 12)),
        ("двадцать первое декабря", date(2026, 12, 21)),
        ("двадцать восьмое декабря", date(2026, 12, 28)),
        ("двенадцатое декабря 2025", date(2025, 12, 12)),
    ],
)
def test_parse_spelled_day_dates(written: str, expected: date) -> None:
    # dateparser такие формы не понимает — их разбирает свой словарь дней.
    assert parse_event_date(written, date(2026, 12, 29)) == expected


def test_spelled_date_after_letter_rolls_back_a_year() -> None:
    # Письмо от 3 января про «тридцать первого декабря» — это прошлый год.
    assert parse_event_date("тридцать первого декабря", date(2027, 1, 3)) == date(
        2026, 12, 31
    )


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("два дня назад", date(2026, 12, 27)),
        ("неделю назад", date(2026, 12, 22)),
        ("месяц назад", date(2026, 11, 29)),
    ],
)
def test_parse_relative_phrases_through_dateparser(written: str, expected: date) -> None:
    assert parse_event_date(written, date(2026, 12, 29)) == expected


@pytest.mark.parametrize("written", ["12", "около 12", "12 сотрудников"])
def test_bare_number_is_not_a_date(written: str) -> None:
    # dateparser разобрал бы и «12» как 12-е число — поэтому зовём его только
    # при явном маркере относительности.
    assert parse_event_date(written, date(2026, 12, 29)) is None


@pytest.mark.parametrize(
    "written",
    ["12 декбря", "12 декбаря", "32 декабря", "12.13.2026", "31.02.2026"],
)
def test_typos_and_impossible_dates_are_not_guessed(written: str) -> None:
    # Опечатку код не «лечит» догадкой: не разобрал — уходит человеку.
    assert parse_event_date(written, date(2026, 12, 29)) is None


def test_parse_date_without_year_uses_letter_year() -> None:
    # Письмо от 3 января про «28 декабря» — это прошлый год, а не будущий.
    assert parse_event_date("28 декабря", date(2027, 1, 3)) == date(2026, 12, 28)
    # Письмо от 29 декабря про «12 декабря» — этот же год.
    assert parse_event_date("12 декабря", date(2026, 12, 29)) == date(2026, 12, 12)


@pytest.mark.parametrize("written", ["давно", "не помню", "", "31 февраля"])
def test_parse_unparseable_date_returns_none(written: str) -> None:
    assert parse_event_date(written, date(2026, 12, 29)) is None


def test_chain_resolves_word_date_to_iso() -> None:
    payload = {
        "text": "…",
        "received": "2026-12-29",
        "fields": ClaimFields(policy_number="ПГ-104573", event_date="12-ого декабря"),
    }

    updated = chain._resolve_event_date(payload)

    assert updated["fields"].event_date == "2026-12-12"
    assert "date_issue" not in updated


def test_chain_flags_unparsed_date() -> None:
    payload = {
        "text": "…",
        "received": "2026-12-29",
        "fields": ClaimFields(policy_number="ПГ-104573", event_date="давно"),
    }

    updated = chain._resolve_event_date(payload)

    assert updated["fields"].event_date is None
    assert "не распознана" in updated["date_issue"]


def test_chain_flags_event_after_letter() -> None:
    payload = {
        "text": "…",
        "received": "2027-01-03",
        "fields": ClaimFields(policy_number="ПГ-201188", event_date="2027-12-28"),
    }

    updated = chain._resolve_event_date(payload)

    assert updated["fields"].event_date == "2027-12-28"
    assert "позже даты письма" in updated["date_issue"]


def test_looks_like_word_date() -> None:
    assert chain._looks_like_word_date("12 декбря")
    assert chain._looks_like_word_date("двенадцатое декбря")
    assert not chain._looks_like_word_date("давно")
    # Числовую форму код разбирает сам: не разобрал — дата невозможна.
    assert not chain._looks_like_word_date("12.13.2026")


def test_chain_repairs_typo_with_model() -> None:
    calls: list[tuple[str, date]] = []

    def repair(value: str, reference: date) -> date:
        calls.append((value, reference))
        return date(2026, 12, 12)

    payload = {
        "text": "…",
        "received": "2026-12-29",
        "fields": ClaimFields(policy_number="ПГ-509113", event_date="12 декбря"),
    }

    updated = chain._resolve_event_date(payload, repair)

    assert updated["fields"].event_date == "2026-12-12"
    assert "date_issue" not in updated
    assert calls == [("12 декбря", date(2026, 12, 29))]


def test_chain_does_not_ask_model_for_numbers_or_garbage() -> None:
    calls: list[str] = []

    def repair(value: str, reference: date) -> date:
        calls.append(value)
        return date(2026, 12, 12)

    for value in ("давно", "12.13.2026"):
        payload = {
            "text": "…",
            "received": "2026-12-29",
            "fields": ClaimFields(policy_number="ПГ-509113", event_date=value),
        }

        updated = chain._resolve_event_date(payload, repair)

        assert updated["fields"].event_date is None
        assert "не распознана" in updated["date_issue"]

    assert calls == []


def test_model_repair_cannot_change_written_day_or_year() -> None:
    # «32 декабря» → модель вернула 2 декабря: число не совпало, не верим.
    assert not chain._consistent_with_raw("32 декабря", date(2026, 12, 2))
    assert chain._consistent_with_raw("12 декбря", date(2026, 12, 12))
    assert not chain._consistent_with_raw("12 декабря 2025", date(2026, 12, 12))
    assert chain._consistent_with_raw("12 декабря 2025", date(2025, 12, 12))


def test_date_hint_tells_reply_to_ask_for_clarification() -> None:
    assert chain._date_hint({}) == "нет"  # проблем нет — просить нечего
    assert "неразборчиво" in chain._date_hint(
        {"date_issue": "дата события не распознана: «давно»"}
    )
    assert "годом" in chain._date_hint(
        {"date_issue": "дата события 2027-12-28 позже даты письма 2027-01-03"}
    )


def test_date_issue_is_answered_by_clarification_not_by_employee() -> None:
    # Нераспознанная дата — повод попросить клиента уточнить её, а не звать
    # сотрудника: в ответе будет просьба (через _date_hint), manual-причины нет.
    classification = Classification(type=TicketType.CLAIM, confidence=0.9, summary="ДТП")
    payload = _payload(
        classification,
        ClaimFields(
            policy_number="ПГ-104573",
            event_type="ДТП",
            event_date=None,
            damage_amount_rub=85_000,
            documents_mentioned=["европротокол"],
        ),
    )
    payload["date_issue"] = "дата события не распознана: «давно»"

    result = finalize(payload)

    assert result["needs_manual"] is False
    assert not any("дата" in reason for reason in result["manual_reasons"])
    # Но пометка остаётся: видно, почему ответ просит уточнить дату.
    assert any("не распознана" in note for note in result["notes"])


def test_claim_without_any_date_goes_to_manual() -> None:
    # Даты в письме нет вовсе — это уже не «уточнить», а смотреть специалисту.
    classification = Classification(type=TicketType.CLAIM, confidence=0.9, summary="ДТП")
    payload = _payload(
        classification,
        ClaimFields(
            policy_number="ПГ-104573",
            event_type="ДТП",
            damage_amount_rub=85_000,
            documents_mentioned=["европротокол"],
        ),
    )

    result = finalize(payload)

    assert result["needs_manual"] is True
    assert "не указана дата страхового события" in result["manual_reasons"]
