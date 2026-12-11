"""Line history and invoice review. Sample data only."""

from __future__ import annotations

import stat
from datetime import date

import httpx2
import pytest
from mcp import Client

from goprofit_mcp import history, invoices
from goprofit_mcp.history import HistoryLine, HistoryStore, Matcher
from goprofit_mcp.server import create_server

from .conftest import FakeGoProfit
from .fixtures import INVOICE_FORM, cost_row
from .test_invoices import INVOICE_ID, FakeInvoices

SUPPLIER = "Fornitore Prova S.r.l."


def edit_page(document_id: int, description: str, *, totals: bool = False) -> str:
    """Edit page of a saved document: line 2 is booked to Bar / Alimenti -> Pesce."""
    page = INVOICE_FORM.replace(
        'name="id_movimenti" value="0"', f'name="id_movimenti" value="{document_id}"'
    ).replace("SPIGOLA FRESCA", description)
    page = page.replace(
        '<option value="11">Bar</option><option value="10">Ristorante</option>',
        '<option value="11" selected>Bar</option><option value="10">Ristorante</option>',
    ).replace(
        '<option value="2002">Alimenti -&gt; Pesce</option>',
        '<option value="2002" selected>Alimenti -&gt; Pesce</option>',
    )
    if totals:
        page = (
            page.replace('name="TipoRipartizione" value="S"', 'name="TipoRipartizione" value="T"')
            .replace(
                '<option value="12">Utenze</option>', '<option value="12" selected>Utenze</option>'
            )
            .replace(
                '<select name="id_conti_ripartizione_0"><option value="0" selected disabled>scegli'
                "</option>",
                '<select name="id_conti_ripartizione_0"><option value="0">scegli</option>'
                '<option value="3001" selected>Gas -&gt; Gas Sede 1</option>',
            )
        )
    return page


def line(description: str, account: str, supplier: str = "a", day: str = "2026-01-01"):
    return HistoryLine(1, supplier, day, description, "10", "Ristorante", account, account, 100.0)


# ------------------------------------------------------------------ matching


def test_tokens():
    assert history.tokens("MARCAUNO Pile AAA, confezione da 40, 1,5V") == {
        "marcaun",
        "pil",
        "aaa",
        "5v",
    }
    assert history.tokens("Batteria") == history.tokens("batterie")
    assert history.tokens("12 34 x") == set()


def test_similar_lines_give_a_confident_proposal():
    lines = [line("MARCAUNO Pile AAA confezione 40", "Materiale")] * 3 + [
        line("Detersivo piatti", "Pulizia"),
        line("Pile AA ricaricabili", "Attrezzature"),
    ]
    matcher = Matcher(lines)
    proposal = matcher.propose("MARCADUE Procell AAA 100 Pile Batterie", "Negozio")
    assert proposal is not None and proposal.account == "Materiale"
    assert proposal.confident and proposal.source == "history"
    assert "MARCAUNO Pile AAA" in proposal.reason()


def test_one_shared_word_is_not_confident():
    matcher = Matcher([line("Rimborso viaggio", "Contratto"), line("Rimborso KM", "Contratto")])
    proposal = matcher.propose("Rimborso bollo", "Altro")
    assert proposal is not None and not proposal.confident


def test_supplier_fallback():
    lines = [
        HistoryLine(n, "idraulico", "2026-01-01", f"intervento {n}", "1", "Manut", "9", "Idr", 100)
        for n in range(4)
    ]
    matcher = Matcher(lines)
    proposal = matcher.propose("Lavoro straordinario", "IDRAULICO")
    assert proposal is not None and proposal.source == "supplier" and proposal.confident
    assert matcher.propose("Lavoro straordinario", "altro") is None


def test_usual_period():
    documents = [
        {"date": "2026-03-05", "period_start": "2026-02", "period_months": 1},
        {"date": "2026-04-05", "period_start": "2026-03", "period_months": 1},
        {"date": "2026-05-05", "period_start": "2026-05", "period_months": 12},
    ]
    assert history.usual_period(documents) == {
        "months": 1.0,
        "share": 0.67,
        "documents": 3,
        "start_offset": -1,
    }
    assert history.usual_period([{"date": "2026-01-01"}]) is None
    assert history.period_start_for("2026-01-15", -1) == "2025-12"


def test_group_lines():
    lines = [
        {"line": n, "description": f"riga {n}", "net_amount": 10.0, "department": "Bar",
         "account": "Vino", "source": "GoProfit AI"}
        for n in (1, 2, 3, 5)
    ] + [{"line": 4, "description": "altro", "net_amount": 1.0, "source": None}]  # fmt: skip
    grouped = history.group_lines(lines)
    assert grouped[0] == {
        "lines": "1-3, 5",
        "description": "riga 1 (+3 more)",
        "net_amount": 40.0,
        "department": "Bar",
        "account": "Vino",
        "source": "GoProfit AI",
    }
    assert grouped[1]["line"] == 4


# --------------------------------------------------------------------- store


def test_document_lines_per_line_and_totals():
    form = invoices.parse_form(edit_page(11, "SPIGOLA"), 11, existing=True)
    lines = history.document_lines(form)
    assert [(x["description"], x["department"], x["account"]) for x in lines] == [
        ("OLIO EXTRAVERGINE 5L", "Ristorante", "Alimenti -> Olio"),
        ("SPIGOLA", "Bar", "Alimenti -> Pesce"),
    ]
    form = invoices.parse_form(edit_page(12, "GAS", totals=True), 12, existing=True)
    lines = history.document_lines(form)
    assert {(x["department"], x["account"], x["percent"]) for x in lines} == {
        ("Utenze", "Gas -> Gas Sede 1", 100.0)
    }
    assert len(lines) == 2


def test_store(tmp_path):
    store = HistoryStore(tmp_path / "h.sqlite")
    assert stat.S_IMODE((tmp_path / "h.sqlite").stat().st_mode) == 0o600
    rows = [
        {"id": 1, "document_date": "2026-01-10", "document_number": "A", "period_months": 1},
        {"id": 2, "document_date": "2026-03-10", "document_number": "B", "period_months": 1},
    ]
    assert store.save_listing(SUPPLIER, rows) == [1, 2]
    assert store.listed(SUPPLIER) == [1, 2]
    assert store.listed(SUPPLIER, max_age=-1) is None
    assert store.unread([1, 2]) == [2, 1]  # Newest first.
    store.save_lines(
        2,
        [{"position": 0, "description": "x", "net_amount": 1.0, "department_id": "1",
          "department": "D", "account_id": "2", "account": "A", "percent": 100.0}],
    )  # fmt: skip
    assert store.unread([1, 2]) == [1]
    store.add_document({"id": 3, "document_date": "2026-04-01"}, SUPPLIER)
    assert store.listed(SUPPLIER) == [3, 1, 2]
    assert store.counts() == {"suppliers": 1, "documents": 3, "read": 1, "lines": 1}
    assert store.all_lines()[0].supplier == history.supplier_key(SUPPLIER)


# -------------------------------------------------------------------- server


class FakeWithHistory(FakeInvoices):
    """Invoice 4242 waits for review. Three past documents booked 'SPIGOLA' to Bar."""

    def __init__(self, fake: FakeGoProfit, form: str = INVOICE_FORM) -> None:
        super().__init__(fake, form=form)
        self.edit_reads: list[int] = []

    def movements(self, request: httpx2.Request) -> httpx2.Response:
        params = request.url.params
        action = params.get("Azione")
        if action == "form_gestisci_movimenti_passivi_ac" and params.get("id_movimenti"):
            document_id = int(params["id_movimenti"])
            self.edit_reads.append(document_id)
            return httpx2.Response(200, html=edit_page(document_id, "SPIGOLA FRESCA PESCATA"))
        if action == "elenco_movimenti_passivi" and "RagioneSociale" in params.get("filter", ""):
            rows = []
            for number in (11, 12, 13):
                row = cost_row(number, supplier=SUPPLIER, day=f"{number}/10/2026")
                row["Periodo"] = "da Inizio Ottobre 2026 per 1.0 Mesi"
                rows.append(row)
            return httpx2.Response(200, json={"total": len(rows), "rows": rows})
        return super().movements(request)


@pytest.fixture
def server(make_client):
    return create_server(
        lambda: make_client(allow_write=True), today=lambda: date(2026, 12, 10), allow_write=True
    )


@pytest.mark.anyio
async def test_review_invoices(server, fake):
    pages = FakeWithHistory(fake)
    async with Client(server) as client:
        first = await client.call_tool("goprofit_review_invoices", {"history_budget": 2})
        data = first.structured_content
        assert data["history"]["read_now"] == 2 and data["history"]["not_read_yet"] == 1
        second = await client.call_tool("goprofit_review_invoices", {})
    data = second.structured_content
    assert data["history"]["read_now"] == 1 and "not_read_yet" not in data["history"]
    assert sorted(pages.edit_reads) == [11, 12, 13]  # Each document is read one time.
    [invoice] = data["invoices"]
    assert invoice["status"] == "ready"
    assert invoice["period"] == {"start": "2026-11", "months": 1.0, "source": "GoProfit"}
    prefilled, proposed = invoice["lines"]
    assert prefilled["source"] == "GoProfit AI" and prefilled["account"] == "Alimenti -> Olio"
    assert proposed["department"] == "Bar" and proposed["account"] == "Alimenti -> Pesce"
    assert proposed["source"] == "history" and proposed["confident"] is True
    assert "SPIGOLA FRESCA PESCATA" in proposed["why"]
    assert pages.saves == []


@pytest.mark.anyio
async def test_import_with_proposals(server, fake, settings):
    pages = FakeWithHistory(fake)
    async with Client(server) as client:
        await client.call_tool("goprofit_review_invoices", {})
        result = await client.call_tool(
            "goprofit_import_invoice",
            {"invoice_id": INVOICE_ID, "use_proposals": True, "confirm": True},
        )
    assert not result.is_error, result.content[0].text
    [sent] = pages.saves
    assert sent["s_id_reparti_ripartizione_502_0"] == "11"
    assert sent["s_id_conti_ripartizione_502_0"] == "2002"
    assert sent["s_AI_502_0"] == "ai"
    assert sent["s_id_conti_ripartizione_501_0"] == "1001"  # GoProfit AI line stays.
    # The new document (id 2) is read into the history.
    store = HistoryStore(settings.history_path)
    assert 2 in [line.document_id for line in store.all_lines()]


@pytest.mark.anyio
async def test_months_from_the_supplier_history(server, fake):
    FakeWithHistory(
        fake,
        form=INVOICE_FORM.replace(
            'name="ValorePeriodo" value="1.0"', 'name="ValorePeriodo" value=""'
        ),
    )
    async with Client(server) as client:
        review = await client.call_tool("goprofit_review_invoices", {})
        period = review.structured_content["invoices"][0]["period"]
        assert period["months"] == 1.0 and period["source"].startswith("supplier history")
        preview = await client.call_tool(
            "goprofit_import_invoice", {"invoice_id": INVOICE_ID, "use_proposals": True}
        )
    data = preview.structured_content
    assert data["problems"] == []
    assert {"field": "ValorePeriodo", "from": "", "to": "1.0"} in data["changes"]
