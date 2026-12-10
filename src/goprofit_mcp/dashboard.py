"""The KPI dashboard of a GoProfit report page.

Below the P&L data, a report page has HTML tables under headings: Totali, Utilizzo dei
Ricavi, Andamento Economico, Break Even Point, Indici (KPIs), Dati di Occupazione o
Consumo, Profitti dei Reparti, Costi Fissi / Costi Variabili, Costo del Lavoro,
Top 10 Altri Costi, Top 10 Fornitori.

Most sections are a pair of tables with the same rows: one in euro (or plain numbers) and
one in percent. What the numbers mean depends on the report filter:
- No comparison: values, and percent of revenue.
- With a comparison: change in euro, and change in percent.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from . import html
from .parse import MONTHS_IT

SECTION_KEYS = {
    "totali": "totals",
    "utilizzo dei ricavi": "revenue_use",
    "andamento economico": "monthly_results",
    "break even point": "break_even",
    "indici": "kpis",
    "dati di occupazione o consumo": "occupancy",
    "profitti dei reparti (inclusi ammortamenti)": "department_profits",
    "costi fissi / costi variabili": "fixed_variable_costs",
    "costo del lavoro": "labour_cost",
    "top 10 altri costi": "top_costs",
    "top 10 fornitori": "top_suppliers",
}
SUMMARY_COLUMNS = {"media": "average", "media ponderata": "weighted_average", "totale": "total"}
SUMMARY_KEYS = {"period", *SUMMARY_COLUMNS.values()}
# Rows that GoProfit shows as plain values also in comparison mode.
NO_CHANGE_ROWS = {"Giorni Apertura"}

_THOUSANDS_ONLY = re.compile(r"-?\d{1,3}(\.\d{3})+")


def section_key(title: str) -> str:
    cleaned = " ".join(title.lower().split())
    return SECTION_KEYS.get(cleaned) or re.sub(r"[^a-z0-9]+", "_", cleaned).strip("_")


def dash_number(cell: str) -> tuple[float | None, str]:
    """Read a dashboard cell. Returns (value, unit). unit is 'eur', 'pct' or 'number'.

    GoProfit mixes formats: '1.234,5 %' (Italian), '123.4 %' (dot decimal in average
    columns), '3.456' and '2.345 %' (dot as thousands separator).
    """
    text = " ".join(cell.split())
    unit = "eur" if "€" in text else "pct" if "%" in text else "number"
    raw = text.replace("€", "").replace("%", "").replace(" ", "").replace("\xa0", "")
    if not raw:
        return None, unit
    if "," in raw:
        raw = raw.replace(".", "").replace(",", ".")
    elif _THOUSANDS_ONLY.fullmatch(raw):
        raw = raw.replace(".", "")
    try:
        return float(raw), unit
    except ValueError:
        return None, unit


@dataclass(frozen=True)
class DashRow:
    section: str  # key, for example "kpis"
    title: str  # GoProfit heading, for example "Indici"
    name: str
    unit: str  # "eur", "pct" or "number"
    cells: dict[str, float | None]  # column key -> value


def _column_keys(headers: list[str], year: int) -> list[str]:
    """'Settembre 2026', 'Ottobre', 'Media' -> '2026-09', '2026-10', 'average'."""
    keys = []
    current_year = year
    last_month = 0
    for header in headers:
        lowered = header.lower().strip()
        if lowered in SUMMARY_COLUMNS:
            keys.append(SUMMARY_COLUMNS[lowered])
            continue
        parts = lowered.split()
        if parts and parts[0] in MONTHS_IT:
            month = MONTHS_IT.index(parts[0]) + 1
            if len(parts) > 1 and parts[1].isdigit():
                current_year = int(parts[1])
            elif month < last_month:
                current_year += 1
            last_month = month
            keys.append(f"{current_year}-{month:02d}")
        else:
            keys.append(lowered or "value")
    return keys


def parse_dashboard(page: str, year: int) -> list[DashRow]:
    """Read all dashboard tables of a report page. `year` is the first year of the report."""
    doc = html.soup(page)
    rows: list[DashRow] = []
    for table in doc.find_all("table"):
        heading = table.find_previous(["h4", "h5", "h6"])
        title = heading.get_text(" ", strip=True) if heading else ""
        if not title:
            continue
        grid = [
            [cell.get_text(" ", strip=True) for cell in tr.find_all(["th", "td"])]
            for tr in table.find_all("tr")
        ]
        grid = [line for line in grid if line]
        if len(grid) < 2:
            continue
        key = section_key(title)
        header = grid[0]
        if header[0]:
            # Transposed table (Totali): names in the header, one row of values.
            for name, cell in zip(header, grid[1], strict=False):
                value, unit = dash_number(cell)
                rows.append(DashRow(key, title, name, unit, {"period": value}))
            continue
        columns = _column_keys(header[1:], year)
        for line in grid[1:]:
            name, cells = line[0], line[1:]
            parsed = [dash_number(cell) for cell in cells]
            units = {unit for value, unit in parsed if value is not None}
            unit = "pct" if units == {"pct"} else "eur" if "eur" in units else "number"
            values = {column: value for column, (value, _) in zip(columns, parsed, strict=False)}
            rows.append(DashRow(key, title, name, unit, values))
    return rows


def _number(value: float) -> float | int:
    return int(value) if value.is_integer() else value


def merge(
    current: list[DashRow],
    changes: list[DashRow] | None = None,
    descriptions: dict[str, str] | None = None,
    sections: set[str] | None = None,
    by_month: bool = True,
) -> list[dict[str, Any]]:
    """Join the no-comparison rows (values) and the comparison rows (changes).

    For each row: `values` (euro or number, or percent when the row has no euro twin),
    `pct_of_revenue` (percent twin, no-comparison page), `change` and `change_pct`
    (comparison page). Rows that are only on the comparison page (for example another
    top 10) are left out. Without by_month, only the summary columns stay.
    """
    result: dict[str, dict[str, Any]] = {}

    def put(rows: list[DashRow], value_field: str, pct_field: str) -> None:
        has_amount = {(r.section, r.name) for r in rows if r.unit != "pct"}
        for row in rows:
            if sections and row.section not in sections:
                continue
            ident = (row.section, row.name)
            section = result.setdefault(row.section, {"section": row.section, "title": row.title})
            items = section.setdefault("_rows", {})
            item = items.get(row.name)
            if item is None:
                item = items[row.name] = {"name": row.name}
                if descriptions and row.section == "kpis" and row.name in descriptions:
                    item["description"] = descriptions[row.name]
            cells = {
                k: _number(v)
                for k, v in row.cells.items()
                if v is not None and (by_month or k in SUMMARY_KEYS)
            }
            if not cells or (value_field == "change" and row.name in NO_CHANGE_ROWS):
                continue
            if row.unit == "pct" and ident in has_amount:
                item[pct_field] = cells
            else:
                item.setdefault("unit", row.unit)
                item[value_field] = cells

    put(current, "values", "pct_of_revenue")
    if changes:
        put(changes, "change", "change_pct")

    output = []
    for section in result.values():
        rows = [r for r in section.pop("_rows").values() if "values" in r and not _all_zero(r)]
        if rows:
            output.append({**section, "rows": rows})
    return output


def _all_zero(row: dict[str, Any]) -> bool:
    """True for rows of features that are not used (for example external labour cost)."""
    numbers = [value for field in ("values", "change") for value in (row.get(field) or {}).values()]
    return all(value == 0 for value in numbers)
