"""Cost lines: how cost documents are booked to months, departments and accounts.

The search "Cerca Movimenti Passivi" (`/gest/ricerca.php`) shows "Dati Raggruppati": one
row for each part of a document that falls on one accrual month (competenza), department
and account. The report drill-down links use the same search. The rows come from a
bootstrap-table JSON URL, like the other lists.
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from . import html, tables
from .client import GoProfitClient, GoProfitError
from .parse import amount, date_iso, find_id, integer, text

SEARCH_FORM = "/gest/ricerca.php?Azione=form_ricerca_movimenti_passivi"


def _line(row: dict[str, Any]) -> dict[str, Any]:
    year, month = integer(row.get("Anno")), integer(row.get("Mese"))
    notes = text(row.get("NoteMovimento"))
    return {
        "document_id": find_id(row.get("Azioni"), "id_movimenti"),
        "supplier": text(row.get("RagioneSociale")),
        "vat_id": text(row.get("CodiceEconomico")),
        "document_date": date_iso(row.get("DataMovimento")),
        "document_number": text(row.get("NumeroDocumento")),
        "month": f"{year}-{month:02d}" if year and month else None,
        "department": text(row.get("RepartoIT")),
        "account": text(row.get("ContoIT")),
        "value": amount(row.get("Valore")),
        "notes": None if notes == "Array" else notes,
    }


COST_LINES = tables.Table(
    name="cost_lines",
    data_url="/gest/ricerca.php?Azione=ricerca_movimenti_passivi&DataCampoTabella=DataCompetenza"
    "&MetaDa=1&ParametroRicerca=1&get_data_bs_vReportData2Slow=1&IDTableCheck=vReportData2Slow",
    convert=_line,
    sort_columns={"value": "Valore", "date": "DataMovimento", "supplier": "RagioneSociale"},
    default_sort="Valore",
)


def parse_departments(page: str) -> dict[str, str]:
    """Department id -> name, from the checkboxes of the search form."""
    result = {}
    for box in html.soup(page).find_all("input", attrs={"name": re.compile(r"^id_reparti_\d+$")}):
        item = box.find_parent("li")
        result[box["value"]] = item.get_text(" ", strip=True) if item else box["value"]
    return result


def department_ids(names: list[str], departments: dict[str, str]) -> list[str]:
    result = []
    for name in names:
        wanted = name.strip().lower()
        found = [d for d, label in departments.items() if wanted in (d, label.lower())]
        if not found:
            found = [d for d, label in departments.items() if wanted in label.lower()]
        if len(found) != 1:
            raise GoProfitError(
                f"Unknown department {name!r}. Available: {', '.join(departments.values())}."
            )
        result.append(found[0])
    return result


def search_params(
    year: int,
    start_month: int,
    months: int,
    structure_ids: str,
    department_ids: list[str],
) -> dict[str, str]:
    params = {
        "AnnoDa": str(year),
        "MeseDa": str(start_month),
        "ValorePeriodo": str(months),
        "NumeroStrutture": str(len(structure_ids.split(","))),
        "id_strutture_concat_work": structure_ids,
    }
    if department_ids:
        params |= {f"id_reparti_{d}": d for d in department_ids}
        params["id_reparti_concat_work"] = ",".join(department_ids)
    return params


def summarize(lines: list[dict[str, Any]], top: int = 25) -> dict[str, Any]:
    """Totals of cost lines by account, department, supplier and month."""

    def group(key: str) -> dict[str, float]:
        totals: dict[str, float] = defaultdict(float)
        for line in lines:
            totals[line.get(key) or "unknown"] += line.get("value") or 0
        return totals

    def biggest(totals: dict[str, float]) -> list[dict[str, Any]]:
        ordered = sorted(totals.items(), key=lambda item: item[1])[:top]  # Costs < 0.
        return [{"name": name, "value": round(value, 2)} for name, value in ordered]

    return {
        "lines": len(lines),
        "documents": len({line.get("document_id") for line in lines}),
        "value": round(sum(line.get("value") or 0 for line in lines), 2),
        "by_month": {k: round(v, 2) for k, v in sorted(group("month").items())},
        "by_department": biggest(group("department")),
        "by_account": biggest(group("account")),
        "by_supplier": biggest(group("supplier")),
    }


async def load_departments(client: GoProfitClient) -> dict[str, str]:
    page = await client.get(SEARCH_FORM)
    departments = parse_departments(page.text)
    if not departments:
        raise GoProfitError("The GoProfit search form has no departments. The page changed.")
    return departments
