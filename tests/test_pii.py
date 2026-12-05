"""Tests for local PII & financial requisite redaction, restoration, and private_simplify."""
from __future__ import annotations

import json

from clara import private_simplify, redact, restore
from clara.cli import main as cli_main
from clara.llm.base import LLMProvider


def test_redact_and_restore_russian_document_roundtrip():
    src = (
        "Клиент (ИНН 7707083893, СНИЛС 123-456-789 01, паспорт 45 10 123456) "
        "обязан оплатить 1 500 ₽ на счёт 40702810900000012345 (БИК 044525225, КПП 773601001) "
        "до 30.09.2026. Контакт: +7 (495) 123-45-67, user@example.org."
    )
    red = redact(src)
    assert "[INN_1]" in red.text
    assert "[SNILS_1]" in red.text
    assert "[PASSPORT_1]" in red.text
    assert "[ACCOUNT_1]" in red.text
    assert "[BIK_1]" in red.text
    assert "[KPP_1]" in red.text
    assert "[PHONE_1]" in red.text
    assert "[EMAIL_1]" in red.text

    # Raw secrets are gone; ordinary financial amount and date stay readable.
    for secret in ("7707083893", "123-456-789 01", "45 10 123456", "40702810900000012345",
                   "044525225", "773601001", "123-45-67", "user@example.org"):
        assert secret not in red.text
    assert "1 500 ₽" in red.text and "30.09.2026" in red.text

    rest = restore(red.text, red.vault)
    assert rest.ok and rest.text == src and rest.restored_count == red.count


def test_redact_validates_iban_and_luhn_cards_without_false_positives():
    # Valid IBAN (DE89 3704 0044 0532 0130 00) and valid Luhn test card (4111...)
    src = "IBAN DE89 3704 0044 0532 0130 00, card 4111-1111-1111-1111, fake 4111-1111-1111-1112, date 2026-09-30."
    red = redact(src)
    assert "[IBAN_1]" in red.text
    assert "[CARD_1]" in red.text
    assert "DE89 3704 0044 0532 0130 00" not in red.text
    assert "4111-1111-1111-1111" not in red.text
    assert "4111-1111-1111-1112" in red.text  # fails Luhn -> not falsely redacted
    assert "2026-09-30" in red.text           # date -> never redacted


def test_duplicate_values_reuse_same_token():
    src = "Write to a@b.co or reply to a@b.co."
    red = redact(src)
    assert red.text == "Write to [EMAIL_1] or reply to [EMAIL_1]."
    assert red.vault == {"[EMAIL_1]": "a@b.co"}
    rest = restore(red.text, red.vault)
    assert rest.ok and rest.text == src


def test_restore_flags_missing_and_invented_tokens():
    vault = {"[EMAIL_1]": "a@b.co", "[PHONE_1]": "+7 999 111-22-33"}
    rest = restore("Contact [EMAIL_1] or [PHONE_9].", vault)
    assert not rest.ok
    assert rest.missing_tokens == ["[PHONE_1]"]
    assert rest.unknown_tokens == ["[PHONE_9]"]
    assert "a@b.co" in rest.text


class _RecordingProvider(LLMProvider):
    def __init__(self, responses: list[str]):
        self.responses = list(responses)
        self.seen_prompts: list[str] = []

    def complete(self, system: str, prompt: str, *, max_tokens: int = 2000, temperature: float = 0.2) -> str:
        self.seen_prompts.append(prompt)
        return self.responses.pop(0)


def test_private_simplify_never_leaks_pii_and_repairs_dropped_token():
    src = "Оплатите 500 ₽ по ИНН 7707083893 и напишите на secret@clinic.ru до 2026-09-30."
    provider = _RecordingProvider([
        "Оплатите 500 RUB до 30 сентября 2026 года. Пишите на [EMAIL_1].",           # dropped [INN_1]
        "Оплатите 500 RUB по ИНН [INN_1] до 30 сентября 2026 года. Пишите на [EMAIL_1].",  # repaired!
    ])
    res = private_simplify(src, provider=provider, lang="ru", max_retries=1)

    # Raw PII never appeared in ANY prompt sent to the LLM (initial OR repair).
    for prompt in provider.seen_prompts:
        assert "7707083893" not in prompt
        assert "secret@clinic.ru" not in prompt

    assert res.attempts == 2
    assert res.repaired is True
    assert res.restore.ok is True
    assert res.guard.verdict == "pass"
    assert "7707083893" in res.simplified and "secret@clinic.ru" in res.simplified


def test_cli_redact_and_http_service(capsys):
    rc = cli_main(["redact", "--text", "Call +7 (999) 123-45-67 or email a@b.org", "--json"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["count"] == 2
    assert "vault" not in data  # secrets omitted from JSON by default
    assert "[PHONE_1]" in data["text"] and "[EMAIL_1]" in data["text"]

    from clara.service import ClaraService
    svc_out = ClaraService().redact({"text": "SSN 123-45-6789"})
    assert svc_out["text"] == "SSN [SSN_1]" and "vault" not in svc_out
