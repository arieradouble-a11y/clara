"""Deterministic fact extraction — the backbone of the faithfulness layer.

We pull out the pieces that MUST survive simplification unchanged: quantities
(numbers, money, percentages) and dates. These are checked deterministically —
no LLM, no network — which is what makes the faithfulness report trustworthy: a
dropped deadline or a flipped amount is a hard, reproducible signal.

Language-specific vocabulary (month names, negation/obligation/condition words,
the word alphabet) comes from the language pack; the mechanics here are shared.
"""
from __future__ import annotations

import re
from collections import Counter

from .lang import get_pack

# Number / money / percent — language-independent (digits). One pass so a value
# is not counted twice. Supports:
#   - optional leading negative sign (-15, −15, -$500) when not part of a range/token
#   - currency symbol or ISO code before OR after the number ($500, 500 USD, 500 ₽)
#   - US/EN comma thousands (1,200.50), EU dot thousands (1.200,50), space/NBSP
#     thousands (1 250,50), and decimal commas or dots (12,5% == 12.5%)
_NUM_PART = (
    r"\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d+)?"
    r"|\d{1,3}(?:\.\d{3})+,\d+"
    r"|\d{1,3}(?:,\d{3})+(?:\.\d+)?(?!\d)"
    r"|\d+(?:[.,]\d+)?"
)
_CUR_TOK = r"[$€£₽]|\b(?:usd|eur|rub|gbp)\b"
_PCT_TOK = r"%|\bpercent\b|\bпроцент\w*|\bprozent\w*|\bpor\s+ciento\b|\bpour\s+cent\b|\bpourcent\w*"
_QTY_RE = re.compile(
    rf"(?<!\w)(?P<sign>[-−])?"
    rf"(?:(?P<cur_pre>{_CUR_TOK})[ \t\u00a0\u202f]*)?"
    rf"(?P<num>{_NUM_PART})"
    rf"(?:[ \t\u00a0\u202f]*(?P<pct>{_PCT_TOK})"
    rf"|[ \t\u00a0\u202f]*(?P<cur_post>{_CUR_TOK})(?![ \t\u00a0\u202f]*\d))?",
    re.IGNORECASE,
)

# Canonical unit groups for deterministic measurement/dosage/deadline checks.
# Ordered so compound units ("business days", "рабочих дней") beat bare "days".
_UNIT_GROUPS: list[tuple[str, str]] = [
    ("mcg", r"mcg|µg|μg|мкг|micrograms?|микрограмм\w*"),
    ("mg", r"mg|мг|milligrams?|миллиграмм\w*"),
    ("kg", r"kg|кг|kilograms?|килограмм\w*"),
    ("g", r"grams?|гр\.?|грамм\w*|g"),
    ("ml", r"ml|мл|milliliters?|millilitres?|миллилитр\w*"),
    ("l", r"liters?|litres?|литр\w*"),
    ("iu", r"iu|ме"),
    ("°c", r"°\s*c|℃|degrees?\s+celsius|градус\w*\s+цельси\w*"),
    ("°f", r"°\s*f|℉|degrees?\s+fahrenheit|градус\w*\s+фаренгейт\w*"),
    ("workday", (
        r"(?:business|working)\s+days?"
        r"|рабоч\w*\s+(?:дн\w*|день|суток|сутки)"
        r"|werktag(?:e|en|s)?"
        r"|d[ií]as?\s+h[aá]biles?"
        r"|jours?\s+ouvr[eéa]\w*"
    )),
    ("day", (
        r"(?:calendar\s+)?days?"
        r"|(?:календарн\w*\s+)?(?:дн\w*|день|суток|сутки)"
        r"|(?:kalender)?tag(?:e|en)?"
        r"|d[ií]as?(?:\s+(?:naturales|calendario))?"
        r"|jours?(?:\s+calendaires)?"
    )),
    ("hour", r"hours?|hrs?|час(?:а|ов|у|ом|е|ам|ами|ах)?|stund(?:e|en)|horas?|heures?|h"),
    ("min", r"minutes?|mins?|минут\w*|мин\.?|minut(?:e|en)|minutos?"),
    ("week", r"weeks?|недел\w*|woche(?:n)?|semanas?|semaines?"),
    ("month", r"months?|месяц\w*|monat(?:e|en)?|mes(?:es)?|mois"),
    ("year", r"years?|yrs?|год(?:а|у|ом|е|ов|ам|ами|ах)?|лет|jahr(?:e|en)?|a[ñn]os?|ans?"),
    ("km", r"km|км|kilometers?|kilometres?|километр\w*"),
    ("cm", r"cm|см|centimeters?|centimetres?|сантиметр\w*"),
    ("mm", r"mm|мм|millimeters?|millimetres?|миллиметр\w*"),
    ("m", r"meters?|metres?|метр\w*"),
]
_UNIT_ALT = "|".join(f"(?P<u_{i}>{pat})" for i, (_canon, pat) in enumerate(_UNIT_GROUPS))
_UNIT_CANON = {f"u_{i}": canon for i, (canon, _pat) in enumerate(_UNIT_GROUPS)}
_UNIT_BOUNDARY = r"(?![A-Za-zА-Яа-яЁёÄÖÜäöüßÁÉÍÓÚÜÑáéíóúüñÀÂÄÇÉÈÊËÎÏÔÖÙÛÜŸŒÆàâäçéèêëîïôöùûüÿœæ])"
_MEAS_RE = re.compile(
    rf"(?<!\w)(?P<sign>[-−])?(?P<num>{_NUM_PART})[ \t\u00a0\u202f]*(?:{_UNIT_ALT}){_UNIT_BOUNDARY}",
    re.IGNORECASE,
)
_UNIT_HEAD_RE = re.compile(rf"[ \t\u00a0\u202f]+(?:{_UNIT_ALT}){_UNIT_BOUNDARY}", re.IGNORECASE)

_ISO_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")            # 2024-01-31
_SLASH_RE = re.compile(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{2,4})\b")  # 31/01/2024 or 31.01.2024

_pattern_cache: dict[str, list] = {}


def _date_patterns(pack) -> list:
    if pack.code in _pattern_cache:
        return _pattern_cache[pack.code]
    pats = [("iso", _ISO_RE), ("slash", _SLASH_RE)]
    if pack.months:
        m = "|".join(sorted(pack.months, key=len, reverse=True))
        pats.append(("mdy", re.compile(rf"\b({m})\.?\s+(\d{{1,2}}),?\s+(\d{{4}})\b", re.IGNORECASE)))
        # day [.] [de] month [.] [de] year — covers "31 January 2024", "10. Januar 2024",
        # "10 de enero de 2024", "31 января 2024".
        pats.append(("dmy", re.compile(
            rf"\b(\d{{1,2}})\.?\s+(?:de\s+)?({m})\.?\s+(?:de\s+)?(\d{{4}})\b", re.IGNORECASE)))
    _pattern_cache[pack.code] = pats
    return pats


def _norm_date(tag: str, m: re.Match, months: dict) -> str:
    """Normalize to YYYY-MM-DD so the same date in different formats compares
    equal. Falls back to the lowercased raw string if the parts don't add up."""
    g = m.groups()
    try:
        if tag == "iso":
            y, mo, d = int(g[0]), int(g[1]), int(g[2])
        elif tag == "mdy":
            mo, d, y = months[g[0].lower().rstrip(".")], int(g[1]), int(g[2])
        elif tag == "dmy":
            d, mo, y = int(g[0]), months[g[1].lower().rstrip(".")], int(g[2])
        else:  # slash — ambiguous D/M vs M/D; the part >12 is the day
            a, b, y = int(g[0]), int(g[1]), int(g[2])
            if y < 100:
                y += 2000
            if a > 12:
                d, mo = a, b
            elif b > 12:
                d, mo = b, a
            else:
                d, mo = a, b
        return f"{y:04d}-{mo:02d}-{d:02d}"
    except (KeyError, ValueError):
        return m.group(0).lower()


def extract_dates(text: str, lang: str = "en") -> tuple[list[str], list[tuple[int, int]]]:
    pack = get_pack(lang)
    dates: list[str] = []
    spans: list[tuple[int, int]] = []
    for tag, rx in _date_patterns(pack):
        for m in rx.finditer(text or ""):
            dates.append(_norm_date(tag, m, pack.months))
            spans.append((m.start(), m.end()))
    return dates, spans


def _mask(text: str, spans: list[tuple[int, int]]) -> str:
    if not spans:
        return text
    chars = list(text)
    for s, e in spans:
        for i in range(s, e):
            chars[i] = " "
    return "".join(chars)


def _norm_number(raw: str) -> str:
    """Normalize thousands separators and decimal commas/dots into a canonical form.

    Examples: '1,200' -> '1200', '1 250,50' -> '1250.5', '1.250,50' -> '1250.5',
    '12,5' -> '12.5', '500.00' -> '500'.
    """
    s = re.sub(r"[ \u00a0\u202f]", "", raw)
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")  # 1.250,50 -> 1250.50
        else:
            s = s.replace(",", "")                    # 1,250.50 -> 1250.50
    elif "," in s:
        if re.fullmatch(r"\d{1,3}(?:,\d{3})+", s):
            s = s.replace(",", "")                    # 1,200 -> 1200
        else:
            s = s.replace(",", ".")                   # 12,5 -> 12.5
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s


def _norm_currency(raw: str) -> str:
    return (raw.lower()
            .replace("usd", "$").replace("eur", "€")
            .replace("gbp", "£").replace("rub", "₽"))


def extract_quantities(text: str) -> list[str]:
    """Canonical quantity tokens: '1200', '12.5%', '$1200', '-15'."""
    out: list[str] = []
    for m in _QTY_RE.finditer(text or ""):
        num = _norm_number(m.group("num"))
        sign = "-" if m.group("sign") else ""
        cur_raw = m.group("cur_pre") or m.group("cur_post")
        if m.group("pct"):
            out.append(sign + num + "%")
        elif cur_raw:
            out.append(sign + _norm_currency(cur_raw) + num)
        else:
            out.append(sign + num)
    return out


_LETTERS_RE = re.compile(r"[^\W\d_]+", re.UNICODE)  # runs of letters, any language

# Alphanumeric identifiers — "Form 27A", "Форма 27А", "145-ФЗ", "Model X1". The
# number part alone ("27") already survives as a quantity, so a faithful rewrite
# passes; the danger is a *changed* suffix ("27A" -> "27B", "27А" -> "27Б") that
# the number check can't see. We capture the whole token so that difference is caught.
#
# Precision matters more than recall for a hard signal, so we require an
# uppercase Latin or Cyrillic letter alongside a digit. That's how official
# documents actually write identifiers, and it cleanly excludes the tokens a
# naive rule wrongly grabs: ordinals ("2nd", "3-й"), formats ("mp3"), and glued
# units ("5kg", "100km", "24h") — all lowercase.
_ID_RE = re.compile(
    r"\b(?=[A-Za-zА-Яа-яЁё0-9-]*[A-Za-zА-Яа-яЁё])"
    r"(?=[A-Za-zА-Яа-яЁё0-9-]*\d)"
    r"[A-Za-zА-Яа-яЁё0-9]+(?:-[A-Za-zА-Яа-яЁё0-9]+)*\b"
)
_ORDINAL_RE = re.compile(r"^\d+(?:st|nd|rd|th)$", re.IGNORECASE)
_UPPER_RE = re.compile(r"[A-ZА-ЯЁ]")


def extract_identifiers(text: str) -> list[str]:
    """Alphanumeric identifiers as canonical lowercase tokens ('27a'). See _ID_RE
    for why we require an uppercase letter (precision over recall)."""
    out: list[str] = []
    for m in _ID_RE.finditer(text or ""):
        tok = m.group(0)
        if _ORDINAL_RE.match(tok) or not _UPPER_RE.search(tok):
            continue
        out.append(tok.lower())
    return out


def _words_to_number(run: list, units: dict, scales: dict, join: set) -> int:
    result, current = 0, 0
    for tok in run:
        if tok in join:
            continue
        if tok in units:
            current += units[tok]
        elif tok in scales:
            s = scales[tok]
            if s == 100:
                current = (current or 1) * 100          # "five hundred" -> 500
            else:
                current = (current or 1) * s
                result += current
                current = 0
    return result + current


def _iter_number_word_runs(text: str, pack):
    """Yield (value, count, end_offset) for spelled-out number runs in `text`."""
    units = pack.number_units
    if not units:
        return
    scales, join = pack.number_scales, pack.number_join
    matches = list(_LETTERS_RE.finditer(text or ""))
    i, n = 0, len(matches)
    while i < n:
        run: list[str] = []
        count = 0
        last_end = 0
        while i < n:
            tok = matches[i].group(0).lower()
            if tok in units or tok in scales or (run and tok in join):
                if run and (text or "")[last_end:matches[i].start()].strip("- \t\u00a0\u202f"):
                    break
                if tok not in join:
                    count += 1
                run.append(tok)
                last_end = matches[i].end()
                i += 1
            else:
                break
        if count:
            yield _words_to_number(run, units, scales, join), count, last_end
        else:
            i += 1


def _extract_number_words(text: str, pack) -> list[str]:
    """Spelled-out numbers as canonical digit strings, so "five hundred" matches
    "500" and "ten business days" matches "10 business days". Emits values >= 100,
    runs of >= 2 number words, or values >= 2 directly followed by a unit."""
    out: list[str] = []
    for value, count, end_pos in _iter_number_word_runs(text, pack):
        if value >= 100 or count >= 2 or (value >= 2 and _UNIT_HEAD_RE.match(text or "", end_pos)):
            out.append(str(value))
    return out


def _matched_unit(m: re.Match) -> str | None:
    for group_name, canon in _UNIT_CANON.items():
        if m.group(group_name) is not None:
            return canon
    return None


def extract_measurements(text: str, lang: str = "en", *, _masked: str | None = None) -> list[str]:
    """Canonical value+unit pairs ('500 mg', '10 workday', '-18 °c').

    Catches medical dosage unit swaps (mg <-> ml, mcg <-> mg), legal deadline
    shifts (business days <-> calendar days, hours <-> days), and temperature
    scale flips (°C <-> °F). Also resolves spelled-out numbers directly followed
    by a unit ('двадцати пяти дней' -> '25 day', 'ten business days' -> '10 workday').
    """
    pack = get_pack(lang)
    if _masked is None:
        _, spans = extract_dates(text, lang)
        masked = _mask(text or "", spans)
    else:
        masked = _masked

    out: list[str] = []
    for m in _MEAS_RE.finditer(masked):
        unit = _matched_unit(m)
        if not unit:
            continue
        num = _norm_number(m.group("num"))
        sign = "-" if m.group("sign") else ""
        out.append(f"{sign}{num} {unit}")

    for value, _count, end_pos in _iter_number_word_runs(masked, pack):
        if value >= 2:
            um = _UNIT_HEAD_RE.match(masked, end_pos)
            if um:
                unit = _matched_unit(um)
                if unit:
                    out.append(f"{value} {unit}")
    return out


# Deadline idioms like "no later than <date>" / "не позднее <date>" are commonly
# simplified to "by <date>" / "до <date>" without inverting meaning.
_DEADLINE_IDIOM_RE = re.compile(r"\b(?:no\s+later\s+than|не\s+позднее)\b", re.IGNORECASE)


def inventory(text: str, lang: str = "en") -> dict:
    pack = get_pack(lang)
    dates, spans = extract_dates(text, lang)
    masked = _mask(text or "", spans)
    quantities = extract_quantities(masked) + _extract_number_words(masked, pack)
    measurements = extract_measurements(text, lang, _masked=masked)
    neg_text = _DEADLINE_IDIOM_RE.sub(" ", text or "")
    return {
        "quantities": Counter(quantities),
        "measurements": Counter(measurements),
        "identifiers": Counter(extract_identifiers(masked)),
        "dates": Counter(dates),
        "negation": len(pack.negation_re.findall(neg_text)),
        "implicit_negation": len(pack.negation_implicit_re.findall(neg_text)),
        "obligation": len(pack.obligation_re.findall(text or "")),
        "condition": len(pack.condition_re.findall(text or "")),
    }
