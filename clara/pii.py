"""Local PII & financial requisite redaction — privacy + zero-corruption pipeline.

Redacts emails, phones, payment cards (Luhn-checked), IBANs (mod-97 checked),
Russian SNILS / INN / KPP / BIK / OGRN / 20-digit bank accounts / passport
numbers, and US SSNs into stable placeholders (`[PHONE_1]`, `[INN_1]`, …)
*before* text ever leaves the machine to a cloud LLM, then restores them locally
and verifies no placeholder was dropped or altered.

Stdlib only — zero external dependencies, completely offline.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .guardrail import GuardResult, guard
from .llm import get_provider
from .llm.base import LLMProvider
from .simplify import build_system, simplify

_PLACEHOLDER_RE = re.compile(r"\[([A-Z_]+)_(\d+)\]")


def _digits_only(s: str) -> str:
    return re.sub(r"\D", "", s)


def _luhn_ok(digits: str) -> bool:
    if not (13 <= len(digits) <= 19) or not digits.isdigit():
        return False
    total = 0
    rev = digits[::-1]
    for i, ch in enumerate(rev):
        d = ord(ch) - 48
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _iban_ok(raw: str) -> bool:
    s = re.sub(r"[\s-]+", "", raw).upper()
    if not (15 <= len(s) <= 34) or not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]+", s):
        return False
    rearranged = s[4:] + s[:4]
    expanded = "".join(str(ord(c) - 55) if c.isalpha() else c for c in rearranged)
    return int(expanded) % 97 == 1


# Each rule: (entity_type, compiled_regex, capture_group_index, validator_or_None)
_RULES: list[tuple[str, re.Pattern[str], int, object]] = [
    ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+\b"), 0, None),
    (
        "IBAN",
        re.compile(r"\b[A-Z]{2}\d{2}(?:[ -]?[A-Z0-9]{4}){2,7}(?:[ -]?[A-Z0-9]{1,4})?\b"),
        0,
        _iban_ok,
    ),
    ("SNILS", re.compile(r"\b\d{3}-\d{3}-\d{3}[ -]\d{2}\b"), 0, None),
    ("SNILS", re.compile(r"(?i)\b(?:СНИЛС|SNILS)\s*[:№#]?\s*(\d{11})\b"), 1, None),
    ("SSN", re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), 0, None),
    ("INN", re.compile(r"(?i)\b(?:ИНН|INN)\s*[:№#]?\s*(\d{10}|\d{12})\b"), 1, None),
    ("KPP", re.compile(r"(?i)\b(?:КПП|KPP)\s*[:№#]?\s*(\d{9})\b"), 1, None),
    ("BIK", re.compile(r"(?i)\b(?:БИК|BIK)\s*[:№#]?\s*(\d{9})\b"), 1, None),
    ("OGRN", re.compile(r"(?i)\b(?:ОГРНИП|ОГРН|OGRN)\s*[:№#]?\s*(\d{13}|\d{15})\b"), 1, None),
    (
        "PASSPORT",
        re.compile(r"(?i)(?:паспорт\w*|серия\s+и\s+номер)[^.\n]{0,24}?\b(\d{2}[ \-]?\d{2}[ №#\-]*\d{6})\b"),
        1,
        None,
    ),
    ("ACCOUNT", re.compile(r"\b\d{20}\b"), 0, None),
    (
        "CARD",
        re.compile(r"(?<!\d)(?:\d{4}[ -]?){3}\d{4,7}(?!\d)"),
        0,
        lambda s: _luhn_ok(_digits_only(s)),
    ),
    (
        "PHONE",
        re.compile(
            r"(?<!\w)(?:"
            r"\+\d{1,3}[ \t.-]?(?:\(\d{2,5}\)|\d{2,5})[ \t.-]?\d{2,4}[ \t.-]?\d{2,4}(?:[ \t.-]?\d{2,4})?"
            r"|8[ \t.-]?\(\d{3,5}\)[ \t.-]?\d{2,3}[ \t.-]?\d{2}[ \t.-]?\d{2}"
            r"|8[ \t.-]\d{3}[ \t.-]\d{3}[ \t.-]\d{2}[ \t.-]\d{2}"
            r")(?!\w)"
        ),
        0,
        lambda s: 10 <= len(_digits_only(s)) <= 15,
    ),
]


@dataclass
class RedactionSpan:
    token: str
    kind: str
    start: int
    end: int

    def to_dict(self) -> dict:
        return {"token": self.token, "kind": self.kind, "start": self.start, "end": self.end}


@dataclass
class RedactionResult:
    text: str                                       # safe text with placeholders
    vault: dict[str, str] = field(default_factory=dict)  # placeholder -> original value
    spans: list[RedactionSpan] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.spans)

    def to_dict(self, *, include_vault: bool = False) -> dict:
        out: dict = {
            "text": self.text,
            "count": self.count,
            "tokens": list(self.vault.keys()),
            "spans": [s.to_dict() for s in self.spans],
        }
        if include_vault:
            out["vault"] = dict(self.vault)
        return out


@dataclass
class RestoreResult:
    text: str
    restored_count: int
    missing_tokens: list[str] = field(default_factory=list)
    unknown_tokens: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.missing_tokens and not self.unknown_tokens

    def to_dict(self) -> dict:
        return {
            "text": self.text,
            "ok": self.ok,
            "restored_count": self.restored_count,
            "missing_tokens": self.missing_tokens,
            "unknown_tokens": self.unknown_tokens,
        }


@dataclass
class PrivateSimplifyResult:
    original: str
    redacted_source: str
    simplified: str
    level: str
    redaction_count: int
    restore: RestoreResult
    guard: GuardResult
    attempts: int
    repaired: bool

    def to_dict(self) -> dict:
        return {
            "level": self.level,
            "simplified": self.simplified,
            "redacted_source": self.redacted_source,
            "redaction_count": self.redaction_count,
            "restore": self.restore.to_dict(),
            "guard": self.guard.to_dict(),
            "attempts": self.attempts,
            "repaired": self.repaired,
        }


def redact(text: str) -> RedactionResult:
    """Replace PII and structured requisites with stable tokens like `[PHONE_1]`.

    Identical values reuse the same token; overlapping matches keep the earlier
    higher-priority rule.
    """
    src = text or ""
    raw_matches: list[tuple[int, int, str, str]] = []
    occupied: list[tuple[int, int]] = []

    for kind, rx, grp, validator in _RULES:
        for m in rx.finditer(src):
            start, end = m.span(grp)
            value = m.group(grp)
            if not value or start == end:
                continue
            if callable(validator) and not validator(value):
                continue
            if any(not (end <= s or start >= e) for s, e in occupied):
                continue
            occupied.append((start, end))
            raw_matches.append((start, end, kind, value))

    raw_matches.sort(key=lambda item: item[0])

    vault: dict[str, str] = {}
    value_to_token: dict[tuple[str, str], str] = {}
    counters: dict[str, int] = {}
    spans: list[RedactionSpan] = []

    parts: list[str] = []
    cursor = 0
    for start, end, kind, value in raw_matches:
        key = (kind, value)
        token = value_to_token.get(key)
        if token is None:
            counters[kind] = counters.get(kind, 0) + 1
            token = f"[{kind}_{counters[kind]}]"
            value_to_token[key] = token
            vault[token] = value
        parts.append(src[cursor:start])
        parts.append(token)
        spans.append(RedactionSpan(token=token, kind=kind, start=start, end=end))
        cursor = end
    parts.append(src[cursor:])

    return RedactionResult(text="".join(parts), vault=vault, spans=spans)


def restore(text: str, vault: dict[str, str]) -> RestoreResult:
    """Restore `[TYPE_N]` placeholders from `vault` and report missing/unknown tokens."""
    src = text or ""
    seen: set[str] = set()
    unknown: list[str] = []
    restored = 0

    def _repl(m: re.Match[str]) -> str:
        nonlocal restored
        tok = m.group(0)
        if tok in vault:
            seen.add(tok)
            restored += 1
            return vault[tok]
        if tok not in unknown:
            unknown.append(tok)
        return tok

    out = _PLACEHOLDER_RE.sub(_repl, src)
    missing = [tok for tok in vault if tok not in seen]
    return RestoreResult(
        text=out,
        restored_count=restored,
        missing_tokens=missing,
        unknown_tokens=unknown,
    )


_PII_NOTE = (
    "Keep every bracketed placeholder token like [PHONE_1], [EMAIL_1], [INN_1] "
    "verbatim and unchanged. Do not drop, rename, or invent placeholder tokens."
)


def private_simplify(
    text: str,
    *,
    level: str = "plain",
    provider: LLMProvider | None = None,
    grade: int | None = None,
    lang: str = "en",
    max_retries: int = 1,
    strict: bool = False,
) -> PrivateSimplifyResult:
    """Privacy-preserving simplification: redact locally -> LLM -> restore -> guard.

    The upstream LLM never sees raw PII or financial requisites. If a draft drops
    a placeholder token or fails `guard()` after restoration, a targeted repair
    attempt is made on the redacted text (never leaking raw PII on retry either).
    """
    provider = provider or get_provider()
    red = redact(text)
    extra = _PII_NOTE if red.vault else ""
    draft_redacted = simplify(
        red.text, level=level, provider=provider, grade=grade, lang=lang, extra=extra
    )

    def _evaluate(cand_redacted: str) -> tuple[RestoreResult, GuardResult, int]:
        rest = restore(cand_redacted, red.vault)
        gr = guard(text, rest.text, lang=lang, strict=strict)
        err_score = (
            len(rest.missing_tokens)
            + len(rest.unknown_tokens)
            + sum(1 for f in gr.findings if f.severity == "error")
        )
        return rest, gr, err_score

    best_redacted = draft_redacted
    best_restore, best_guard, best_score = _evaluate(draft_redacted)
    attempts = 1
    repaired = False

    if best_score > 0 and max_retries > 0:
        system = build_system(level=level, grade=grade, lang=lang, extra=extra)
        for _ in range(max_retries):
            issue_lines: list[str] = []
            for tok in best_restore.missing_tokens:
                issue_lines.append(f"- [missing_placeholder] Keep placeholder token {tok} verbatim.")
            for tok in best_restore.unknown_tokens:
                issue_lines.append(f"- [unknown_placeholder] Remove invented placeholder token {tok}.")
            for f in best_guard.findings:
                if f.severity == "error":
                    # Never leak raw secrets back into the repair prompt: mask any vault value.
                    safe_detail = f.detail
                    for tok, raw_val in red.vault.items():
                        if raw_val in safe_detail:
                            safe_detail = safe_detail.replace(raw_val, tok)
                    issue_lines.append(f"- [{f.code}] {safe_detail}")
            if not issue_lines:
                break
            repair_prompt = (
                "The previous rewrite dropped or altered required facts or placeholders.\n"
                "Fix ONLY the listed issues. Return ONLY the corrected rewrite.\n\n"
                "ISSUES:\n" + "\n".join(issue_lines) + "\n\n"
                f"ORIGINAL:\n{red.text}\n\n"
                f"PREVIOUS REWRITE:\n{best_redacted}"
            )
            cand_redacted = provider.complete(system, repair_prompt).strip()
            attempts += 1
            cand_restore, cand_guard, cand_score = _evaluate(cand_redacted)
            if cand_score < best_score:
                best_redacted = cand_redacted
                best_restore, best_guard, best_score = cand_restore, cand_guard, cand_score
                repaired = True
            if best_score == 0:
                break

    return PrivateSimplifyResult(
        original=text,
        redacted_source=red.text,
        simplified=best_restore.text,
        level=level,
        redaction_count=red.count,
        restore=best_restore,
        guard=best_guard,
        attempts=attempts,
        repaired=repaired,
    )
