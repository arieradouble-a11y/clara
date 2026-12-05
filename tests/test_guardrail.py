"""Tests for deterministic unit/measurement checks, guardrail API, self-healing
retry loop, and CLI `clara guard`."""
from __future__ import annotations

import json

from clara import guard, guarded_simplify
from clara.cli import main as cli_main
from clara.facts import extract_measurements
from clara.llm.base import LLMProvider


def test_extract_measurements_normalizes_multilingual_units():
    assert extract_measurements("Take 500 milligrams every 12 hours.", "en") == ["500 mg", "12 hour"]
    assert extract_measurements("Пейте 500 мг каждые 12 часов.", "ru") == ["500 mg", "12 hour"]
    assert extract_measurements("В течение 10 рабочих дней", "ru") == ["10 workday"]
    assert extract_measurements("Within ten business days", "en") == ["10 workday"]
    assert extract_measurements("За 30 календарных дней", "ru") == ["30 day"]
    assert extract_measurements("За двадцати пяти дней", "ru") == ["25 day"]
    assert extract_measurements("Хранить при -18°C", "ru") == ["-18 °c"]
    assert extract_measurements("12,5% годовых не год", "ru") == []


def test_guard_catches_dosage_and_deadline_unit_mismatches():
    res = guard("Give 5 mg twice daily.", "Give 5 ml twice daily.", lang="en")
    assert res.verdict == "fail"
    assert res.action == "block"
    assert not res.ok
    assert any(f.code == "unit_mismatch" and f.expected == "5 mg" and f.actual == "5 ml" for f in res.findings)

    ru = guard(
        "Рассмотрение занимает 10 рабочих дней.",
        "Рассмотрение занимает 10 календарных дней.",
        lang="ru",
    )
    assert ru.verdict == "fail"
    assert any(f.code == "unit_mismatch" and f.expected == "10 workday" and f.actual == "10 day" for f in ru.findings)


def test_guard_pass_review_and_strict_escalation():
    clean = guard("Pay $500 by 2026-09-30.", "Pay 500 USD by 30 September 2026.", lang="en")
    assert clean.verdict == "pass" and clean.action == "allow" and clean.ok and not clean.findings

    # Relation swap: review in default mode, fail/block in strict mode.
    src = "Alice must pay 500 rubles. Bob must pay 1000 rubles."
    swapped = "Alice must pay 1000 rubles. Bob must pay 500 rubles."
    balanced = guard(src, swapped, lang="en", strict=False)
    assert balanced.verdict == "review" and balanced.action == "review" and balanced.ok
    assert any(f.code == "relation_changed" and f.severity == "warning" for f in balanced.findings)

    strict = guard(src, swapped, lang="en", strict=True)
    assert strict.verdict == "fail" and strict.action == "block" and not strict.ok
    assert any(f.code == "relation_changed" and f.severity == "error" for f in strict.findings)

    # Implicit negation loss also escalates in strict mode.
    neg_strict = guard("Запрещено курить.", "Курить можно.", lang="ru", strict=True)
    assert neg_strict.verdict == "fail"
    assert any(f.code == "negation_loss" and f.severity == "error" for f in neg_strict.findings)


class _ScriptedProvider(LLMProvider):
    def __init__(self, responses: list[str]):
        self.responses = list(responses)
        self.prompts: list[str] = []

    def complete(self, system: str, prompt: str, *, max_tokens: int = 2000, temperature: float = 0.2) -> str:
        self.prompts.append(prompt)
        return self.responses.pop(0)


def test_guarded_simplify_repairs_dropped_unit_in_one_retry():
    provider = _ScriptedProvider([
        "Give 5 ml twice a day.",          # bad first draft (mg -> ml!)
        "Give 5 mg twice a day.",          # repaired second draft
    ])
    res = guarded_simplify("Administer 5 mg twice daily.", provider=provider, lang="en", max_retries=1)
    assert res.attempts == 2
    assert res.repaired is True
    assert res.guard.verdict == "pass"
    assert res.simplified == "Give 5 mg twice a day."
    assert "unit_mismatch" in provider.prompts[1]


def test_guarded_simplify_makes_zero_retries_when_first_pass_clean():
    provider = _ScriptedProvider(["Pay 500 USD by 30 September 2026."])
    res = guarded_simplify("Pay $500 by 2026-09-30.", provider=provider, lang="en", max_retries=2)
    assert res.attempts == 1
    assert res.repaired is False
    assert res.guard.verdict == "pass"


def test_guarded_simplify_keeps_safer_draft_if_repair_worsens():
    provider = _ScriptedProvider([
        "Pay 500 USD.",                     # 1 error: dropped date
        "Pay soon.",                        # 2 errors: dropped date + dropped amount
    ])
    res = guarded_simplify("Pay $500 by 2026-09-30.", provider=provider, lang="en", max_retries=1)
    assert res.attempts == 2
    assert res.repaired is False
    assert res.simplified == "Pay 500 USD."


def test_cli_guard_exit_codes_and_json(capsys):
    rc = cli_main(["guard", "--source", "Pay 500.", "--output", "Pay 500.", "--json"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["verdict"] == "pass"

    rc = cli_main(["guard", "--source", "Give 5 mg.", "--output", "Give 5 ml.", "--json"])
    assert rc == 2
    data = json.loads(capsys.readouterr().out)
    assert data["verdict"] == "fail" and data["findings"][0]["code"] == "unit_mismatch"

    rc = cli_main([
        "guard", "--source", "You must not smoke.", "--output", "You must smoke.", "--fail-on-review",
    ])
    assert rc == 1
    capsys.readouterr()
