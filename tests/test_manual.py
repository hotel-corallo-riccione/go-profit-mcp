"""Manual cost documents (payroll). Sample data only."""

from __future__ import annotations

import json
from datetime import date
from urllib.parse import parse_qs

import httpx2
import pytest
from mcp import Client

from goprofit_mcp import manual
from goprofit_mcp.server import create_server

from .conftest import FakeGoProfit, parse_multipart
from .fixtures import (
    MANUAL_DRAFT_FORM,
    MANUAL_LINES_PAGE,
    MANUAL_SUPPLIER_ROWS,
    cost_row,
    manual_accounts_reply,
    manual_departments_reply,
    manual_flags_reply,
    manual_new_part_reply,
)

DRAFT_URL = (
    "%2Fgest%2Fmovimenti.php%3FAzione%3Dform_gestisci_movimenti_passivi_ac"
    "%26id_fatture%3D7001%26id_fornitori%3D88"
)


def _row(number: int, period: str, amount: str) -> dict:
    row = cost_row(number, supplier="Personale Sala", day="10/03/2026")
    row["Periodo"] = f"da Inizio {period} 2026<br>per 1.0 Mesi"
    row["Prezzo"] = f"{amount} &euro;"
    row["TipoCosto"] = "Costo del Lavoro"
    return row


class FakeManual:
    """The pages of the manual cost document in the fake GoProfit."""

    def __init__(self, fake: FakeGoProfit) -> None:
        self.posts: list[dict[str, str]] = []
        self.helpers_seen: list[str] = []
        self.saved = False
        self.lines_reply: dict | None = None
        fake.two_factor = False
        fake.routes["/gest/movimenti.php"] = self.movements
        fake.routes["/gest/fornitori.php"] = self.suppliers
        fake.routes["/gest/funzionitrasversali.php"] = self.helpers

    def suppliers(self, request: httpx2.Request) -> httpx2.Response:
        rows = MANUAL_SUPPLIER_ROWS
        return httpx2.Response(200, json={"total": len(rows), "rows": rows})

    def movements(self, request: httpx2.Request) -> httpx2.Response:
        if request.method == "POST":
            fields = parse_multipart(request)
            self.posts.append(fields)
            action = fields["Azione"]
            if action == "check_aggiungi_movimenti_passivi":
                url = "%2Fgest%2Fmovimenti.php%3FAzione%3Dformscegli_movimenti_passivi"
                return httpx2.Response(200, json={"success": True, "url_location": url})
            if action == "righe_movimenti_passivi":
                reply = self.lines_reply or {"success": True, "url_location": DRAFT_URL}
                return httpx2.Response(200, json=reply)
            if action == "salvaform_gestisci_movimenti_passivi_ac":
                self.saved = True
                return httpx2.Response(200, json={"success": True, "url_location": "x"})
            raise AssertionError(f"unexpected post {action!r}")
        params = request.url.params
        action = params.get("Azione")
        if action == "formrighe_movimenti_passivi":
            return httpx2.Response(200, html=MANUAL_LINES_PAGE)
        if action == "form_gestisci_movimenti_passivi_ac" and params.get("id_fatture") == "7001":
            return httpx2.Response(200, html=MANUAL_DRAFT_FORM)
        if action == "form_gestisci_movimenti_passivi_ac":  # previous document
            page = MANUAL_DRAFT_FORM.replace('name="id_movimenti" value="0"', 'value="1"')
            return httpx2.Response(200, html=page)
        if action == "elenco_movimenti_passivi":
            rows = [_row(1, "Febbraio", "4.800,00")]
            if self.saved:
                rows.insert(0, _row(2, "Marzo", "5.000,00"))
            return httpx2.Response(200, json={"total": len(rows), "rows": rows})
        raise AssertionError(f"unexpected action {action!r}")

    def helpers(self, request: httpx2.Request) -> httpx2.Response:
        if request.method == "POST":
            fields = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        else:
            fields = dict(request.url.params)
        action = fields["Azione"]
        self.helpers_seen.append(action)
        if action == "getSelectRepartiMovimenti":
            return httpx2.Response(200, json=manual_departments_reply(fields["name"]))
        if action == "getSelectConti":
            return httpx2.Response(
                200, json=manual_accounts_reply(fields["id_reparti"], fields["name"])
            )
        if action == "getAttConto":
            return httpx2.Response(200, json=manual_flags_reply(fields["id_conti"]))
        if action == "getHTMLRowRipartizioniSingoliArticoli":
            return httpx2.Response(
                200, json=manual_new_part_reply(fields["id_fatture_righe"], fields["Chiave"])
            )
        raise AssertionError(f"unexpected helper {action!r}")


@pytest.fixture
def server_for(make_client):
    def factory(*, tools_on: bool, client_writes: bool):
        return create_server(lambda: make_client(allow_write=client_writes), allow_write=tools_on)

    return factory


ARGS = {
    "supplier": "personale sala",
    "description": "paghe marzo",
    "amount": 5000,
    "period_start": "2026-03",
    "document_date": "2026-04-10",
}
TWO_PARTS = [
    {"department": "Sala", "account": "Salari"},
    {"department": "Ricevimento", "account": "Salari", "amount": 1200.5},
]


# ----------------------------------------------------------------- pure parts


def _request(parts: list[manual.PartRequest], amount: float = 100.0) -> manual.ManualRequest:
    return manual.ManualRequest("S", "d", amount, date(2026, 3, 1), (2026, 3), 1, parts)


def test_check_request():
    part = manual.PartRequest
    assert manual.check_request(_request([])) == []
    assert manual.check_request(_request([part("a", "b"), part("c", "d", 30)])) == []
    assert "exactly one part" in manual.check_request(_request([part("a", "b"), part("c", "d")]))[0]
    assert (
        "less than the amount"
        in manual.check_request(_request([part("a", "b"), part("c", "d", 100)]))[0]
    )
    assert "At most two" in manual.check_request(_request([part("a", "b", 1)] * 3))[0]
    assert "its amount" in manual.check_request(_request([part("a", "b", 99)]))[0]
    assert "more than 0" in manual.check_request(_request([], amount=0))[0]


def test_draft_id_of():
    assert manual.draft_id_of(DRAFT_URL) == 7001
    with pytest.raises(manual.GoProfitError):
        manual.draft_id_of("%2Fgest%2Fmovimenti.php%3FAzione%3Delenco")


# ------------------------------------------------------------------ server


@pytest.mark.anyio
async def test_tool_only_with_writes_on(server_for):
    async with Client(server_for(tools_on=False, client_writes=False)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
    assert "goprofit_add_manual_cost" not in names
    async with Client(server_for(tools_on=True, client_writes=True)) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    assert tools["goprofit_add_manual_cost"].annotations.read_only_hint is False


@pytest.mark.anyio
async def test_preview_sends_nothing(server_for, fake):
    pages = FakeManual(fake)
    async with Client(server_for(tools_on=True, client_writes=False)) as client:
        result = await client.call_tool("goprofit_add_manual_cost", {**ARGS, "parts": TWO_PARTS})
    assert not result.is_error, result.content[0].text
    data = result.structured_content
    assert data["status"] == "preview" and data["problems"] == []
    assert data["supplier"] == "Personale Sala"
    assert data["parts"] == [
        {"department": "Sala", "account": "Salari", "amount": 3799.5, "kind": "rest"},
        {"department": "Ricevimento", "account": "Salari", "amount": 1200.5, "kind": "fixed"},
    ]
    assert data["previous_document"]["lines"][0]["description"] == "paghe marzo"
    assert data["already_entered"] == []
    assert pages.posts == []
    assert all(r.method == "GET" for r in fake.requests if r.url.path.endswith("movimenti.php"))


@pytest.mark.anyio
async def test_preview_shows_documents_of_the_same_month(server_for, fake):
    pages = FakeManual(fake)
    pages.saved = True  # The list already has a March document.
    async with Client(server_for(tools_on=True, client_writes=False)) as client:
        result = await client.call_tool("goprofit_add_manual_cost", ARGS)
    assert [row["period_start"] for row in result.structured_content["already_entered"]] == [
        "2026-03"
    ]


@pytest.mark.anyio
async def test_confirm_sends_the_browser_steps(server_for, fake, settings):
    pages = FakeManual(fake)
    async with Client(server_for(tools_on=True, client_writes=True)) as client:
        result = await client.call_tool(
            "goprofit_add_manual_cost", {**ARGS, "parts": TWO_PARTS, "confirm": True}
        )
    assert not result.is_error, result.content[0].text
    data = result.structured_content
    assert data["status"] == "saved"
    assert [row["net_amount"] for row in data["cost_documents"]] == [5000.0]

    check, lines, save = pages.posts
    assert check == {
        "id_fornitori_text": "Personale Sala",
        "id_fornitori": "88",
        "Azione": "check_aggiungi_movimenti_passivi",
        "cf": "movimenti_passivi_form_forn",
        "id_movimenti": "",
    }
    assert lines == {
        "Descrizione_0": "paghe marzo",
        "Totale_0": "5000.00",
        "Azione": "righe_movimenti_passivi",
        "TipoCosto": "L",
        "id_fornitori": "88",
    }
    assert save["DataDocumento"] == "2026-04-10"
    assert (save["MeseDa"], save["AnnoDa"], save["ValorePeriodo"]) == ("3", "2026", "1.0")
    # The part that gets the rest: Sala, 100 % of what is left.
    assert save["s_id_reparti_ripartizione_601_0"] == "20"
    assert save["s_id_conti_ripartizione_601_0"] == "4001"
    assert save["s_AI_601_0"] == "ai"  # 4001 is the AI suggestion.
    assert save["s_UsaPercentuale_ripartizione_601_0"] == "1"
    assert save["s_Valore_ripartizione_601_0"] == "3799.5"
    assert save["s_RipartisciSuChiusura_601_0"] == "0"  # From getAttConto.
    # The new part (key from the add button): fixed amount, no percent.
    assert save["s_id_reparti_ripartizione_601_2"] == "21"
    assert save["s_id_conti_ripartizione_601_2"] == "4101"
    assert save["s_AI_601_2"] == "man"
    assert "s_UsaPercentuale_ripartizione_601_2" not in save
    assert save["s_Percentuale_ripartizione_601_2"] == "0"
    assert save["s_Valore_ripartizione_601_2"] == "1200.50"
    assert save["s_RipartisciSuChiusura_601_2"] == "1"
    names = list(save)
    assert names.index("s_RipartisciSuChiusura_601_2") < names.index("Azione")
    assert names.index("s_RipartisciSuChiusura_601_0") < names.index("s_AI_601_2")

    audit = [
        json.loads(line)
        for line in (settings.state_dir / "audit.jsonl").read_text("utf-8").splitlines()
    ]
    assert [entry["step"] for entry in audit] == ["supplier", "lines", "save"]
    assert audit[2]["draft_id"] == 7001 and audit[2]["reply"]["success"] is True


@pytest.mark.anyio
async def test_draft_id_saves_only_the_form(server_for, fake):
    pages = FakeManual(fake)
    async with Client(server_for(tools_on=True, client_writes=True)) as client:
        result = await client.call_tool(
            "goprofit_add_manual_cost", {**ARGS, "draft_id": 7001, "confirm": True}
        )
    assert not result.is_error, result.content[0].text
    [save] = pages.posts
    assert save["Azione"] == "salvaform_gestisci_movimenti_passivi_ac"
    assert save["s_Valore_ripartizione_601_0"] == "5000"
    assert "getHTMLRowRipartizioniSingoliArticoli" not in pages.helpers_seen


@pytest.mark.anyio
async def test_wrong_draft_amount_is_not_saved(server_for, fake):
    pages = FakeManual(fake)
    async with Client(server_for(tools_on=True, client_writes=True)) as client:
        result = await client.call_tool(
            "goprofit_add_manual_cost", {**ARGS, "amount": 4000, "confirm": True}
        )
    assert result.is_error
    message = result.content[0].text
    assert "not 4000.00" in message and "draft_id=7001" in message
    assert [p["Azione"] for p in pages.posts] == [
        "check_aggiungi_movimenti_passivi",
        "righe_movimenti_passivi",
    ]


@pytest.mark.anyio
async def test_refused_lines_stop(server_for, fake):
    pages = FakeManual(fake)
    pages.lines_reply = {"success": False, "fields": {"Totale_0": "Valore obbligatorio"}}
    async with Client(server_for(tools_on=True, client_writes=True)) as client:
        result = await client.call_tool("goprofit_add_manual_cost", {**ARGS, "confirm": True})
    assert result.is_error and "Valore obbligatorio" in result.content[0].text
    assert len(pages.posts) == 2


@pytest.mark.anyio
async def test_names_must_match(server_for, fake):
    FakeManual(fake)
    async with Client(server_for(tools_on=True, client_writes=False)) as client:
        many = await client.call_tool("goprofit_add_manual_cost", {**ARGS, "supplier": "sala"})
        assert many.is_error and "More than one supplier" in many.content[0].text
        bad = await client.call_tool(
            "goprofit_add_manual_cost",
            {**ARGS, "parts": [{"department": "Bar", "account": "Salari"}]},
        )
    assert bad.is_error and "No department 'Bar'" in bad.content[0].text
