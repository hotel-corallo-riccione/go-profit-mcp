from __future__ import annotations

import json

import httpx2
import pytest

from goprofit_mcp import tables
from goprofit_mcp.client import GoProfitError

from .conftest import FakeGoProfit
from .fixtures import cost_row, payment_row

pytestmark = pytest.mark.anyio

COSTS_PATH = "/gest/movimenti.php"


def serve_rows(fake: FakeGoProfit, rows: list[dict]) -> list[httpx2.Request]:
    """Serve `rows` with paging on the costs URL. Returns the list requests."""
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        offset = int(request.url.params.get("offset", 0))
        limit = int(request.url.params.get("limit", 10))
        return httpx2.Response(
            200, json={"total": len(rows), "rows": rows[offset : offset + limit]}
        )

    fake.routes[COSTS_PATH] = handler
    return seen


@pytest.fixture
def client(make_client, fake: FakeGoProfit):
    fake.two_factor = False
    return make_client()


async def test_fetch_sends_every_parameter(client, fake):
    seen = serve_rows(fake, [cost_row(1)])
    page = await tables.fetch(
        client,
        tables.COSTS,
        filters={"RagioneSociale": "Uno", "TipoCosto": ""},
        sort="Prezzo",
        descending=False,
        offset=0,
        limit=500,
        params={"DataDocumentoDa": "2026-01-01"},
    )
    params = seen[0].url.params
    assert params["Azione"] == "elenco_movimenti_passivi"  # Query of the data URL is kept.
    assert params["search"] == ""
    assert json.loads(params["filter"]) == {"RagioneSociale": "Uno"}
    assert (params["sort"], params["order"]) == ("Prezzo", "asc")
    assert params["limit"] == str(tables.MAX_LIMIT)
    assert params["DataDocumentoDa"] == "2026-01-01"
    assert seen[0].headers["x-requested-with"] == "XMLHttpRequest"
    assert page.total == 1 and not page.has_more


async def test_search_is_always_sent(client, fake):
    """GoProfit keeps the last search in the session: an empty search must be sent too."""
    seen = serve_rows(fake, [cost_row(1)])
    await tables.fetch(client, tables.COSTS, search="Uno")
    await tables.fetch(client, tables.COSTS)
    assert [r.url.params["search"] for r in seen] == ["Uno", ""]


async def test_fetch_all_one_request(client, fake):
    """Paging is not stable on GoProfit, so all rows come in one request."""
    rows = [cost_row(n) for n in range(1, 451)]
    seen = serve_rows(fake, rows)
    page = await tables.fetch_all(client, tables.COSTS, max_rows=1000, search="Uno")
    assert len(page.rows) == 450
    assert [(r.url.params["offset"], r.url.params["limit"]) for r in seen] == [("0", "1001")]
    assert seen[0].url.params["search"] == "Uno"


async def test_fetch_all_missing_rows_is_an_error(client, fake):
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json={"total": 3, "rows": [cost_row(1), cost_row(2)]})

    fake.routes[COSTS_PATH] = handler
    with pytest.raises(GoProfitError, match="sent 2 of 3 rows"):
        await tables.fetch_all(client, tables.COSTS, max_rows=10)


async def test_html_instead_of_json_is_tried_again(client, fake):
    replies = [
        httpx2.Response(200, html="<html><title>GoProfit</title></html>"),
        httpx2.Response(200, json={"total": 1, "rows": [cost_row(1)]}),
    ]
    fake.routes[COSTS_PATH] = lambda request: replies.pop(0)
    page = await tables.fetch(client, tables.COSTS)
    assert page.rows[0]["id"] == 1


async def test_html_two_times_is_an_error(client, fake):
    fake.routes[COSTS_PATH] = lambda request: httpx2.Response(200, html="<html></html>")
    with pytest.raises(GoProfitError, match="not JSON"):
        await tables.fetch(client, tables.COSTS)


async def test_fetch_all_limit(client, fake):
    serve_rows(fake, [cost_row(n) for n in range(1, 30)])
    with pytest.raises(GoProfitError, match="29 rows match"):
        await tables.fetch_all(client, tables.COSTS, max_rows=10)


async def test_missing_rows_is_an_error(client, fake):
    fake.routes[COSTS_PATH] = lambda request: httpx2.Response(200, json={"error": "x"})
    with pytest.raises(GoProfitError, match="no rows"):
        await tables.fetch(client, tables.COSTS)


def test_cost_converter():
    row = tables.COSTS.convert(cost_row(42))
    assert row == {
        "id": 42,
        "document_date": "2026-03-15",
        "supplier": "Fornitore Uno",
        "vat_id": "01234567890",
        "cost_type": "Altri Costi",
        "document_type": "Fattura differita - art.21",
        "document_number": "42",
        "net_amount": 1250.5,
        "total_amount": 1525.66,
        "allocation": "Ripartito per Singoli Articoli",
        "period": "da Inizio Marzo 2026 per 2.0 Mesi",
        "period_start": "2026-03",
        "period_months": 2,
        "notes": None,
        "entered_by": "Mario Rossi",
        "invoice_file_id": 555,
    }


def test_payment_converter():
    row = tables.PAYMENTS.convert(payment_row(7, paid=True))
    assert row == {
        "id": 7,
        "supplier": "Energia SpA",
        "vat_id": "01234567890",
        "document_type": "Fattura",
        "document_number": "A-1",
        "document_date": "2026-02-05",
        "due_date": "2026-02-20",
        "amount": 5432.1,
        "payment_method": "domiciliazione bancaria",
        "iban": "IT00X0000000000000000000000",
        "notes": None,
    }  # No paid, bank or installment fields: this account does not use them.
    assert tables.PAYMENTS.convert({**payment_row(8, paid=False), "IBAN": "0"})["iban"] is None


def test_supplier_converter():
    def supplier(split: str) -> dict:
        return {"RagioneSociale": "Fornitore Uno", "CodiceEconomico": "01234567890",
                "TipoCostoText": "Altri Costi", "Ripartizioni": split, "TipoPeriodiDa": "",
                "Mesi": "None", "ApprovaAutomatico": "No", "TipoBanca": "None",
                "TipoPagamento": "None", "Azioni": '<a href="?id_fornitori=5">'}  # fmt: skip

    row = tables.SUPPLIERS.convert(supplier(" Ripartito su <b>0</b> conti: <table></table> "))
    assert row == {"id": 5, "name": "Fornitore Uno", "vat_id": "01234567890",
                   "cost_type": "Altri Costi", "default_allocation": None,
                   "period_from": None, "months": None}  # fmt: skip
    split = "Ripartito su 1 conti: 100.00 % Utenze -> Acqua"
    assert tables.SUPPLIERS.convert(supplier(split))["default_allocation"] == split


def test_occupancy_converter():
    row = tables.OCCUPANCY.convert(
        {
            "MeseText": "Ottobre",
            "AnnoOccupazione": "2026",
            "DatoOccupazione": '<div class="alert">Camere -> Camere Occupate<br>2/5</div>',
            "ValoreOccupazione": 1234,
            "Azioni": '<a href="?Azione=x&id_dati_occupazione_periodi=777">',
        }
    )
    assert row == {
        "id": 777,
        "year": 2026,
        "month": 10,
        "department": "Camere",
        "metric": "Camere Occupate",
        "value": 1234.0,
    }


def test_revenue_converter():
    row = tables.REVENUE.convert(
        {
            "MeseText": "Luglio",
            "Anno": "2026",
            "Struttura": "Hotel Prova",
            "RepartoIT": "Camere",
            "ContoIT": '<div class="alert">Altri Ricavi -> Ricavi Camere<br>3/9</div>',
            "Prezzo": "1.234.567,89",
            "Azioni": '<a href="?Azione=formmodifica_movimenti_attivi&id_movimenti=9">',
        }
    )
    assert row["month"] == 7
    assert row["account"] == "Altri Ricavi -> Ricavi Camere"
    assert row["net_amount"] == 1234567.89
    assert row["id"] == 9


def test_invoice_converter():
    row = tables.INVOICES_TO_REVIEW.convert(
        {
            "RagioneSociale": "Fornitore Due",
            "0": "555001",
            "DataDocumento": "10/02/2026",
            "NumDocSort": "100\\11",
            "TipoDocumentoDesc": "Nota di credito",
            "ImponibileImportoDocumento": "12.50",
            "NomeFile": "IT000_x.xml",
            "90_": '<a href="?Azione=xml_modal&id_cassetto_scansionati=555001">',
        }
    )
    assert row["id"] == 555001
    assert row["net_amount"] == 12.5
    assert row["document_date"] == "2026-02-10"
