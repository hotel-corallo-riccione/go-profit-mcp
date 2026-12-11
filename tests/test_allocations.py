from __future__ import annotations

import pytest

from goprofit_mcp.allocations import (
    COST_LINES,
    department_ids,
    parse_departments,
    search_params,
    summarize,
)
from goprofit_mcp.client import GoProfitError

from .fixtures import SEARCH_FORM, cost_line


def test_line_converter():
    line = COST_LINES.convert(cost_line(42, "Alimenti -> Pesce", "-1.234,50 &euro;"))
    assert line == {
        "document_id": 42,
        "supplier": "Fornitore Uno",
        "vat_id": "01234567890",
        "document_date": "2026-03-15",
        "document_number": "N42",
        "month": "2026-03",
        "department": "Ristorante",
        "account": "Alimenti -> Pesce",
        "value": -1234.5,
        "notes": None,
    }


def test_departments():
    departments = parse_departments(SEARCH_FORM)
    assert departments == {"901": "Bar", "902": "Ristorante Uno", "903": "Ristorante Due"}
    assert department_ids(["bar", "Ristorante Due"], departments) == ["901", "903"]
    with pytest.raises(GoProfitError, match="Unknown department 'Ristorante'"):
        department_ids(["Ristorante"], departments)  # Two matches.
    with pytest.raises(GoProfitError, match="Available: Bar, Ristorante Uno"):
        department_ids(["Spa"], departments)


def test_search_params():
    assert search_params(2026, 9, 2, "7", []) == {
        "AnnoDa": "2026",
        "MeseDa": "9",
        "ValorePeriodo": "2",
        "NumeroStrutture": "1",
        "id_strutture_concat_work": "7",
    }
    params = search_params(2026, 1, 12, "7,8", ["901", "903"])
    assert params["NumeroStrutture"] == "2"
    assert params["id_reparti_901"] == "901" and params["id_reparti_903"] == "903"
    assert params["id_reparti_concat_work"] == "901,903"


def test_summarize():
    lines = [
        COST_LINES.convert(cost_line(1, "Alimenti -> Pesce", "-100,00")),
        COST_LINES.convert(cost_line(1, "Alimenti -> Pesce", "-50,00", month="4")),
        COST_LINES.convert(cost_line(2, "Bevande -> Vino", "-30,00")),
    ]
    result = summarize(lines)
    assert result["lines"] == 3 and result["documents"] == 2
    assert result["value"] == -180.0
    assert result["by_month"] == {"2026-03": -130.0, "2026-04": -50.0}
    assert result["by_account"][0] == {"name": "Alimenti -> Pesce", "value": -150.0}


def test_summarize_shows_the_rest_as_other():
    lines = [COST_LINES.convert(cost_line(n, f"Conto {n}", f"-{n},00")) for n in range(1, 6)]
    result = summarize(lines, top=2)
    assert result["by_account"] == [
        {"name": "Conto 5", "value": -5.0},
        {"name": "Conto 4", "value": -4.0},
        {"name": "other (3 accounts)", "value": -6.0},
    ]
    assert sum(item["value"] for item in result["by_account"]) == result["value"]
    assert "5 accounts" in result["note"]
    assert "note" not in summarize(lines)
