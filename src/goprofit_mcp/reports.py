"""GoProfit reports: the USALI profit and loss tree.

Flow (same as the web app):
1. POST /gest/report.php with the filter fields and Azione=checkformpivot. GoProfit checks
   the filters and replies {"success": true, "url_location": "/gest/report.php?..."}.
2. GET url_location. The page has the data as JavaScript: `function getData() { return
   [...] }`. Each row is one leaf of the tree: path G1..G11 ("Label|drill-down link"),
   Anno (a year or "delta"), Mese (Italian month name), Valori (signed: revenue > 0,
   costs < 0). A node total is the sum of the leaves under it.

Below the data, the page has the KPI dashboard (see dashboard.py).

Department reports (for example "Food & Beverage") can be limited to some outlets with
`id_reparti_<id>` checkboxes. GoProfit lists them with
`POST /gest/funzionitrasversali.php Azione=get_ReportSelectReparti`. No checkbox = all.

The report page can be more than 10 MB, so parsed reports are cached for some minutes.
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import unquote_plus

from . import html
from .client import GoProfitClient, GoProfitError, parse_json
from .dashboard import DashRow, parse_dashboard
from .parse import amount, js_array, month_number, text

REPORT_PAGE = "/gest/report.php"
HELPERS = "/gest/funzionitrasversali.php"
KPI_PAGE = "/gest/indici.php"
SUMMARY_LABEL = "Sommario"

CompareWith = Literal[
    "none",
    "previous_year",
    "two_years_ago",
    "three_years_ago",
]
Depreciation = Literal["include", "exclude", "only"]
CostBehaviour = Literal["all", "fixed", "variable"]
CostType = Literal["all", "labour", "other"]

COMPARE_CODES: dict[str, str] = {
    "none": "0",
    "previous_year": "a-1",
    "two_years_ago": "a-2",
    "three_years_ago": "a-3",
    # GoProfit can also compare with budgets (bdg1-bdg3) and historic data (sto1-sto3).
    # This account has no data in them, so they are not offered. See DECISIONS D20.
}
DEPRECIATION_CODES = {"include": "inc", "exclude": "esc", "only": "solo"}
COST_BEHAVIOUR_CODES = {"all": "-1", "fixed": "1", "variable": "0"}
COST_TYPE_CODES = {"all": "-1", "labour": "l", "other": "ac"}

DELTA = "delta"


# --------------------------------------------------------------------- options


@dataclass
class ReportOptions:
    reports: dict[str, str]  # id -> label
    departments: dict[str, str]  # id -> label (departments of the summary report)
    years: list[int]
    structure_fields: dict[str, str]  # hidden "id_strutture_*" fields of the form

    @property
    def structure_ids(self) -> str:
        """Comma-separated property ids, as the web app sends them."""
        ids = sorted({v for v in self.structure_fields.values() if v.isdigit()}, key=int)
        return ",".join(ids)

    def report_id(self, name: str) -> str:
        wanted = name.strip().lower()
        for report_id, label in self.reports.items():
            if wanted in (report_id.lower(), label.lower()):
                return report_id
        matches = [rid for rid, label in self.reports.items() if wanted in label.lower()]
        if len(matches) == 1:
            return matches[0]
        raise GoProfitError(
            f"Unknown report {name!r}. Available: {', '.join(self.reports.values())}."
        )

    def department_ids(self, names: Iterable[str] | None) -> list[str]:
        if not names:
            return list(self.departments)
        result = []
        for name in names:
            wanted = name.strip().lower()
            found = [
                did
                for did, label in self.departments.items()
                if wanted in (did.lower(), label.lower())
            ]
            if not found:
                raise GoProfitError(
                    f"Unknown department {name!r}. "
                    f"Available: {', '.join(self.departments.values())}."
                )
            result.extend(found)
        return result


def parse_options(page: str) -> ReportOptions:
    """Read the report filter form (`form#reportfiltra`) of /gest/report.php."""
    doc = html.soup(page)
    form = doc.find("form", id="reportfiltra")
    if form is None:
        title = doc.title.get_text(" ", strip=True) if doc.title else ""
        raise GoProfitError(
            f"The GoProfit report page has no filter form (page title: {title!r}). "
            "Try again. If it fails again, the page changed."
        )

    select = form.find("select", attrs={"name": "id_report_pivot"})
    reports = {
        option["value"]: option.get_text(" ", strip=True)
        for option in (select.find_all("option") if select else [])
        if option.get("value") not in (None, "", "0")
    }

    departments = {}
    for box in form.find_all("input", attrs={"name": re.compile(r"^id_report_pivot2_")}):
        item = box.find_parent("li")
        departments[box["value"]] = item.get_text(" ", strip=True) if item else box["value"]

    year_select = form.find("select", attrs={"name": "annoda"})
    years = [
        int(option["value"])
        for option in (year_select.find_all("option") if year_select else [])
        if option.get("value", "0").isdigit() and option["value"] != "0"
    ]

    structure_fields = {}
    for tag in form.find_all("input", attrs={"name": re.compile(r"^id_strutture")}):
        kind = (tag.get("type") or "text").lower()
        if kind == "hidden" or (kind == "checkbox" and tag.has_attr("checked")):
            structure_fields[tag["name"]] = tag.get("value", "")
    return ReportOptions(reports, departments, years, structure_fields)


# ---------------------------------------------------------------------- request


@dataclass(frozen=True)
class ReportRequest:
    report: str = SUMMARY_LABEL
    year: int = 0
    start_month: int = 1
    months: int = 12
    compare_with: CompareWith = "previous_year"
    depreciation: Depreciation = "include"
    cost_behaviour: CostBehaviour = "all"
    cost_type: CostType = "all"
    average: bool = False
    departments: tuple[str, ...] = ()
    outlets: tuple[str, ...] = ()

    def fields(
        self, options: ReportOptions, outlets: dict[str, str] | None = None
    ) -> dict[str, str]:
        """Form fields for GoProfit. `outlets`: id -> label of the report's outlets."""
        if not 1 <= self.start_month <= 12:
            raise GoProfitError("start_month must be 1 to 12.")
        if not 1 <= self.months <= 36:
            raise GoProfitError("months must be 1 to 36.")
        if options.years and self.year not in options.years:
            raise GoProfitError(
                f"No data for year {self.year}. Years: {', '.join(map(str, options.years))}."
            )
        return {
            **options.structure_fields,
            "TipoCalcolo": "M" if self.average else "S",
            "id_report_pivot": options.report_id(self.report),
            **{
                f"id_report_pivot2_{did}": did
                for did in options.department_ids(self.departments or None)
            },
            "meseda": str(self.start_month),
            "annoda": str(self.year),
            "mesida": str(self.months),
            "annida": "1",
            "confrontacon": COMPARE_CODES[self.compare_with],
            "mostradeprezzamenti": DEPRECIATION_CODES[self.depreciation],
            "costifissi": COST_BEHAVIOUR_CODES[self.cost_behaviour],
            "tipocosto": COST_TYPE_CODES[self.cost_type],
            **{f"id_reparti_{oid}": oid for oid in _outlet_ids(self.outlets, outlets or {})},
            "Azione": "checkformpivot",
        }


def _outlet_ids(names: Iterable[str], outlets: dict[str, str]) -> list[str]:
    result = []
    for name in names:
        wanted = name.strip().lower()
        found = [oid for oid, label in outlets.items() if wanted in (oid, label.lower())]
        if not found:
            found = [oid for oid, label in outlets.items() if wanted in label.lower()]
        if len(found) != 1:
            available = ", ".join(outlets.values()) or "none (use the 'Sommario' departments)"
            raise GoProfitError(f"Unknown outlet {name!r} for this report. Available: {available}.")
        result.append(found[0])
    return result


# ------------------------------------------------------------------------ data


@dataclass(frozen=True)
class Leaf:
    path: tuple[str, ...]
    column: str  # a year ("2026") or "delta"
    month: int | None
    value: float


@dataclass
class ReportData:
    label: str
    leaves: list[Leaf]
    top_suppliers: list[dict[str, Any]]
    dashboard: list[DashRow] = field(default_factory=list)

    @property
    def columns(self) -> list[str]:
        found = {leaf.column for leaf in self.leaves}
        years = sorted((c for c in found if c != DELTA), reverse=True)
        return years + ([DELTA] if DELTA in found else [])


def _segment(value: Any) -> str:
    return (text(str(value).split("|", 1)[0]) or "") if value else ""


def parse_report(page: str, label: str, year: int = 0) -> ReportData:
    rows = js_array(page, "getData")
    if rows is None:
        raise GoProfitError("The GoProfit report page has no data (getData). The page changed.")
    leaves = []
    for row in rows:
        path = tuple(s for s in (_segment(row.get(f"G{i}")) for i in range(1, 12)) if s)
        value = amount(row.get("Valori"))
        if not path or value is None:
            continue
        leaves.append(Leaf(path, str(row.get("Anno") or ""), month_number(row.get("Mese")), value))

    suppliers: dict[str, float] = {}
    for row in js_array(page, "GetDataBarFornitori") or []:
        name = text(row.get("Fornitore"))
        cost = amount(row.get("Costo"))
        if name and cost is not None:
            suppliers[name] = suppliers.get(name, 0.0) + cost
    top = [
        {"supplier": name, "cost": round(cost, 2)}
        for name, cost in sorted(suppliers.items(), key=lambda item: -abs(item[1]))
    ]
    return ReportData(
        label=label, leaves=leaves, top_suppliers=top, dashboard=parse_dashboard(page, year)
    )


def parse_outlets(reply: dict[str, Any]) -> dict[str, str]:
    """Read the outlet checkboxes from the get_ReportSelectReparti reply."""
    fragment = unquote_plus(str(reply.get("SelectReparti") or ""))
    outlets = {}
    for box in html.soup(fragment).find_all("input", attrs={"name": re.compile(r"^id_reparti_")}):
        item = box.find_parent("li")
        outlets[box["value"]] = item.get_text(" ", strip=True) if item else box["value"]
    return outlets


def parse_kpi_catalogue(page: str) -> dict[str, str]:
    """Read acronym -> description from the Indici page (first description wins)."""
    result: dict[str, str] = {}
    for tr in html.soup(page).find_all("tr"):
        cells = [" ".join(td.get_text(" ", strip=True).split()) for td in tr.find_all("td")]
        if len(cells) >= 3 and cells[1] and cells[2]:
            result.setdefault(cells[1], cells[2])
    return result


# ------------------------------------------------------------------------ tree


@dataclass
class _Node:
    name: str
    path: tuple[str, ...]
    values: dict[str, float] = field(default_factory=dict)
    months: dict[int, dict[str, float]] = field(default_factory=dict)
    children: dict[str, _Node] = field(default_factory=dict)


def build_tree(
    data: ReportData, *, depth: int = 3, branch: str | None = None, by_month: bool = False
) -> list[dict[str, Any]]:
    """Sum the leaves into a tree and return the nodes in display order.

    `branch` starts the tree at the first node whose name contains the text.
    `depth` is the number of levels from the start node.
    """
    roots: dict[str, _Node] = {}
    wanted = branch.strip().lower() if branch else None
    for leaf in data.leaves:
        start = 0
        if wanted:
            start = next((i for i, s in enumerate(leaf.path) if wanted in s.lower()), -1)
            if start < 0:
                continue
        level_nodes = roots
        for i in range(start, min(len(leaf.path), start + depth)):
            name = leaf.path[i]
            node = level_nodes.get(name)
            if node is None:
                node = level_nodes[name] = _Node(name, leaf.path[: i + 1])
            node.values[leaf.column] = node.values.get(leaf.column, 0.0) + leaf.value
            if by_month and leaf.month:
                month = node.months.setdefault(leaf.month, {})
                month[leaf.column] = month.get(leaf.column, 0.0) + leaf.value
            level_nodes = node.children

    if wanted and not roots:
        raise GoProfitError(f"No part of the report matches {branch!r}.")

    columns = data.columns
    result: list[dict[str, Any]] = []

    def visit(nodes: Mapping[str, _Node], level: int) -> None:
        for node in nodes.values():
            item: dict[str, Any] = {
                "level": level,
                "name": node.name,
                "path": " > ".join(node.path),
                "values": {c: round(node.values.get(c, 0.0), 2) for c in columns},
            }
            if by_month:
                item["months"] = {
                    str(m): {c: round(v.get(c, 0.0), 2) for c in columns}
                    for m, v in sorted(node.months.items())
                }
            result.append(item)
            visit(node.children, level + 1)

    visit(roots, 1)
    return result


# ---------------------------------------------------------------------- service


class Reports:
    """Report access with a cache. One instance per client."""

    def __init__(self, client: GoProfitClient, ttl: float = 600.0, max_entries: int = 12) -> None:
        self.client = client
        self.ttl = ttl
        self.max_entries = max_entries
        self._options: tuple[float, ReportOptions] | None = None
        self._outlets: dict[str, tuple[float, dict[str, str]]] = {}
        self._kpis: tuple[float, dict[str, str]] | None = None
        self._departments: tuple[float, dict[str, str]] | None = None
        self._cache: dict[tuple, tuple[float, ReportData]] = {}

    def _fresh(self, stamp: float) -> bool:
        return time.monotonic() - stamp < self.ttl

    async def options(self) -> ReportOptions:
        if self._options and self._fresh(self._options[0]):
            return self._options[1]
        try:
            options = parse_options((await self.client.get(REPORT_PAGE)).text)
        except GoProfitError:
            # GoProfit can send another page one time, for example after a login.
            options = parse_options((await self.client.get(REPORT_PAGE)).text)
        self._options = (time.monotonic(), options)
        return options

    async def outlets(self, report: str) -> dict[str, str]:
        """Outlets (id -> label) of a department report. Empty for the summary."""
        options = await self.options()
        report_id = options.report_id(report)
        cached = self._outlets.get(report_id)
        if cached and self._fresh(cached[0]):
            return cached[1]
        reply = parse_json(
            await self.client.post_form(
                HELPERS,
                {
                    "Azione": "get_ReportSelectReparti",
                    "id_report_pivot": report_id,
                    "id_strutture_concat": options.structure_ids,
                },
            )
        )
        outlets = parse_outlets(reply) if reply.get("success") else {}
        self._outlets[report_id] = (time.monotonic(), outlets)
        return outlets

    async def departments(self) -> dict[str, str]:
        """All departments (id -> name), from the cost search form."""
        from .allocations import load_departments

        if self._departments and self._fresh(self._departments[0]):
            return self._departments[1]
        departments = await load_departments(self.client)
        self._departments = (time.monotonic(), departments)
        return departments

    async def kpi_descriptions(self) -> dict[str, str]:
        """KPI acronym -> description, from the Indici page."""
        if self._kpis and self._fresh(self._kpis[0]):
            return self._kpis[1]
        page = await self.client.get(KPI_PAGE, params={"Azione": "elenco_indici"})
        descriptions = parse_kpi_catalogue(page.text)
        self._kpis = (time.monotonic(), descriptions)
        return descriptions

    async def run(self, request: ReportRequest, *, refresh: bool = False) -> ReportData:
        """Get a report. `refresh` skips the cache (for example after new entries)."""
        options = await self.options()
        outlets = await self.outlets(request.report) if request.outlets else None
        fields = request.fields(options, outlets)
        key = tuple(sorted(fields.items()))
        now = time.monotonic()
        cached = self._cache.get(key)
        if cached and self._fresh(cached[0]) and not refresh:
            return cached[1]

        reply = parse_json(await self.client.post_form(REPORT_PAGE, fields))
        if not reply.get("success") or not reply.get("url_location"):
            problems = [text(v) for v in (reply.get("fields") or {}).values()]
            detail = "; ".join(p for p in problems if p) or "no reason given"
            raise GoProfitError(f"GoProfit refused the report filters: {detail}")
        page = await self.client.get(unquote_plus(reply["url_location"]))
        data = parse_report(page.text, options.reports[fields["id_report_pivot"]], request.year)

        if len(self._cache) >= self.max_entries:
            oldest = min(self._cache, key=lambda k: self._cache[k][0])
            del self._cache[oldest]
        self._cache[key] = (now, data)
        return data
