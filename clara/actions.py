"""Source-linked action cards and conservative, offline relation checks.

This is a bounded RU/EN extractor, not a general semantic parser. Every card
quotes a single clause; unparsed clauses remain in `unresolved`. No model,
network, inferred actors, calendar arithmetic, or claim of completeness.
Offsets are Python Unicode code-point offsets into the exact submitted text.
"""
from __future__ import annotations

import re
from collections import defaultdict

from .facts import extract_dates, extract_quantities, inventory

MAX_TEXT = 100_000
_VERBS = {
    "pay": r"pay|pays|платит|платят|платить|уплатить|оплатить|оплатите|оплачивает|оплачивают|заплатить|заплатите",
    "submit": r"submit|submits|подать|подайте|подаёт|подает|подают",
    "provide": r"provide|provides|предоставить|предоставьте|предоставляет|предоставляют|представить",
    "send": r"send|sends|направить|направьте|направляет|направляют|отправить|отправьте",
    "attach": r"attach|attaches|приложить|приложите|прилагает|прилагают",
    "sign": r"sign|signs|подписать|подпишите|подписывает|подписывают",
    "visit": r"visit|visits|посетить|посетите|посещает|посещают|явиться",
    "notify": r"notify|notifies|уведомить|уведомляет|уведомляют|сообщить|сообщите",
    "return": r"return|returns|вернуть|верните|возвращает|возвращают",
    "review": r"review|reviews|рассмотреть|рассматривает|рассматривают",
    "receive": r"receive|receives|получить|получите|получает|получают",
}
_ACTION = re.compile(r"\b(?:" + "|".join(f"(?P<{k}>{v})" for k, v in _VERBS.items()) + r")\b", re.I)
_CONDITION = re.compile(
    r"\b(?:if|unless|except|provided that|если|кроме|за исключением|при условии|в случае)\b", re.I)
_DEADLINE = re.compile(
    r"\b(?:no later than|not before|by|before|within|after|не позднее|не ранее|до|в течение|после)\s+", re.I)
_MODAL = re.compile(
    r"\b(?:must not|shall not|may not|cannot|can't|can not|should not|"
    r"(?:is|are) not required to|(?:is|are) required to|do not have to|does not have to|need not|"
    r"must|shall|has to|have to|may|can|should|не обязан[аоы]?|не долж(?:ен|на|но|ны)|"
    r"обязан[аоы]?|долж(?:ен|на|но|ны)|необходимо|нужно|может|могут|вправе|следует|запрещено)\s*$", re.I)
_MONEY = re.compile(
    r"(?:[$€£₽]\s*\d[\d ,.]*|\b\d[\d ,.]*(?:руб(?:лей|ля|ль|\.)?|₽|доллар\w*|"
    r"евро|roubles?|rubles?|dollars?|USD|RUB|EUR|GBP|%))", re.I)
_NEG = re.compile(r"\b(?:not|не)\b", re.I)


def _normal(text: str) -> str:
    return re.sub(r"\s+", " ", text.casefold().replace("ё", "е")).strip(" .,:;!?—–-")


def _span(source: str, start: int, end: int) -> dict:
    while start < end and source[start].isspace():
        start += 1
    while end > start and source[end - 1].isspace():
        end -= 1
    return {"start": start, "end": end, "text": source[start:end]}


def _clauses(text: str) -> list[dict]:
    # A dot in a decimal, an identifier or a numeric date is not a boundary.
    # Abbreviations are left intact; ambiguous sentences stay visible for review.
    boundary = re.compile(r"[;\n]+|[!?](?=\s|$)|\.(?=\s|$)")
    start = 0
    out = []
    for m in boundary.finditer(text):
        if m.group() == "." and re.search(
                r"(?:\b[A-ZА-Я]|\bруб|\bг|\bMr|\bDr)$", text[max(start, m.start() - 32):m.start()]):
            continue
        s = _span(text, start, m.end())
        if s["text"]:
            out.append(s)
        start = m.end()
    s = _span(text, start, len(text))
    if s["text"]:
        out.append(s)
    return out


def _modality(modal: str, negated: bool) -> str:
    m = _normal(modal)
    if m in {"do not have to", "does not have to", "need not", "is not required to", "are not required to",
             "не обязан", "не обязана", "не обязано", "не обязаны"}:
        return "not_required"
    if m in {"must not", "shall not", "may not", "запрещено"}:
        return "prohibited"
    if negated or m.startswith("не долж") or m in {"cannot", "can't"}:
        return "negative"
    if m in {"may", "can", "может", "могут", "вправе"}:
        return "permitted"
    if m in {"should", "следует"}:
        return "recommended"
    if m:
        return "required"
    return "stated"


def _parse(source: str, span: dict, index: int) -> dict | None:
    text = span["text"]
    # Remove a bullet/number marker without changing evidence coordinates.
    lead = re.match(r"\s*(?:[-*•]|\d+[.)])\s+", text)
    start = lead.end() if lead else 0
    end = len(text.rstrip(".;!?"))
    condition = None
    cm = _CONDITION.search(text, start)
    if cm:
        if cm.start() == start:
            comma = text.find(",", cm.end())
            if comma < 0:
                return None
            condition = (cm.start(), comma)
            start = comma + 1
        else:
            condition = (cm.start(), end)
            end = cm.start()
    actions = list(_ACTION.finditer(text, start, end))
    if len(actions) != 1:
        return None
    verb = actions[0]
    prefix = text[start:verb.start()].strip(" ,")
    negative = bool(_NEG.search(prefix))
    # "does not pay" / "не платит" retain their negative force.
    modal_match = _MODAL.search(prefix)
    modal = modal_match.group().strip() if modal_match else ""
    actor = prefix[:modal_match.start()].strip() if modal_match else prefix
    actor = re.sub(r"\b(?:does not|do not|не)\s*$", "", actor, flags=re.I).strip()
    # Do not guess a subject from passive prose, questions, coordination or
    # a previous paragraph. Complex constructions require a human.
    if ("?" in text or len(actor.split()) > 7 or
            re.search(r"[,/:]|\b(?:and|or|и|или|чтобы|котор\w*|is|are|was|were|be|"
                      r"asks?|asked|requests?|wants?|просит|просил|просила|просили)\b", actor, re.I)):
        return None

    def field(a: int, b: int) -> dict | None:
        while b > a and text[b - 1] in " ,":
            b -= 1
        s = _span(source, span["start"] + a, span["start"] + b)
        return s if s["text"] else None

    # Only temporal-looking markers are deadlines: "send to office" is not.
    deadline = None
    for dm in _DEADLINE.finditer(text, verb.end(), end):
        tail = text[dm.end():end].strip(" ,")
        if re.search(r"\d|\b(?:days?|weeks?|months?|дн\w*|суток|недел\w*|месяц\w*)\b", tail, re.I):
            deadline = (dm.start(), end)
            break
    body_end = deadline[0] if deadline else end
    body = text[verb.end():body_end].strip(" ,")
    # Conjoined/elliptical actors cannot be assigned reliably by this parser.
    if re.search(r",\s*(?:а|но|and|but)\b|[—–]|\b(?:respectively|соответственно)\b", body, re.I):
        return None
    money = list(_MONEY.finditer(text, verb.end(), body_end))
    if len(money) > 1:
        return None
    amount = field(money[0].start(), money[0].end()) if money else None
    # A card is an extract, never an instruction generated from an assertion.
    return {
        "id": f"action-{index}", "evidence": span,
        "actor": actor or None,
        "action": verb.lastgroup,
        "action_text": field(verb.start(), body_end),
        "modality": _modality(modal, negative),
        "amount": amount,
        "deadline": field(*deadline) if deadline else None,
        "condition": field(*condition) if condition else None,
        "documents": field(verb.end(), body_end) if verb.lastgroup in {"submit", "provide", "attach"} else None,
    }


def action_plan(text: str, lang: str = "en") -> dict:
    """Build source-ordered extracts. Null means unextracted, not absent."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Document text must not be empty")
    if len(text) > MAX_TEXT:
        raise ValueError(f"Document exceeds {MAX_TEXT} characters; split it explicitly")
    if lang not in {"ru", "en"}:
        raise ValueError("Action plans currently support ru and en")
    spans = _clauses(text)
    items: list[dict] = []
    unresolved: list[dict] = []
    for span in spans:
        item = _parse(text, span, len(items) + 1)
        if item:
            items.append(item)
        else:
            unresolved.append(span)
    return {
        "version": 1, "method": "rules", "lang": lang, "source": text,
        "items": items, "unresolved": unresolved,
        "coverage": {"recognized": len(items), "total": len(spans)},
        "requires_review": True,
    }


def _value(field: dict | None, lang: str) -> str:
    if not field:
        return ""
    text = field["text"]
    dates, spans = extract_dates(text, lang)
    # Dates may be written differently but retain the same temporal operator.
    for (a, b), date in sorted(zip(spans, dates, strict=True), reverse=True):
        text = text[:a] + date + text[b:]
    text = re.sub(r"(\b\d{4}-\d{2}-\d{2})\s+(?:года|г\.?)(?=\s|$)", r"\1", text, flags=re.I)
    return _normal(text)


def _amount_value(field: dict | None, lang: str) -> str:
    if not field:
        return ""
    qs = extract_quantities(field["text"])
    if len(qs) == 1 and any(sym in qs[0] for sym in "$€£₽%"):
        return qs[0]
    return _value(field, lang)


def check_relations(source: str, output: str, lang: str = "en") -> dict:
    """Compare uniquely matched actor/action clauses. All findings are warnings.

    Repeated actor/action pairs are deliberately not guessed. Coverage and
    unmatched evidence are returned so an empty issues list is never a pass.
    """
    if lang not in {"ru", "en"}:
        return {"available": False, "reason": "unsupported_language", "issues": [], "compared": 0}
    if not source.strip() or not output.strip():
        return {"available": False, "reason": "empty_text", "issues": [], "compared": 0}
    a, b = action_plan(source, lang), action_plan(output, lang)
    left: dict[tuple[str, str], list[dict]] = defaultdict(list)
    right: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for plan, groups in ((a, left), (b, right)):
        for item in plan["items"]:
            if item["actor"]:
                actor = re.sub(r"^(?:the|a|an)\s+", "", _normal(item["actor"]))
                groups[(actor, item["action"])].append(item)
    issues = []
    compared = 0
    matched_left, matched_right = set(), set()
    for key in sorted(left.keys() & right.keys()):
        if len(left[key]) != 1 or len(right[key]) != 1:
            continue
        original, rewrite = left[key][0], right[key][0]
        matched_left.add(original["id"])
        matched_right.add(rewrite["id"])
        compared += 1
        changed = []
        if _amount_value(original["amount"], lang) != _amount_value(rewrite["amount"], lang):
            changed.append("amount")
        for name in ("deadline", "condition", "documents"):
            if _value(original[name], lang) != _value(rewrite[name], lang):
                changed.append(name)
        if original["modality"] != rewrite["modality"]:
            changed.append("modality")
        # Include fact association for values beyond explicit currency amounts.
        src_facts = inventory(original["evidence"]["text"], lang)
        out_facts = inventory(rewrite["evidence"]["text"], lang)
        if any(src_facts[k] != out_facts[k] for k in ("quantities", "measurements", "dates", "identifiers")):
            changed.append("facts")
        if changed:
            issues.append({
                "type": "relation_changed", "actor": original["actor"], "action": original["action"],
                "fields": changed, "source": original["evidence"], "output": rewrite["evidence"],
            })
    # A swapped/renamed actor or verb cannot be silently called unchanged.
    unmatched_source = [i["evidence"] for i in a["items"] if i["id"] not in matched_left]
    unmatched_output = [i["evidence"] for i in b["items"] if i["id"] not in matched_right]
    source_facts, output_facts = inventory(source, lang), inventory(output, lang)
    return {
        "available": True, "method": "rules", "compared": compared, "issues": issues,
        "source_coverage": a["coverage"], "output_coverage": b["coverage"],
        "unmatched_source": unmatched_source, "unmatched_output": unmatched_output,
        "unresolved_source": a["unresolved"], "unresolved_output": b["unresolved"],
        "requires_review": True,
        "same_fact_inventory": all(
            source_facts[k] == output_facts[k]
            for k in ("quantities", "dates", "identifiers")
        ),
    }
