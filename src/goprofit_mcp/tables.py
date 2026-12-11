"""GoProfit lists (bootstrap-table JSON endpoints).

Each list page has a table with a `data-url`. That URL returns `{"total": N, "rows": [...]}`
and accepts: search, filter (JSON, substring match per column), sort, order, offset, limit.

GoProfit saves the last `search` of each table in the session (not for the user: a test
showed that the browser of the same user does not see it). Without a `search` parameter,
the saved value is used. So we always send every parameter, also an empty search.

Paging is not stable: when many rows have the same value in the sort column (for example
the year), the server can give them in a different order on each request. Then pages
overlap and some rows are on no page. A sort on an unknown column is ignored. So
`fetch_all` gets all rows in one request (the server accepts a large `limit`).
"""

from __future__ import annotations

import json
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

MAX_LIMIT = 200  # Rows per page for the list tools.
RETRIES_ON_HTML = 1  # GoProfit can send an HTML page instead of JSON one time.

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
) -> Page:
    """Get one page of a list. `filters` and `sort` use GoProfit column names."""
    return await _fetch(
        client,
        table,
        search=search,
        filters=filters,
        sort=sort,
        descending=descending,
        offset=offset,
        limit=min(max(limit, 1), MAX_LIMIT),
        params=params,
    )


async def _fetch(
    client: GoProfitClient,
    table: Table,
    *,
    search: str,
    filters: Mapping[str, str] | None,
    sort: str | None,
    descending: bool,
    offset: int,
    limit: int,
    params: Mapping[str, str] | None,
) -> Page:
    query = {
        "search": search,
        "filter": json.dumps({k: v for k, v in (filters or {}).items() if v}),
        "sort": sort or table.default_sort,
        "order": "desc" if descending else "asc",
        "offset": str(max(offset, 0)),
        "limit": str(limit),
        **(params or {}),
    }
    attempt = 0
    while True:
        response = await client.get(table.data_url, ajax=True, params=query)
        try:
            data = parse_json(response)
            break
        except GoProfitError:
            if attempt >= RETRIES_ON_HTML:
                raise
            attempt += 1
    rows = data.get("rows")
    if not isinstance(rows, list):
        raise GoProfitError(f"GoProfit list '{table.name}' sent no rows.")
    return Page(
        total=int(data.get("total") or 0),
        offset=max(offset, 0),
        rows=[table.convert(row) for row in rows],
    )


async def fetch_all(
    client: GoProfitClient,
    table: Table,
    *,
    max_rows: int,
    search: str = "",
    filters: Mapping[str, str] | None = None,
    sort: str | None = None,
    descending: bool = True,
    params: Mapping[str, str] | None = None,
) -> Page:
    """Get every matching row in one request (no paging, see the module notes).

    Error if more than max_rows match, or if GoProfit sends fewer rows than its total.
    """
    page = await _fetch(
        client,
        table,
        search=search,
        filters=filters,
        sort=sort,
        descending=descending,
        offset=0,
        limit=max_rows + 1,
        params=params,
    )
    if page.total > max_rows:
        raise GoProfitError(
            f"{page.total} rows match. The limit for a summary is {max_rows}. "
            "Use more filters (for example a shorter date range)."
        )
    if len(page.rows) != page.total:
        raise GoProfitError(
            f"GoProfit sent {len(page.rows)} of {page.total} rows. The total would be wrong. "
            "Try again, or use more filters."
        )
    rows, seen = [], set()
    for row in page.rows:  # A document must count one time.
        key = row.get("id")
        if key is None or key not in seen:
            seen.add(key)
            rows.append(row)
    return Page(total=page.total, offset=0, rows=rows)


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
        "document_date": date_iso(row.get("DataMovimento")),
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


def _supplier_allocation(value: Any) -> str | None:
    """'Ripartito su 0 conti:' means: no default split. Show nothing then."""
    result = text(value)
    return None if not result or result.startswith("Ripartito su 0 conti") else result


# Not read: the fields that this account does not use (auto approve, bank, payment type
# of suppliers; paid checkbox, bank, installment notes of payments). See DECISIONS D20.
def _supplier(row: Row) -> Row:
    return {
        "id": find_id(row.get("Azioni"), "id_fornitori"),
        "name": text(row.get("RagioneSociale")),
        "vat_id": text(row.get("CodiceEconomico")),
        "cost_type": text(row.get("TipoCostoText")),
        "default_allocation": _supplier_allocation(row.get("Ripartizioni")),
        "period_from": text(row.get("TipoPeriodiDa")),
        "months": integer(row.get("Mesi")),
    }


def _payment(row: Row) -> Row:
    return {
        "id": find_id(row.get("Pagata"), "data-id_riga"),
        "supplier": text(row.get("RagioneSociale")),
        "vat_id": text(row.get("CodiceEconomico")),
        "document_type": _document_type(row.get("DescrizioneTipoDocumento")),
        "document_number": text(row.get("NumeroDocumento")),
        "document_date": date_iso(row.get("DataMovimento")),
        "due_date": date_iso(row.get("DataPagamento")),
        "amount": amount(row.get("ImportoPagamento")),
        "payment_method": text(row.get("ModalitaPagamento")),
        "iban": _iban(row.get("IBAN")),
        "notes": _notes(row.get("NoteMovimento")),
    }


def _iban(value: Any) -> str | None:
    result = text(value)
    return None if result in (None, "0") else result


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
