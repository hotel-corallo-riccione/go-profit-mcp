"""Data quality: which months are complete, and which documents look wrong.

GoProfit shows what was entered. If the payroll of a month is not entered yet, the report
shows a much better result for that month. These checks find such gaps, so the model
does not draw wrong conclusions.
"""

from __future__ import annotations

import asyncio
import statistics
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from . import tables
from .client import GoProfitClient, GoProfitError
from .parse import add_months

LABOUR_FILTER = "Lavoro"  # TipoCosto: "Costo del Lavoro"
FEWER_THAN_USUAL = 0.6  # Flag a month with less than 60% of the usual count.
LONG_PERIOD = 24  # months
ANNUAL = 12  # months: insurance, licences, contracts
UNIT_MIX_UP = 144  # "12 Anni": probably 12 months
FAR_PERIOD = 12  # months between document date and period start
OLD_REVIEW_DAYS = 30
MAX_CHECK_DAYS = 366
EXAMPLES = 5


def _month(day: str | None) -> str | None:
    return day[:7] if day else None


def _distance(month_a: str, month_b: str) -> int:
    ya, ma = (int(p) for p in month_a.split("-"))
    yb, mb = (int(p) for p in month_b.split("-"))
    return abs((ya * 12 + ma) - (yb * 12 + mb))


def _usual(values: list[int]) -> float:
    present = [v for v in values if v > 0]
    return statistics.median(present) if present else 0


# ------------------------------------------------------------------ data status


async def data_status(client: GoProfitClient, year: int, today: date) -> dict[str, Any]:
    """What is entered for each month of `year`, and what looks missing."""
    labour = await tables.fetch_all(
        client,
        tables.COSTS,
        max_rows=3000,
        filters={"TipoCosto": LABOUR_FILTER},
        params={"DataDocumentoDa": f"{year}-01-01", "DataDocumentoA": f"{year + 1}-03-31"},
    )
    revenue = await tables.fetch_all(
        client, tables.REVENUE, max_rows=5000, filters={"Anno": str(year)}
    )
    occupancy = await tables.fetch_all(
        client, tables.OCCUPANCY, max_rows=5000, filters={"AnnoOccupazione": str(year)}
    )
    review = await tables.fetch(
        client, tables.INVOICES_TO_REVIEW, sort="DataDocumento", descending=False, limit=1
    )
    latest = await tables.fetch(client, tables.COSTS, limit=1)
    return build_status(
        year,
        today,
        labour.rows,
        revenue.rows,
        occupancy.rows,
        invoices_to_review=review.total,
        oldest_invoice=review.rows[0]["document_date"] if review.rows else None,
        latest_cost_date=latest.rows[0]["document_date"] if latest.rows else None,
    )


def build_status(
    year: int,
    today: date,
    labour: list[dict[str, Any]],
    revenue: list[dict[str, Any]],
    occupancy: list[dict[str, Any]],
    *,
    invoices_to_review: int,
    oldest_invoice: str | None,
    latest_cost_date: str | None,
) -> dict[str, Any]:
    last_month = 12 if year < today.year else today.month if year == today.year else 0
    months = [f"{year}-{m:02d}" for m in range(1, last_month + 1)]
    labour_cost: dict[str, float] = defaultdict(float)
    labour_docs: dict[str, int] = defaultdict(int)
    for row in labour:
        start, count = row.get("period_start"), row.get("period_months")
        if not start or not count or row.get("net_amount") is None:
            continue
        for i in range(count):
            month = add_months(start, i)
            labour_cost[month] += row["net_amount"] / count
            labour_docs[month] += 1

    revenue_total: dict[str, float] = defaultdict(float)
    for row in revenue:
        if row.get("year") == year and row.get("month"):
            revenue_total[f"{year}-{row['month']:02d}"] += row.get("net_amount") or 0

    occupancy_rows: dict[str, int] = defaultdict(int)
    for row in occupancy:
        if row.get("year") == year and row.get("month"):
            occupancy_rows[f"{year}-{row['month']:02d}"] += 1

    usual_docs = _usual([labour_docs[m] for m in months])
    usual_occupancy = _usual([occupancy_rows[m] for m in months])
    current = f"{today.year}-{today.month:02d}"
    result = []
    for month in months:
        has_revenue = revenue_total[month] > 0
        issues = []
        if month == current:
            issues.append("month in progress: data is not complete yet")
        if has_revenue and not labour_docs[month]:
            issues.append("revenue but no labour cost: payroll not entered yet?")
        elif labour_docs[month] and labour_docs[month] < FEWER_THAN_USUAL * usual_docs:
            issues.append(
                f"fewer payroll documents than usual ({labour_docs[month]}, "
                f"usual {usual_docs:g}): payroll partly entered?"
            )
        if labour_docs[month] and not has_revenue:
            issues.append("labour cost but no revenue: revenue not entered yet?")
        if has_revenue and not occupancy_rows[month]:
            issues.append("revenue but no occupancy data")
        elif occupancy_rows[month] and occupancy_rows[month] < FEWER_THAN_USUAL * usual_occupancy:
            issues.append(
                f"fewer occupancy values than usual ({occupancy_rows[month]}, "
                f"usual {usual_occupancy:g})"
            )
        result.append(
            {
                "month": month,
                "revenue": round(revenue_total[month], 2),
                "labour_cost": round(labour_cost[month], 2),
                "payroll_documents": labour_docs[month],
                "occupancy_values": occupancy_rows[month],
                "issues": issues,
            }
        )
    return {
        "year": year,
        "months": result,
        "invoices_to_review": invoices_to_review,
        "oldest_invoice_to_review": oldest_invoice,
        "latest_cost_document": latest_cost_date,
        "note": "Labour cost is spread over the period of each payroll document. Revenue "
        "and occupancy come from the monthly entries. A closed month has no data and no "
        "issues.",
    }


# ------------------------------------------------------------------- data checks


def _document(row: dict[str, Any]) -> dict[str, Any]:
    keys = ("id", "document_date", "supplier", "document_number", "net_amount", "period")
    return {k: row.get(k) for k in keys if row.get(k) is not None}


async def check_data(
    client: GoProfitClient, date_from: date, date_to: date, today: date
) -> dict[str, Any]:
    """Look for suspicious cost documents with a document date in the range."""
    if (date_to - date_from).days > MAX_CHECK_DAYS:
        raise GoProfitError("The range is too long. Check at most one year at a time.")
    costs = await tables.fetch_all(
        client,
        tables.COSTS,
        max_rows=5000,
        params={"DataDocumentoDa": date_from.isoformat(), "DataDocumentoA": date_to.isoformat()},
    )
    # History of suppliers that have a long period in the range. The client limits how
    # many requests run at the same time.
    suppliers = sorted({r["supplier"] for r in costs.rows if _is_long(r) and r["supplier"]})

    async def load(supplier: str) -> list[dict[str, Any]]:
        page = await tables.fetch(
            client, tables.COSTS, filters={"RagioneSociale": supplier}, limit=100
        )
        return [r for r in page.rows if r.get("supplier") == supplier]

    pages = await asyncio.gather(*(load(s) for s in suppliers))
    history = dict(zip(suppliers, pages, strict=True))
    review = await tables.fetch(
        client, tables.INVOICES_TO_REVIEW, sort="DataDocumento", descending=False, limit=200
    )
    findings = find_issues(costs.rows, history, review.rows, today)
    return {
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "documents_checked": len(costs.rows),
        "findings": findings,
    }


def _is_long(row: dict[str, Any]) -> bool:
    return (row.get("period_months") or 0) >= LONG_PERIOD


def find_issues(
    costs: list[dict[str, Any]],
    history: dict[str, list[dict[str, Any]]],
    to_review: list[dict[str, Any]],
    today: date,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []

    def add(kind: str, message: str, row: dict[str, Any]) -> None:
        findings.append({"check": kind, "message": message, "document": _document(row)})

    # Long periods of suppliers whose other documents are yearly, grouped by supplier.
    # Equipment can be spread over years, also from a supplier that usually sends
    # monthly invoices, so a supplier without yearly documents is not flagged.
    long_by_supplier: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in costs:
        months = row.get("period_months")
        if months == UNIT_MIX_UP:
            add(
                "period_12_years",
                "The period is 12 years (144 months). Did you mean 12 months?",
                row,
            )
        elif _is_long(row) and row.get("supplier"):
            long_by_supplier[row["supplier"]].append(row)
        start, doc_month = row.get("period_start"), _month(row.get("document_date"))
        if start and doc_month and _distance(start, doc_month) > FAR_PERIOD:
            add(
                "period_far_from_date",
                f"The period starts in {start}, {_distance(start, doc_month)} months away "
                f"from the document date. Wrong year?",
                row,
            )
        if (row.get("net_amount") or 0) < 0 and "credito" not in (row.get("document_type") or ""):
            add("negative_amount", "Negative amount on a document that is not a credit note.", row)

    for supplier, rows in long_by_supplier.items():
        ids = {r.get("id") for r in rows}
        annual = [
            r for r in history.get(supplier, [])
            if r.get("period_months") == ANNUAL and r.get("id") not in ids
        ]  # fmt: skip
        if not annual:
            continue
        spans = sorted({r["period_months"] for r in rows})
        findings.append(
            {
                "check": "period_differs_from_supplier",
                "message": f"{supplier}: {len(rows)} documents with periods of "
                f"{', '.join(map(str, spans))} months, but {len(annual)} other documents of "
                "this supplier use 1 year. Equipment can have long periods; check that "
                "these are not yearly costs.",
                "documents": [_document(r) for r in rows[:EXAMPLES]],
            }
        )

    seen: dict[tuple, dict[str, Any]] = {}
    for row in costs:
        if not row.get("document_number"):
            continue
        key = (row.get("vat_id") or row.get("supplier"), row["document_number"])
        if key in seen and seen[key].get("id") != row.get("id"):
            first = seen[key]
            add(
                "possible_duplicate",
                f"Same supplier and document number as document {first.get('id')} "
                f"({first.get('date')}, {first.get('net_amount')} EUR).",
                row,
            )
        else:
            seen[key] = row

    limit = today - timedelta(days=OLD_REVIEW_DAYS)
    for row in to_review:
        day = row.get("document_date")
        if day and date.fromisoformat(day) < limit:
            findings.append(
                {
                    "check": "invoice_waiting_review",
                    "message": f"E-invoice from {day} still waits for review in the "
                    "Cassetto Fiscale.",
                    "document": {k: row.get(k) for k in ("id", "supplier", "document_number",
                                                          "net_amount") if row.get(k)},
                }
            )  # fmt: skip
    return findings
