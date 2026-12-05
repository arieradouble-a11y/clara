from clara.facts import extract_dates, extract_identifiers, extract_quantities, inventory


def test_numbers_and_dates():
    inv = inventory("Pay 1,200 dollars by 2024-01-31.")
    assert inv["quantities"]["1200"] == 1
    assert inv["dates"]["2024-01-31"] == 1


def test_iso_and_month_name_normalize_equal():
    a, _ = extract_dates("Due 2024-01-31.")
    b, _ = extract_dates("Due January 31, 2024.")
    assert a == b == ["2024-01-31"]


def test_percent_normalizes():
    assert "50%" in extract_quantities("A 50% discount")
    assert "50%" in extract_quantities("A 50 percent discount")


def test_currency_symbol():
    assert "$1000" in extract_quantities("The fine is $1,000.")


def test_year_inside_date_not_counted_as_quantity():
    inv = inventory("The deadline is 2024-01-31.")
    assert inv["quantities"] == {}  # 2024 / 01 / 31 belong to the date, not quantities


def test_number_words_become_digits():
    assert "500" in inventory("Pay five hundred dollars.")["quantities"]


def test_number_words_hyphenated():
    assert "23" in inventory("There are twenty-three items.")["quantities"]


def test_bare_small_number_word_is_not_a_quantity():
    # "one" in prose is not an amount — don't invent a quantity from it.
    assert inventory("Give me one moment.")["quantities"] == {}


def test_russian_number_word():
    assert "500" in inventory("Штраф пятьсот рублей.", lang="ru")["quantities"]


def test_identifiers_captured():
    assert extract_identifiers("Submit Form 27A and Section 12B.") == ["27a", "12b"]
    assert extract_identifiers("Use Model X1 on A4 paper.") == ["x1", "a4"]


def test_identifiers_exclude_ordinals_units_and_formats():
    # The tokens a naive rule wrongly grabs — all excluded (no uppercase / ordinal).
    for text in ["the 2nd form", "save as mp3", "weighs 5kg", "100km away", "runs 24h"]:
        assert extract_identifiers(text) == [], text


def test_identifier_number_part_still_counts_as_quantity():
    # "27A" keeps its "27" as a quantity (so a faithful copy stays clean) AND
    # surfaces the whole id (so a changed suffix is catchable).
    inv = inventory("Form 27A")
    assert inv["quantities"]["27"] == 1
    assert inv["identifiers"]["27a"] == 1


def test_negation_and_obligation_counted():
    inv = inventory("You must not enter unless you have a permit.")
    assert inv["negation"] >= 1
    assert inv["obligation"] >= 1
    assert inv["condition"] >= 1


def test_decimal_commas_and_european_thousands():
    assert extract_quantities("Ставка 12,5% и 1 250,50 руб.") == ["12.5%", "1250.5"]
    assert extract_quantities("Rate 12.5% and 1,250.50") == ["12.5%", "1250.5"]
    assert extract_quantities("Betrag 1.250,50 EUR") == ["€1250.5"]
    assert extract_quantities("Fee 500.00") == ["500"]


def test_trailing_and_leading_currency_match():
    assert extract_quantities("$500") == extract_quantities("500 USD") == extract_quantities("500$") == ["$500"]
    assert extract_quantities("₽1 500") == extract_quantities("1 500 ₽") == extract_quantities("1500 RUB") == ["₽1500"]
    assert extract_quantities("€15,50") == extract_quantities("15,50 €") == ["€15.5"]
    # Trailing currency must not steal the prefix symbol of the next number.
    assert extract_quantities("10 $500") == ["10", "$500"]


def test_negative_numbers_preserved_without_breaking_ranges():
    assert extract_quantities("Хранить при -15°C") == ["-15"]
    assert extract_quantities("Температура −15°C") == ["-15"]
    assert extract_quantities("Balance -$500") == ["-$500"]
    assert extract_quantities("Срок 10-20 дней") == ["10", "20"]
    assert extract_quantities("Штраф - 500 рублей") == ["500"]


def test_newlines_do_not_merge_numbers():
    assert extract_quantities("Пункт 1\n500 рублей") == ["1", "500"]


def test_cyrillic_and_hyphenated_identifiers():
    assert extract_identifiers("Подайте Форму 27А и Приложение 3Б по 145-ФЗ.") == ["27а", "3б", "145-фз"]
    # Russian lowercase ordinals and hyphenated adjectives are still excluded.
    for text in ["3-й этап", "5-дневный срок", "2024-го года"]:
        assert extract_identifiers(text) == [], text


def test_russian_declined_number_words():
    assert "500" in inventory("Штраф до пятисот рублей.", lang="ru")["quantities"]
    assert "2000" in inventory("Свыше двух тысяч рублей.", lang="ru")["quantities"]
    assert "25" in inventory("В течение двадцати пяти дней.", lang="ru")["quantities"]
    assert "350" in inventory("От трёхсот пятидесяти рублей.", lang="ru")["quantities"]
