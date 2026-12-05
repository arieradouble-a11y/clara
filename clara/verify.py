"""Faithfulness verification — the heart of Clara.

Any model can shorten text. The value here is proving the shortened text did
not silently drop a deadline, flip a negation, swap a dosage unit, or invent a
number. This module compares the deterministic fact inventory of the source
against the output and reports drift. Numbers, measurements/units, dates, and
identifiers are hard signals; negation/obligation/condition/relation deltas are
review warnings for a human to confirm.

SCOPE — what this does NOT do, stated plainly because the difference is easy to
misread as a stronger guarantee than it is:

    This checks that a TRANSFORMATION PRESERVED ITS INPUT. It needs a source
    text. In an ordinary chat turn, where a model answers from its parameters,
    there is no source and there is nothing to check against. Checking a
    simplification against the model's own answer proves the simplification is
    faithful to a possibly-hallucinated original. It does not check anything
    against the world.

Two consequences the callers must honour:

  * Never render an affirmative "verified". `FaithfulnessReport.ok` is fine as an
    internal boolean, but a green tick reads as "these facts are true" — and a
    rewrite can preserve every number, date and negation while inverting the
    sense of a clause. Surface LOSSES; let the diff be the trust surface. This
    matters most for readers who cannot independently check a claim.
  * Frame it as what it is: an implementation of ATAG 2.0 SC B.1.2.1
    (preserve-or-warn after a transformation, a W3C Recommendation since 2015),
    not a novel guarantee.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from .actions import check_relations
from .facts import inventory


@dataclass
class FaithfulnessReport:
    dropped_quantities: list[str] = field(default_factory=list)
    invented_quantities: list[str] = field(default_factory=list)
    dropped_dates: list[str] = field(default_factory=list)
    invented_dates: list[str] = field(default_factory=list)
    dropped_identifiers: list[str] = field(default_factory=list)
    invented_identifiers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    relations: dict = field(default_factory=dict)
    dropped_measurements: list[str] = field(default_factory=list)
    invented_measurements: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """True when no hard facts were dropped or invented. Warnings do not
        flip this — they ask a human to look, they don't condemn the output."""
        return not (
            self.dropped_quantities
            or self.invented_quantities
            or self.dropped_measurements
            or self.invented_measurements
            or self.dropped_dates
            or self.invented_dates
            or self.dropped_identifiers
            or self.invented_identifiers
        )


def _diff(src: Counter, out: Counter) -> tuple[list[str], list[str]]:
    dropped = sorted((src - out).elements())
    invented = sorted((out - src).elements())
    return dropped, invented


def verify(source: str, output: str, lang: str = "en") -> FaithfulnessReport:
    s, o = inventory(source, lang), inventory(output, lang)
    dq, iq = _diff(s["quantities"], o["quantities"])
    dm, im = _diff(s["measurements"], o["measurements"])
    dd, idt = _diff(s["dates"], o["dates"])
    di, ii = _diff(s["identifiers"], o["identifiers"])

    warnings: list[str] = []
    # Compare total negative force (explicit + implicit) on both sides so both:
    #   - "not permitted" -> "forbidden" stays clean, AND
    #   - "forbidden" -> "allowed" (dropped implicit negation) IS caught.
    src_neg = s["negation"] + s["implicit_negation"]
    out_neg = o["negation"] + o["implicit_negation"]
    if src_neg > out_neg:
        warnings.append(
            f"Negation may be lost: source has {src_neg} negation word(s), "
            f"simplified has {out_neg}. Verify the meaning was not inverted."
        )
    if s["obligation"] and o["obligation"] < s["obligation"]:
        warnings.append(
            f"Obligation may be weakened: source has {s['obligation']} obligation "
            f"word(s) (must/shall/required), simplified has {o['obligation']}."
        )
    if s["condition"] and o["condition"] < s["condition"]:
        warnings.append(
            f"A condition may be dropped: source has {s['condition']} condition "
            f"word(s) (if/unless/except), simplified has {o['condition']}."
        )

    # Relation findings remain review warnings, preserving `ok`'s existing
    # narrow meaning (hard fact inventory only). Full evidence travels in JSON.
    relations = check_relations(source, output, lang) if max(len(source), len(output)) <= 100_000 else {
        "available": False, "reason": "text_too_long", "issues": [], "compared": 0,
    }
    if relations["issues"]:
        if lang == "ru":
            warnings.append("Возможно, изменена связь действия с суммой, сроком или условием. "
                            "Сопоставьте исходный и изменённый фрагменты в проверке связей.")
        else:
            warnings.append("An action's amount, deadline, condition or force may have changed. "
                            "Compare the source and rewrite in the relation report.")
    return FaithfulnessReport(
        dropped_quantities=dq,
        invented_quantities=iq,
        dropped_dates=dd,
        invented_dates=idt,
        dropped_identifiers=di,
        invented_identifiers=ii,
        warnings=warnings,
        relations=relations,
        dropped_measurements=dm,
        invented_measurements=im,
    )
