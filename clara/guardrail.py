"""Deterministic faithfulness guardrail and self-healing rewrite loop.

Built for B2B / DevTools pipelines (FinTech, MedTech, LegalTech, GovTech) that
need a fast, offline, reproducible check on LLM summaries and simplifications
before showing them to a person:

    from clara import guard, guarded_simplify

    res = guard(source, rewrite, lang="ru")
    # res.verdict: "pass" | "review" | "fail"
    # res.action:  "allow" | "review" | "block"
    # res.findings: structured machine-readable findings (unit_mismatch,
    #               dropped_quantity, dropped_date, relation_changed, ...)

Note: like `verify()`, this checks transformation faithfulness against a source
document — never external-world truth.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .facts import inventory
from .llm import get_provider
from .llm.base import LLMProvider
from .readability import Readability, analyze
from .serialize import faithfulness_dict, readability_dict
from .simplify import build_system, simplify
from .verify import FaithfulnessReport, verify


@dataclass
class Finding:
    code: str
    severity: str                          # "error" | "warning"
    detail: str
    expected: str | None = None
    actual: str | None = None
    source_evidence: dict | None = None
    output_evidence: dict | None = None

    def to_dict(self) -> dict:
        out: dict = {
            "code": self.code,
            "severity": self.severity,
            "detail": self.detail,
        }
        if self.expected is not None:
            out["expected"] = self.expected
        if self.actual is not None:
            out["actual"] = self.actual
        if self.source_evidence is not None:
            out["source_evidence"] = self.source_evidence
        if self.output_evidence is not None:
            out["output_evidence"] = self.output_evidence
        return out


@dataclass
class GuardResult:
    verdict: str                           # "pass" | "review" | "fail"
    action: str                            # "allow" | "review" | "block"
    ok: bool                               # True unless verdict == "fail"
    strict: bool
    findings: list[Finding] = field(default_factory=list)
    faithfulness: FaithfulnessReport = field(default_factory=FaithfulnessReport)
    source_readability: Readability | None = None
    output_readability: Readability | None = None

    def to_dict(self) -> dict:
        return {
            "verdict": self.verdict,
            "action": self.action,
            "ok": self.ok,
            "strict": self.strict,
            "findings": [f.to_dict() for f in self.findings],
            "faithfulness": faithfulness_dict(self.faithfulness),
            "source_readability": readability_dict(self.source_readability) if self.source_readability else None,
            "output_readability": readability_dict(self.output_readability) if self.output_readability else None,
        }


@dataclass
class GuardedSimplifyResult:
    original: str
    simplified: str
    level: str
    guard: GuardResult
    attempts: int
    repaired: bool

    def to_dict(self) -> dict:
        return {
            "level": self.level,
            "original": self.original,
            "simplified": self.simplified,
            "attempts": self.attempts,
            "repaired": self.repaired,
            "guard": self.guard.to_dict(),
        }


def _pair_unit_mismatches(
    dropped: list[str], invented: list[str]
) -> tuple[list[Finding], list[str], list[str]]:
    """Pair '5 mg' dropped + '5 ml' invented into a single 'unit_mismatch' finding."""
    findings: list[Finding] = []
    rem_dropped: list[str] = []
    rem_invented = list(invented)

    for dm in dropped:
        num, _sep, _unit = dm.partition(" ")
        match_idx = next(
            (idx for idx, im in enumerate(rem_invented) if im.partition(" ")[0] == num and im != dm),
            None,
        )
        if match_idx is not None:
            im = rem_invented.pop(match_idx)
            findings.append(Finding(
                code="unit_mismatch",
                severity="error",
                detail=f"Measurement unit changed for {num}: '{dm}' -> '{im}'.",
                expected=dm,
                actual=im,
            ))
        else:
            rem_dropped.append(dm)
    return findings, rem_dropped, rem_invented


def guard(
    source: str,
    output: str,
    *,
    lang: str = "en",
    strict: bool = False,
) -> GuardResult:
    """Evaluate a rewrite deterministically and return a structured guardrail verdict.

    - `strict=False` (default): hard factual drift (numbers, units, dates, IDs)
      blocks (`verdict="fail"`); negation/obligation/condition/relation signals
      escalate to `"review"`.
    - `strict=True`: lost negations and changed actor-fact relations also block
      (`verdict="fail"`), suited for high-stakes medical/legal pipelines.
    """
    fr = verify(source, output, lang=lang)
    findings: list[Finding] = []

    unit_findings, rem_dm, rem_im = _pair_unit_mismatches(
        fr.dropped_measurements, fr.invented_measurements
    )
    findings.extend(unit_findings)

    for m in rem_dm:
        findings.append(Finding(
            code="dropped_measurement",
            severity="error",
            detail=f"Dropped measurement: {m}.",
            expected=m,
        ))
    for m in rem_im:
        findings.append(Finding(
            code="invented_measurement",
            severity="error",
            detail=f"Invented measurement: {m}.",
            actual=m,
        ))

    for q in fr.dropped_quantities:
        findings.append(Finding(
            code="dropped_quantity",
            severity="error",
            detail=f"Dropped quantity: {q}.",
            expected=q,
        ))
    for q in fr.invented_quantities:
        findings.append(Finding(
            code="invented_quantity",
            severity="error",
            detail=f"Invented quantity: {q}.",
            actual=q,
        ))
    for d in fr.dropped_dates:
        findings.append(Finding(
            code="dropped_date",
            severity="error",
            detail=f"Dropped date: {d}.",
            expected=d,
        ))
    for d in fr.invented_dates:
        findings.append(Finding(
            code="invented_date",
            severity="error",
            detail=f"Invented date: {d}.",
            actual=d,
        ))
    for ident in fr.dropped_identifiers:
        findings.append(Finding(
            code="dropped_identifier",
            severity="error",
            detail=f"Dropped identifier: {ident}.",
            expected=ident,
        ))
    for ident in fr.invented_identifiers:
        findings.append(Finding(
            code="invented_identifier",
            severity="error",
            detail=f"Invented identifier: {ident}.",
            actual=ident,
        ))

    # Structured lexical signals (negation / obligation / condition)
    s_inv, o_inv = inventory(source, lang), inventory(output, lang)
    src_neg = s_inv["negation"] + s_inv["implicit_negation"]
    out_neg = o_inv["negation"] + o_inv["implicit_negation"]
    if src_neg > out_neg:
        findings.append(Finding(
            code="negation_loss",
            severity="error" if strict else "warning",
            detail=f"Negation may be lost ({src_neg} -> {out_neg}).",
            expected=str(src_neg),
            actual=str(out_neg),
        ))
    if s_inv["obligation"] and o_inv["obligation"] < s_inv["obligation"]:
        findings.append(Finding(
            code="obligation_weakened",
            severity="warning",
            detail=f"Obligation may be weakened ({s_inv['obligation']} -> {o_inv['obligation']}).",
            expected=str(s_inv["obligation"]),
            actual=str(o_inv["obligation"]),
        ))
    if s_inv["condition"] and o_inv["condition"] < s_inv["condition"]:
        findings.append(Finding(
            code="condition_dropped",
            severity="warning",
            detail=f"Condition may be dropped ({s_inv['condition']} -> {o_inv['condition']}).",
            expected=str(s_inv["condition"]),
            actual=str(o_inv["condition"]),
        ))

    for issue in fr.relations.get("issues", []):
        fields = ", ".join(issue.get("fields", []))
        findings.append(Finding(
            code="relation_changed",
            severity="error" if strict else "warning",
            detail=f"Actor '{issue.get('actor')}' / action '{issue.get('action')}' changed: {fields}.",
            source_evidence=issue.get("source"),
            output_evidence=issue.get("output"),
        ))

    has_error = any(f.severity == "error" for f in findings)
    has_warning = any(f.severity == "warning" for f in findings)
    if has_error:
        verdict, action, ok = "fail", "block", False
    elif has_warning:
        verdict, action, ok = "review", "review", True
    else:
        verdict, action, ok = "pass", "allow", True

    return GuardResult(
        verdict=verdict,
        action=action,
        ok=ok,
        strict=strict,
        findings=findings,
        faithfulness=fr,
        source_readability=analyze(source, lang),
        output_readability=analyze(output, lang),
    )


def _repair_prompt(source: str, draft: str, errors: list[Finding]) -> str:
    issues_block = "\n".join(f"- [{f.code}] {f.detail}" for f in errors)
    return (
        "The previous plain-language rewrite failed factual verification.\n"
        "Fix ONLY the listed factual discrepancies while keeping the text clear and simple.\n"
        "Return ONLY the corrected rewrite, with no preamble or notes.\n\n"
        f"DETECTED ISSUES:\n{issues_block}\n\n"
        f"ORIGINAL:\n{source}\n\n"
        f"PREVIOUS REWRITE:\n{draft}"
    )


def _error_count(res: GuardResult) -> int:
    return sum(1 for f in res.findings if f.severity == "error")


def guarded_simplify(
    text: str,
    *,
    level: str = "plain",
    provider: LLMProvider | None = None,
    grade: int | None = None,
    lang: str = "en",
    max_retries: int = 1,
    strict: bool = False,
) -> GuardedSimplifyResult:
    """Simplify text and automatically attempt targeted repair on factual failures.

    Zero extra model calls when the first draft passes deterministic `guard()`.
    If repair produces more errors than the previous draft, the safer draft is kept.
    """
    provider = provider or get_provider()
    draft = simplify(text, level=level, provider=provider, grade=grade, lang=lang)
    best_text = draft
    best_guard = guard(text, draft, lang=lang, strict=strict)
    attempts = 1
    repaired = False

    if best_guard.verdict == "fail" and max_retries > 0:
        system = build_system(level=level, grade=grade, lang=lang)
        for _ in range(max_retries):
            errors = [f for f in best_guard.findings if f.severity == "error"]
            if not errors:
                break
            candidate = provider.complete(system, _repair_prompt(text, best_text, errors)).strip()
            attempts += 1
            cand_guard = guard(text, candidate, lang=lang, strict=strict)
            if _error_count(cand_guard) < _error_count(best_guard):
                best_text = candidate
                best_guard = cand_guard
                repaired = True
            if best_guard.verdict != "fail":
                break

    return GuardedSimplifyResult(
        original=text,
        simplified=best_text,
        level=level,
        guard=best_guard,
        attempts=attempts,
        repaired=repaired,
    )
