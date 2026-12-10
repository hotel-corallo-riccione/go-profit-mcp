from __future__ import annotations

import pytest

from goprofit_mcp.dashboard import _column_keys, dash_number, merge, parse_dashboard, section_key

from .fixtures import DASHBOARD_CHANGES, DASHBOARD_VALUES


@pytest.mark.parametrize(
    ("cell", "expected"),
    [
        ("512.345 €", (512345.0, "eur")),
        ("31,40 €", (31.4, "eur")),
        ("-1.234,5 %", (-1234.5, "pct")),
        ("-123.4 %", (-123.4, "pct")),
        ("6.2 %", (6.2, "pct")),
        ("2.345 %", (2345.0, "pct")),
        ("-3.456", (-3456.0, "number")),
        ("0,12", (0.12, "number")),
        ("", (None, "number")),
        ("n.d.", (None, "number")),
    ],
)
def test_dash_number(cell, expected):
    assert dash_number(cell) == expected


def test_column_keys_follow_the_year():
    headers = ["Novembre 2026", "Dicembre", "Gennaio", "Media", "Media ponderata", "Totale"]
    assert _column_keys(headers, 2026) == [
        "2026-11",
        "2026-12",
        "2027-01",
        "average",
        "weighted_average",
        "total",
    ]
    assert _column_keys(["Marzo", "Aprile"], 2025) == ["2025-03", "2025-04"]


def test_section_key():
    assert section_key("Dati di Occupazione  o Consumo") == "occupancy"
    assert section_key("Indici") == "kpis"
    assert section_key("Nuova Sezione / Test") == "nuova_sezione_test"


def test_parse_dashboard():
    rows = parse_dashboard(DASHBOARD_VALUES, 2026)
    by_name = {(r.section, r.name, r.unit): r for r in rows}

    totals = by_name[("totals", "Ricavi", "eur")]
    assert totals.cells == {"period": 1000.0}
    assert by_name[("totals", "Ricavi", "pct")].cells == {"period": 100.0}

    cost = by_name[("kpis", "CostPAC", "eur")]
    assert cost.title == "Indici"
    assert cost.cells == {
        "2026-11": 31.4,
        "2026-12": 22.1,
        "2027-01": None,
        "weighted_average": 26.8,
    }
    assert by_name[("kpis", "FI", "number")].cells["weighted_average"] == 1.15
    guests = by_name[("occupancy", "Clienti Presenze", "number")]
    assert guests.cells["2027-01"] == 1.0 and guests.cells["total"] == 8101.0
    assert by_name[("labour_cost", "Costo del lavoro interno", "pct")].cells["average"] == 44.5


def test_merge_values_and_changes():
    current = parse_dashboard(DASHBOARD_VALUES, 2026)
    changes = parse_dashboard(DASHBOARD_CHANGES, 2026)
    sections = merge(current, changes, {"CostPAC": "Cost per guest"})
    by_section = {s["section"]: s for s in sections}

    assert by_section["totals"]["rows"][0] == {
        "name": "Ricavi",
        "unit": "eur",
        "values": {"period": 1000},
        "pct_of_revenue": {"period": 100},
        "change": {"period": -110},
        "change_pct": {"period": -8.3},
    }
    cost = by_section["kpis"]["rows"][0]
    assert cost["description"] == "Cost per guest"
    assert cost["values"] == {"2026-11": 31.4, "2026-12": 22.1, "weighted_average": 26.8}
    assert cost["change"]["weighted_average"] == 1.48

    occupancy = {r["name"]: r for r in by_section["occupancy"]["rows"]}
    assert "change" not in occupancy["Giorni Apertura"]  # GoProfit shows days, not a change.
    assert by_section["labour_cost"]["rows"][0]["unit"] == "pct"

    # "Fornitore Due" is only in the top 10 of the comparison page.
    assert [r["name"] for r in by_section["top_suppliers"]["rows"]] == ["Fornitore Uno"]
    assert by_section["top_suppliers"]["rows"][0]["pct_of_revenue"]["total"] == 6.2


def test_merge_drops_rows_that_are_all_zero():
    rows = parse_dashboard(
        "<h4>Costo del Lavoro</h4><table><tr><th></th><th>Marzo 2026</th><th>Totale</th></tr>"
        "<tr><td>Costo del lavoro interno</td><td>40 %</td><td>40 %</td></tr>"
        "<tr><td>Costo del lavoro esterno</td><td>0 %</td><td>0.0 %</td></tr></table>",
        2026,
    )
    names = [r["name"] for s in merge(rows) for r in s["rows"]]
    assert names == ["Costo del lavoro interno"]


def test_merge_filters():
    current = parse_dashboard(DASHBOARD_VALUES, 2026)
    sections = merge(current, sections={"kpis"}, by_month=False)
    assert [s["section"] for s in sections] == ["kpis"]
    assert sections[0]["rows"][0]["values"] == {"weighted_average": 26.8}
