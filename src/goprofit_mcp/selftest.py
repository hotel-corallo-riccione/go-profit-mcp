"""Check that the GoProfit endpoints still look as this server expects.

Read only. Needs a saved session: it never starts a login (no email codes).
Run it after a GoProfit update, or when a tool gives strange results.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from . import allocations, tables
from .client import GoProfitClient
from .reports import SUMMARY_LABEL, ReportRequest, Reports

REQUIRED_FIELDS = {
    "costs": ("id", "document_date", "supplier", "net_amount"),
    "revenue": ("year", "month", "net_amount"),
    "occupancy": ("year", "month", "metric", "value"),
    "suppliers": ("id", "name"),
    "payments": ("id", "due_date", "amount"),
    "invoices_to_review": ("id", "document_date"),
    "cost_lines": ("document_id", "month", "department", "account", "value"),
}
# Other sections (for example the KPIs) need occupancy data, so they can be missing.
REQUIRED_SECTIONS = {"totals"}


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    seconds: float


async def run_selftest(client: GoProfitClient, today: date) -> list[Check]:
    results: list[Check] = []

    async def check(name: str, test: Callable[[], Awaitable[str]]) -> None:
        start = time.monotonic()
        try:
            detail = await test()
            ok = True
        except Exception as error:  # Report every failure, then go on.
            detail, ok = f"{type(error).__name__}: {error}", False
        results.append(Check(name, ok, detail, time.monotonic() - start))

    session = await client.session_info()
    if session is None:
        return [Check("session", False, "No GoProfit session. Run: goprofit-mcp login", 0.0)]
    results.append(Check("session", True, f"{session['remaining_seconds']} s left", 0.0))

    reports = Reports(client)
    state: dict[str, Any] = {}

    async def options() -> str:
        found = await reports.options()
        assert SUMMARY_LABEL in found.reports.values(), "no 'Sommario' report"
        assert found.years, "no years"
        assert found.structure_ids, "no property id"
        state["options"] = found
        return f"{len(found.reports)} reports, years {found.years[0]}-{found.years[-1]}"

    await check("report options", options)

    async def outlets() -> str:
        names = [label for label in state["options"].reports.values() if label != SUMMARY_LABEL]
        found = {name: await reports.outlets(name) for name in names[:3]}
        return ", ".join(f"{name}: {len(items)} outlets" for name, items in found.items())

    if "options" in state:
        await check("report outlets", outlets)

    async def report() -> str:
        month = today.month - 1 or 12
        year = today.year if today.month > 1 else today.year - 1
        data = await reports.run(
            ReportRequest(year=year, start_month=month, months=1, compare_with="none")
        )
        sections = {row.section for row in data.dashboard}
        missing = REQUIRED_SECTIONS - sections
        assert data.leaves, "getData has no rows"
        assert not missing, f"dashboard sections missing: {sorted(missing)}"
        return (
            f"{year}-{month:02d}: {len(data.leaves)} rows, sections: {', '.join(sorted(sections))}"
        )

    if "options" in state:
        await check("report (Sommario, last month)", report)

    async def cost_lines() -> str:
        departments = await reports.departments()
        month = today.month - 1 or 12
        year = today.year if today.month > 1 else today.year - 1
        params = allocations.search_params(year, month, 1, state["options"].structure_ids, [])
        page = await tables.fetch(client, allocations.COST_LINES, limit=1, params=params)
        if page.rows:
            empty = [f for f in REQUIRED_FIELDS["cost_lines"] if page.rows[0].get(f) is None]
            assert not empty, f"fields not read: {empty}"
        return f"{len(departments)} departments, {page.total} lines in {year}-{month:02d}"

    if "options" in state:
        await check("cost lines (last month)", cost_lines)

    async def catalogue() -> str:
        found = await reports.kpi_descriptions()
        assert found, "no KPIs"
        return f"{len(found)} KPI descriptions"

    await check("KPI catalogue", catalogue)

    for table in (
        tables.COSTS,
        tables.REVENUE,
        tables.OCCUPANCY,
        tables.SUPPLIERS,
        tables.PAYMENTS,
        tables.INVOICES_TO_REVIEW,
    ):

        async def listing(table: tables.Table = table) -> str:
            page = await tables.fetch(client, table, limit=1)
            if not page.rows:
                return f"{page.total} rows (empty, fields not checked)"
            empty = [f for f in REQUIRED_FIELDS[table.name] if page.rows[0].get(f) is None]
            assert not empty, f"fields not read: {empty}"
            return f"{page.total} rows"

        await check(f"list {table.name}", listing)
    return results
