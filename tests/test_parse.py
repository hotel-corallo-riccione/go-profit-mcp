from __future__ import annotations

import pytest

from goprofit_mcp.parse import (
    add_months,
    amount,
    date_iso,
    find_id,
    first_line,
    integer,
    js_array,
    month_number,
    parse_period,
    text,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("12.345,00 &euro;", 12345.0),
        ("98,76 &euro;", 98.76),
        ("7.654,32", 7654.32),
        ("12.50", 12.5),
        ("-1234.56", -1234.56),
        (1234, 1234.0),
        ("None", None),
        ("", None),
        (None, None),
        ("abc", None),
    ],
)
def test_amount(value, expected):
    assert amount(value) == expected


def test_integer():
    assert integer("2026") == 2026
    assert integer("None") is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("15/03/2026", "2026-03-15"),
        ("1/2/2026", "2026-02-01"),
        ("2026-04-30", "2026-04-30"),
        ("", None),
        ("domani", None),
    ],
)
def test_date_iso(value, expected):
    assert date_iso(value) == expected


def test_text():
    assert text('<span class="">Clienti  Presenze</span>') == "Clienti Presenze"
    assert text("da Inizio Marzo<br>per 2.0 Mesi") == "da Inizio Marzo per 2.0 Mesi"
    assert text("Food &amp; Beverage") == "Food & Beverage"
    assert text("None") is None
    assert text("  ") is None


def test_first_line_drops_counter():
    value = '<div class="alert">Camere -> Camere Occupate<br>2/5</div>'
    assert first_line(value) == "Camere -> Camere Occupate"


def test_month_number():
    assert month_number("Gennaio") == 1
    assert month_number("dicembre") == 12
    assert month_number("January") is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("da Inizio Ottobre 2026 per 1.0 Mesi", ("2026-10", 1)),
        ("da Inizio Marzo 2026<br>per 3.0 Mesi", ("2026-03", 3)),
        ("da Inizio Novembre 2026 per 12 Anni", ("2026-11", 144)),
        ("da Inizio Gennaio 2026 per 1 Anni", ("2026-01", 12)),
        ("Dal 01/03/2026 al 31/05/2026", ("2026-03", 3)),
        ("Impostata per Singoli Articoli", (None, None)),
        (None, (None, None)),
    ],
)
def test_parse_period(value, expected):
    assert parse_period(value) == expected


def test_add_months():
    assert add_months("2026-11", 3) == "2027-02"
    assert add_months("2026-01", 0) == "2026-01"
    assert add_months("2026-12", 1) == "2027-01"


def test_find_id():
    html = '<a href="/x.php?Azione=a&id_movimenti=1000001&id_cassetto_scansionati=5">'
    assert find_id(html, "id_movimenti") == 1000001
    assert find_id(html, "id_cassetto_scansionati") == 5
    assert find_id('<input data-id_riga="4242">', "data-id_riga") == 4242
    assert find_id(html, "id_fornitori") is None
    assert find_id(None, "id") is None


def test_js_array():
    page = 'x function getData() { return [{"a": "]"}, {"b": 2}] } function other() {}'
    assert js_array(page, "getData") == [{"a": "]"}, {"b": 2}]
    assert js_array(page, "missing") is None
    assert js_array("function getData() { return [broken", "getData") is None
