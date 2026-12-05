"""Golden-set regression guard for the faithfulness checker.

No model involved — this pins the behaviour of the deterministic `verify` layer
against known-good and known-bad rewrites, so a change to normalization or the
language data can't silently reintroduce a false positive (a faithful rewrite
flagged) or a false negative (a real drop/inversion missed).

Start small; grow it from real documents and bug reports. A faithful pair should
come back completely clean (ok, no warnings); an unfaithful pair must be caught
by *something* (a dropped/invented fact or a warning).
"""
import pytest

from clara.verify import verify

# fmt: off
FAITHFUL = [
    ("en", "date reformat", "You must pay 500 dollars by 2024-01-31.",
     "You must pay 500 dollars by 31 January 2024."),
    ("en", "number words", "Pay five hundred dollars.", "Pay 500 dollars."),
    ("en", "number words reverse", "The fee is 500 dollars.", "The fee is five hundred dollars."),
    ("en", "negation re-expressed", "It is not permitted to enter.", "Entry is forbidden."),
    ("en", "percent kept", "You get a 50% discount.", "You get a 50 percent discount."),
    ("en", "identifier kept", "Submit Form 27A by 2024-01-31.",
     "Send Form 27A by 31 January 2024."),
    ("ru", "date reformat", "Оплатите 500 рублей до 2024-01-31.",
     "Заплатите 500 рублей до 31 января 2024."),
    ("ru", "number words", "Штраф пятьсот рублей.", "Штраф 500 рублей."),
    ("es", "spanish date", "Pague 500 euros antes del 2024-01-31.",
     "Pague 500 euros antes del 31 de enero de 2024."),
    ("de", "german date", "Zahlen Sie 500 Euro bis 2024-01-31.",
     "Zahlen Sie 500 Euro bis zum 31. Januar 2024."),
    ("ru", "decimal comma", "Ставка составляет 12,5% от суммы 1 250,50 ₽.",
     "Процент равен 12.5% от 1250.5 RUB."),
    ("ru", "trailing currency", "Размер пошлины составляет 1 500 ₽.",
     "Пошлина: 1500 RUB."),
    ("ru", "declined number words", "Компенсация до пятисот рублей и свыше двух тысяч рублей.",
     "Выплата до 500 рублей и более 2000 рублей."),
    ("ru", "cyrillic id kept", "Подайте Форму 27А согласно закону 145-ФЗ до 2026-09-30.",
     "Отправьте Форму 27А по 145-ФЗ до 30 сентября 2026 года."),
    ("en", "currency position", "You must pay $500.00 before 2025-03-15.",
     "You must pay 500 USD before 15 March 2025."),
    ("de", "eu thousands and comma", "Die Gebühr beträgt 1.250,50 €.",
     "Die Gebühr ist €1250.50."),
    ("ru", "negative temperature kept", "Хранить препарат при температуре -18°C.",
     "Держите лекарство при −18°C."),
]

UNFAITHFUL = [
    ("en", "dropped amount", "Pay 500 dollars by 2024-01-31.", "Pay by 2024-01-31."),
    ("en", "changed amount", "The fine is 500 dollars.", "The fine is 600 dollars."),
    ("en", "dropped date", "Apply before 2024-01-31.", "Apply soon."),
    ("en", "inverted negation", "You must not enter.", "You must enter."),
    ("en", "changed identifier", "Submit Form 27A.", "Submit Form 27B."),
    ("ru", "dropped amount", "Штраф 500 рублей.", "Штраф есть."),
    ("es", "dropped date", "Pague antes del 2024-01-31.", "Pague pronto."),
    ("ru", "changed decimal comma", "Ставка налога 12,5%.", "Ставка налога 12,8%."),
    ("ru", "changed cyrillic id", "Подайте Форму 27А.", "Подайте Форму 27Б."),
    ("ru", "changed law id", "Согласно закону 145-ФЗ.", "Согласно закону 145-ПП."),
    ("ru", "flipped negative sign", "Хранить при -15°C.", "Хранить при 15°C."),
    ("en", "flipped negative balance", "Your balance is -$500.", "Your balance is $500."),
    ("ru", "dropped declined number", "Штраф до пятисот рублей.", "Возможен штраф."),
]
# fmt: on


def _clean(r) -> bool:
    return r.ok and not r.warnings


@pytest.mark.parametrize("lang,note,source,rewrite", FAITHFUL, ids=[f"{c[0]}-{c[1]}" for c in FAITHFUL])
def test_faithful_rewrites_are_clean(lang, note, source, rewrite):
    r = verify(source, rewrite, lang=lang)
    assert _clean(r), (
        f"false positive [{lang}: {note}] — dropped={r.dropped_quantities} "
        f"invented={r.invented_quantities} dates={r.dropped_dates}/{r.invented_dates} "
        f"ids={r.dropped_identifiers}/{r.invented_identifiers} warnings={r.warnings}"
    )


@pytest.mark.parametrize("lang,note,source,rewrite", UNFAITHFUL, ids=[f"{c[0]}-{c[1]}" for c in UNFAITHFUL])
def test_unfaithful_rewrites_are_caught(lang, note, source, rewrite):
    r = verify(source, rewrite, lang=lang)
    assert not _clean(r), f"missed a real change [{lang}: {note}]"


def test_benchmark_corpus_precision_and_recall():
    from scripts.eval_benchmark import run_benchmark

    res = run_benchmark()
    assert res["total"] >= 50
    assert res["recall"] >= 0.95, f"recall regressed: {res}"
    assert res["precision"] >= 0.95, f"precision regressed: {res}"
