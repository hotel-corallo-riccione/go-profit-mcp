"""GoProfit lists (bootstrap-table JSON endpoints).

Each list page has a table with a `data-url`. That URL returns `{"total": N, "rows": [...]}`
and accepts: search, filter (JSON, substring match per column), sort, order, offset, limit.

GoProfit saves the last `search` of each table on the server. So we always send every
parameter, and after a search we send one more request with an empty search.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .client import GoProfitClient, GoProfitError, parse_json
from .parse import (
    amount,
    date_iso,
    find_id,
    first_line,
    integer,
    month_number,
    parse_period,
    text,
)

MAX_LIMIT = 200

Row = dict[str, Any]


@dataclass(frozen=True)
class Table:
    name: str
    data_url: str
    convert: Callable[[Row], Row]
    # Output sort key -> GoProfit column.
    sort_columns: Mapping[str, str] = field(default_factory=dict)
    default_sort: str = ""


@dataclass
class Page:
    total: int
    offset: int
    rows: list[Row]

    @property
    def has_more(self) -> bool:
        return self.offset + len(self.rows) < self.total


async def fetch(
    client: GoProfitClient,
    table: Table,
    *,
    search: str = "",
    filters: Mapping[str, str] | None = None,
    sort: str | None = None,
    descending: bool = True,
    offset: int = 0,
    limit: int = 50,
    params: Mapping[str, str] | None = None,
    reset_search: bool = True,
) -> Page:
    """Get one page of a list. `filters` and `sort` use GoProfit column names."""
    query = {
        "search": search,
        "filter": json.dumps({k: v for k, v in (filters or {}).items() if v}),
        "sort": sort or table.default_sort,
        "order": "desc" if descending else "asc",
        "offset": str(max(offset, 0)),
        "limit": str(min(max(limit, 1), MAX_LIMIT)),
        **(params or {}),
    }
    try:
        data = parse_json(await client.get(table.data_url, ajax=True, params=query))
    finally:
        if search and reset_search:
            await _reset_search(client, table)
    rows = data.get("rows")
    if not isinstance(rows, list):
        raise GoProfitError(f"GoProfit list '{table.name}' sent no rows.")
    return Page(
        total=int(data.get("total") or 0),
        offset=max(offset, 0),
        rows=[table.convert(row) for row in rows],
    )


async def fetch_all(client: GoProfitClient, table: Table, *, max_rows: int, **kwargs: Any) -> Page:
    """Get every matching row, in pages. Error if more than max_rows match."""
    search = kwargs.get("search") or ""
    rows: list[Row] = []
    seen: set[Any] = set()
    try:
        first = await fetch(client, table, offset=0, limit=MAX_LIMIT, reset_search=False, **kwargs)
        if first.total > max_rows:
            raise GoProfitError(
                f"{first.total} rows match. The limit for a summary is {max_rows}. "
                "Use more filters (for example a shorter date range)."
            )
        page = first
        while True:
            for row in page.rows:
                key = row.get("id") or id(row)
                if key not in seen:
                    seen.add(key)
                    rows.append(row)
            next_offset = page.offset + len(page.rows)
            if not page.rows or next_offset >= first.total:
                break
            page = await fetch(
                client, table, offset=next_offset, limit=MAX_LIMIT, reset_search=False, **kwargs
            )
    finally:
        if search:
            await _reset_search(client, table)
    return Page(total=first.total, offset=0, rows=rows)


async def _reset_search(client: GoProfitClient, table: Table) -> None:
    """Clear the saved search, so the web app does not show the search of the AI."""
    query = {"search": "", "filter": "{}", "offset": "0", "limit": "1"}
    if table.default_sort:
        query |= {"sort": table.default_sort, "order": "desc"}
    await client.get(table.data_url, ajax=True, params=query)


# ------------------------------------------------------------------ converters


def _notes(value: Any) -> str | None:
    """GoProfit shows 'Array' (a PHP bug) for some notes."""
    result = text(value)
    return None if result == "Array" else result


def _document_type(value: Any) -> str | None:
    """Remove the long legal text: 'Fattura differita - art.21 ... (ovvero ...)'."""
    result = text(value)
    return result.split(" (", 1)[0] if result else None


def _cost(row: Row) -> Row:
    actions = row.get("Azioni")
    period_start, period_months = parse_period(row.get("Periodo"))
    return {
        "id": find_id(actions, "id_movimenti"),
        "date": date_iso(row.get("DataMovimento")),
        "supplier": text(row.get("RagioneSociale")),
        "vat_id": text(row.get("CodiceEconomicoFornitore")),
        "cost_type": text(row.get("TipoCosto")),
        "document_type": _document_type(row.get("DescrizioneTipoDocumento")),
        "document_number": text(row.get("NumeroDocumento")),
        "net_amount": amount(row.get("Prezzo")),
        "total_amount": amount(row.get("Totale")),
        "allocation": text(row.get("Ripartizioni")),
        "period": text(row.get("Periodo")),
        "period_start": period_start,
        "period_months": period_months,
        "notes": _notes(row.get("NoteMovimento")),
        "entered_by": text(row.get("ImpostatoDa")),
        "invoice_file_id": find_id(actions, "id_cassetto_scansionati"),
    }


def _revenue(row: Row) -> Row:
    return {
        "id": find_id(row.get("Azioni"), "id_movimenti"),
        "year": integer(row.get("Anno")),
        "month": month_number(row.get("MeseText")),
        "property": text(row.get("Struttura")),
        "department": text(row.get("RepartoIT")),
        "account": first_line(row.get("ContoIT")),
        "net_amount": amount(row.get("Prezzo")),
    }


def _split_arrow(label: str | None) -> tuple[str | None, str | None]:
    """'Camere -> Camere Occupate' -> ('Camere', 'Camere Occupate')."""
    if not label or "->" not in label:
        return None, label
    left, right = label.split("->", 1)
    return left.strip(), right.strip()


def _occupancy(row: Row) -> Row:
    department, metric = _split_arrow(first_line(row.get("DatoOccupazione")))
    return {
        "id": find_id(row.get("Azioni"), "id_dati_occupazione_periodi"),
        "year": integer(row.get("AnnoOccupazione")),
        "month": month_number(row.get("MeseText")),
        "department": department,
        "metric": metric,
        "value": amount(row.get("ValoreOccupazione")),
    }


def _supplier(row: Row) -> Row:
    return {
        "id": find_id(row.get("Azioni"), "id_fornitori"),
        "name": text(row.get("RagioneSociale")),
        "vat_id": text(row.get("CodiceEconomico")),
        "cost_type": text(row.get("TipoCostoText")),
        "allocation": text(row.get("Ripartizioni")),
        "period_from": text(row.get("TipoPeriodiDa")),
        "months": integer(row.get("Mesi")),
        "auto_approve": (text(row.get("ApprovaAutomatico")) or "").lower() in ("si", "sì"),
        "bank": text(row.get("TipoBanca")),
        "payment_type": text(row.get("TipoPagamento")),
    }


_CHECKBOX = re.compile(r"<input[^>]*type=[\"']checkbox[\"'][^>]*>", re.IGNORECASE)
_DATE_VALUE = re.compile(r"name=[\"']DataPagata[\"'][^>]*value=[\"']([\d-]+)[\"']")


def _payment(row: Row) -> Row:
    paid_html = str(row.get("Pagata") or "")
    checkbox = _CHECKBOX.search(paid_html)
    paid = bool(checkbox and re.search(r"\bchecked\b", checkbox.group(0)))
    paid_date = _DATE_VALUE.search(paid_html)
    return {
        "id": find_id(paid_html, "data-id_riga"),
        "supplier": text(row.get("RagioneSociale")),
        "vat_id": text(row.get("CodiceEconomico")),
        "document_type": _document_type(row.get("DescrizioneTipoDocumento")),
        "document_number": text(row.get("NumeroDocumento")),
        "document_date": date_iso(row.get("DataMovimento")),
        "due_date": date_iso(row.get("DataPagamento")),
        "amount": amount(row.get("ImportoPagamento")),
        "payment_method": text(row.get("ModalitaPagamento")),
        "iban": text(row.get("IBAN")),
        "bank": text(row.get("TipoBanca")),
        "paid": paid,
        "paid_date": paid_date.group(1) if paid and paid_date else None,
        "notes": _notes(row.get("NoteMovimento")),
        "installment_notes": _notes(row.get("NotePagamento")),
    }


def _invoice(row: Row) -> Row:
    return {
        "id": find_id(row.get("90_"), "id_cassetto_scansionati") or integer(row.get("0")),
        "supplier": text(row.get("RagioneSociale")),
        "document_date": date_iso(row.get("DataDocumento")),
        "document_number": text(row.get("NumDocSort")),
        "document_type": _document_type(row.get("TipoDocumentoDesc")),
        "net_amount": amount(row.get("ImponibileImportoDocumento")),
        "file_name": text(row.get("NomeFile")),
    }


# ---------------------------------------------------------------------- tables

COSTS = Table(
    name="costs",
    data_url="/gest/movimenti.php?Azione=elenco_movimenti_passivi"
    "&get_data_bs_elenco_movimenti_tab=1&IDTableCheck=elenco_movimenti_tab",
    convert=_cost,
    sort_columns={"date": "DataMovimento", "amount": "Prezzo", "supplier": "RagioneSociale"},
    default_sort="DataMovimento",
)

REVENUE = Table(
    name="revenue",
    data_url="/gest/movimenti.php?Azione=elenco_movimenti_attivi"
    "&get_data_bs_vMovimentiAttiviSlow=1&IDTableCheck=vMovimentiAttiviSlow",
    convert=_revenue,
    sort_columns={"year": "Anno", "amount": "Prezzo", "department": "RepartoIT"},
    default_sort="Anno",
)

OCCUPANCY = Table(
    name="occupancy",
    data_url="/gest/dati_occupazione.php?Azione=elenco_dati_occupazione_periodo"
    "&get_data_bs_vDatiOccupazionePeriodi=1&IDTableCheck=vDatiOccupazionePeriodi",
    convert=_occupancy,
    sort_columns={"year": "AnnoOccupazione", "value": "ValoreOccupazione"},
    default_sort="AnnoOccupazione",
)

SUPPLIERS = Table(
    name="suppliers",
    data_url="/gest/fornitori.php?Azione=elenco_fornitori"
    "&get_data_bs_fornitori=1&IDTableCheck=fornitori",
    convert=_supplier,
    sort_columns={"name": "RagioneSociale"},
    default_sort="RagioneSociale",
)

PAYMENTS = Table(
    name="payments",
    data_url="/gest/movimenti.php?Azione=scadenziario"
    "&get_data_bs_vScadenziario=1&IDTableCheck=vScadenziario",
    convert=_payment,
    sort_columns={"due_date": "DataPagamento", "amount": "ImportoPagamento"},
    default_sort="DataPagamento",
)

INVOICES_TO_REVIEW = Table(
    name="invoices_to_review",
    data_url="/gest/movimenti.php?Azione=elenco_fatture_importare"
    "&get_data_bs_vFatture=1&IDTableCheck=vFatture",
    convert=_invoice,
    sort_columns={"date": "DataDocumento"},
    default_sort="DataDocumento",
)
