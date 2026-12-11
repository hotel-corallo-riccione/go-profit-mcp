from __future__ import annotations

from datetime import date

from goprofit_mcp.checks import build_status, find_issues

TODAY = date(2026, 6, 15)


def payroll(start: str, amount: float = 1000.0, months: int = 1, n: int = 0) -> dict:
    return {"id": n, "period_start": start, "period_months": months, "net_amount": amount}


def revenue(month: int, amount: float = 5000.0) -> dict:
    return {"year": 2026, "month": month, "net_amount": amount}


def occupancy(month: int) -> dict:
    return {"year": 2026, "month": month, "metric": "Clienti Presenze", "value": 10}


def status(labour, revenue_rows, occupancy_rows, today=TODAY):
    result = build_status(
        2026,
        today,
        labour,
        revenue_rows,
        occupancy_rows,
        invoices_to_review=3,
        oldest_invoice="2026-05-01",
        latest_cost_date="2026-06-10",
    )
    return {m["month"]: m for m in result["months"]}, result


def test_status_finds_gaps():
    labour = [payroll(f"2026-0{m}", n=i) for m in (1, 2, 3, 4) for i in range(4)]
    labour += [payroll("2026-05")]  # Only 1 of the usual 4 documents.
    rows = [revenue(m) for m in (1, 2, 3, 4, 5, 6)]
    occ = [occupancy(m) for m in (1, 2, 3, 5, 6) for _ in range(5)]
    months, result = status(labour, rows, occ)

    assert list(months) == ["2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06"]
    assert months["2026-01"]["issues"] == []
    assert months["2026-01"]["labour_cost"] == 4000
    assert months["2026-04"]["issues"] == ["revenue but no occupancy data"]
    assert "fewer payroll documents than usual (1, usual 4)" in months["2026-05"]["issues"][0]
    june = months["2026-06"]["issues"]
    assert june[0].startswith("month in progress")
    assert "payroll not entered yet" in june[1]
    assert result["invoices_to_review"] == 3


def test_status_spreads_long_periods_and_ignores_closed_months():
    labour = [payroll("2025-12", amount=3000, months=3)]
    months, _ = status(labour, [], [], today=date(2027, 1, 10))
    assert months["2026-01"]["labour_cost"] == 1000
    assert months["2026-02"]["labour_cost"] == 1000
    assert "labour cost but no revenue" in months["2026-01"]["issues"][0]
    assert months["2026-07"]["issues"] == []  # Closed: no data, no issue.
    assert len(months) == 12


def test_status_of_a_future_year_is_empty():
    months, _ = status([], [], [], today=date(2025, 5, 1))
    assert months == {}


def cost(n, supplier="Fornitore Uno", number=None, day="2026-05-10", start="2026-05", months=1,
         amount=100.0, kind="Fattura"):  # fmt: skip
    return {
        "id": n,
        "document_date": day,
        "supplier": supplier,
        "vat_id": None,
        "document_number": number,
        "net_amount": amount,
        "document_type": kind,
        "period": f"per {months} mesi",
        "period_start": start,
        "period_months": months,
    }


def test_find_issues():
    costs = [
        cost(1, "Assicura SpA", months=60),
        cost(2, start="2025-01"),  # 16 months before the document date.
        cost(3, amount=-50.0),
        cost(4, amount=-20.0, kind="Nota di credito"),
        cost(5, "Fornitore Due", number="A1"),
        cost(6, "Fornitore Due", number="A1"),
        cost(7, "Macchine Srl", months=48),  # Equipment from a monthly supplier: fine.
        cost(11, "Polizze Srl", months=144),
    ]
    history = {
        "Assicura SpA": [cost(1, "Assicura SpA", months=60), cost(8, "Assicura SpA", months=12)],
        "Macchine Srl": [cost(7, "Macchine Srl", months=48), cost(12, "Macchine Srl", months=1)],
        "Polizze Srl": [cost(11, "Polizze Srl", months=144)],
    }
    to_review = [
        {"id": 9, "supplier": "Fornitore Tre", "document_date": "2026-04-01", "net_amount": 1.0},
        {"id": 10, "supplier": "Fornitore Tre", "document_date": "2026-06-01"},
    ]
    findings = find_issues(costs, history, to_review, TODAY)
    found = [
        (f["check"], f["document"]["id"] if "document" in f else [d["id"] for d in f["documents"]])
        for f in findings
    ]
    assert found == [
        ("period_far_from_date", 2),
        ("negative_amount", 3),
        ("period_12_years", 11),
        ("period_differs_from_supplier", [1]),
        ("possible_duplicate", 6),
        ("invoice_waiting_review", 9),
    ]
    assert findings[3]["message"].startswith("Assicura SpA: 1 documents with periods of 60")
