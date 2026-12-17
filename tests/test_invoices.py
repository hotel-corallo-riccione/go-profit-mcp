"""Invoice import: form parsing, preview and the write guard. Sample data only."""

from __future__ import annotations

import json
from urllib.parse import parse_qs

import httpx2
import pytest
from mcp import Client

from goprofit_mcp import html, invoices
from goprofit_mcp.client import GoProfitError
from goprofit_mcp.server import create_server

from .conftest import FakeGoProfit, parse_multipart
from .fixtures import (
    INVOICE_FORM,
    account_flags_reply,
    cost_row,
    select_accounts_reply,
    xml_view_reply,
)

INVOICE_ID = 4242
FORM_PATH = (
    "/gest/movimenti.php?Azione=form_gestisci_movimenti_passivi_ac"
    f"&id_fatture=9001&id_fornitori=77&id_cassetto_scansionati={INVOICE_ID}"
)


class FakeInvoices:
    """The invoice pages of the fake GoProfit."""

    def __init__(self, fake: FakeGoProfit, form: str = INVOICE_FORM) -> None:
        self.form = form
        self.saves: list[dict[str, str]] = []
        self.helper_calls: list[dict[str, str]] = []
        self.save_reply: dict | None = None
        self.save_status = 200
        self.imported = False
        fake.two_factor = False
        fake.routes["/gest/movimenti.php"] = self.movements
        fake.routes["/gest/funzionitrasversali.php"] = self.helpers

    def movements(self, request: httpx2.Request) -> httpx2.Response:
        if request.method == "POST":
            self.saves.append(parse_multipart(request))
            if self.save_status != 200:
                return httpx2.Response(self.save_status, text="error")
            reply = self.save_reply or {
                "success": True,
                "url_location": "%2Fgest%2Fmovimenti.php%3FAzione%3Delenco_fatture_importare",
            }
            self.imported = bool(reply.get("success"))
            return httpx2.Response(200, json=reply)
        action = request.url.params.get("Azione")
        if action == "check_aggiungi_movimenti_passivi_xml_cassetto":
            return httpx2.Response(302, headers={"location": FORM_PATH})
        if action == "form_gestisci_movimenti_passivi_ac":
            return httpx2.Response(200, html=self.form)
        if action == "xml_modal":
            return httpx2.Response(200, json=xml_view_reply())
        if action == "elenco_fatture_importare":
            rows = [] if self.imported else [{"0": str(INVOICE_ID), "RagioneSociale": "X"}]
            return httpx2.Response(200, json={"total": len(rows), "rows": rows})
        if action == "elenco_movimenti_passivi":
            rows = [cost_row(1)]
            if self.imported:
                row = cost_row(2, supplier="Fornitore Prova S.r.l.")
                row["NumeroDocumento"] = "FT-100"
                row["Azioni"] = row["Azioni"].replace("555", str(INVOICE_ID))
                rows.append(row)
            return httpx2.Response(200, json={"total": len(rows), "rows": rows})
        raise AssertionError(f"unexpected action {action!r}")

    def helpers(self, request: httpx2.Request) -> httpx2.Response:
        if request.method == "POST":
            fields = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        else:
            fields = dict(request.url.params)
        fields.setdefault("id_conti_filter", "")
        self.helper_calls.append(fields)
        if fields["Azione"] == "getSelectConti":
            return httpx2.Response(
                200, json=select_accounts_reply(fields["id_reparti"], fields["name"])
            )
        if fields["Azione"] == "getAttConto":
            return httpx2.Response(200, json=account_flags_reply(fields["id_conti"]))
        raise AssertionError(f"unexpected helper {fields['Azione']!r}")


# ----------------------------------------------------------------- pure parts


def test_serialize_form_like_the_browser():
    page = """<form id="f">
      <input name="a" value="1"><input name="off" type="checkbox" value="1">
      <input name="on" type="checkbox" value="2" checked><input name="d" value="x" disabled>
      <input type="submit" name="go" value="OK"><button name="b">B</button>
      <select name="s1"><option value="x">X</option><option value="y" selected>Y</option></select>
      <select name="s2"><option value="0" selected disabled>-</option></select>
      <select name="s3"><option value="0" disabled>-</option><option value="5">5</option></select>
      <textarea name="t">hello</textarea></form>"""
    form = html.soup(page).find("form")
    assert html.serialize_form(form) == [
        ("a", "1"),
        ("on", "2"),
        ("s1", "y"),
        ("s3", "5"),
        ("t", "hello"),
    ]
    assert html.field_names(form)[:3] == ["a", "off", "on"]


def test_parse_form():
    form = invoices.parse_form(INVOICE_FORM, INVOICE_ID)
    assert form.supplier == "Fornitore Prova S.r.l."
    assert form.supplier_id == "77" and form.structure_id == "5"
    assert [d.name for d in form.departments] == ["Ristorante", "Bar", "Utenze", "Colazione"]
    assert form.years == [2026, 2027]
    assert "id_conti_ripartizione_0" not in form.fields  # Disabled option: not sent.
    assert "checksplitarticoli" not in form.fields
    first, second = form.lines
    assert first.description == "OLIO EXTRAVERGINE 5L" and first.net_amount == 40.5
    assert first.splits[0].account.name == "Alimenti -> Olio"
    assert second.splits[0].account is None
    assert second.splits[0].ai_account_ids == ["1002", "2002"]
    assert form.payments() == [
        {
            "due_date": "2027-01-31",
            "amount": 66.83,
            "method": "bonifico",
            "iban": "IT00X0000000000000000000001",
        }
    ]
    view = invoices.describe_form(form)
    assert view["missing"] == ["Line 2 has no department and account."]
    assert view["period"] == {
        "unit": "months",
        "start": "2026-11",
        "from_middle": False,
        "length": 1.0,
    }
    assert view["lines"][1]["needs_choice"] is True
    assert view["lines"][1]["ai_departments"] == ["Ristorante", "Bar"]


def test_parse_form_refuses_other_pages():
    with pytest.raises(GoProfitError, match="did not open the import form"):
        invoices.parse_form("<html><body>Elenco</body></html>", 1)
    edit = INVOICE_FORM.replace('name="id_movimenti" value="0"', 'name="id_movimenti" value="12"')
    with pytest.raises(GoProfitError, match="existing cost document 12"):
        invoices.parse_form(edit, 1)


def test_parse_xml_view():
    view = invoices.parse_xml_view(xml_view_reply())
    assert view["file"] == "IT000_test.xml"
    assert view["notes"] == ["DDT 55 del 06-12-2026"]  # The dashes line is left out.
    assert view["lines"][0] == {
        "code": "A1",
        "description": "OLIO EXTRAVERGINE 5L",
        "quantity": 1.0,
        "unit_price": 40.5,
        "unit": "PZ",
        "vat_percent": 10.0,
        "total": 40.5,
    }
    assert view["lines"][1]["description"] == "SPIGOLA FRESCA Spedito a: Via Mare 1"
    assert {"Causale": "CONSEGNA RISTORANTE"} in view["details"]
    assert {"Totale documento": "66,83"} in view["details"]


def test_split_values_and_js_numbers():
    assert invoices.js_number(12.50) == "12.5"
    assert invoices.js_number(50.0) == "50"
    assert invoices.js_number(-2.0) == "-2"
    assert invoices.split_values(12.5, [("a", 100.0)]) == {"a": "12.5"}
    assert invoices.split_values(10.0, [("a", 33.33), ("b", 66.67)]) == {"a": "3.33", "b": "6.67"}
    assert invoices.split_values(10.0, [("a", 50.0)]) is None
    assert invoices.split_values(10.0, []) is None


def test_find_option():
    options = [
        invoices.Option("1", "Alimenti -> Pesce"),
        invoices.Option("2", "Gas -> Gas Sede 1"),
        invoices.Option("3", "Gas -> Gas Sede 2"),
    ]
    assert invoices.find_option(options, "alimenti→pesce", "account").id == "1"
    assert invoices.find_option(options, "Pesce", "account").id == "1"
    assert invoices.find_option(options, "2", "account").id == "2"
    with pytest.raises(GoProfitError, match="No account 'Gas'"):
        invoices.find_option(options, "Gas", "account")


# ------------------------------------------------------------------ server


@pytest.fixture
def server_for(make_client):
    def factory(*, tools_on: bool, client_writes: bool):
        return create_server(lambda: make_client(allow_write=client_writes), allow_write=tools_on)

    return factory


@pytest.mark.anyio
async def test_import_tool_only_with_writes_on(server_for):
    async with Client(server_for(tools_on=False, client_writes=False)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
    assert "goprofit_open_invoice" in names and "goprofit_memory" in names
    assert "goprofit_import_invoice" not in names

    async with Client(server_for(tools_on=True, client_writes=True)) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    annotations = tools["goprofit_import_invoice"].annotations
    assert annotations.read_only_hint is False and annotations.idempotent_hint is False
    assert tools["goprofit_open_invoice"].annotations.read_only_hint is True


@pytest.mark.anyio
async def test_memory(server_for, settings):
    folder = settings.memory_path
    async with Client(server_for(tools_on=False, client_writes=False)) as client:

        async def read(**args):
            return (await client.call_tool("goprofit_memory", args)).structured_content

        missing = await read()
        assert missing == {
            "folder": str(folder),
            "file": "INDEX.md",
            "exists": False,
            "text": None,
            "files": [],
            "exact_rules": [],
        }
        folder.mkdir(parents=True)
        (folder / "INDEX.md").write_text("- invoices.md: fatture", "utf-8")
        (folder / "invoices.md").write_text("Pesce -> Ristorante", "utf-8")
        index = await read()
        assert index["text"] == "- invoices.md: fatture"
        assert index["files"] == ["INDEX.md", "invoices.md"]
        note = await read(file="invoices")
        assert (note["file"], note["text"]) == ("invoices.md", "Pesce -> Ristorante")
        assert (await read(file="payroll.md"))["exists"] is False
        for wrong in ("../session.json", "../x.md", "sub/a.md"):
            result = await client.call_tool("goprofit_memory", {"file": wrong})
            assert result.is_error, wrong


@pytest.mark.anyio
async def test_open_invoice(server_for, fake):
    pages = FakeInvoices(fake)
    async with Client(server_for(tools_on=False, client_writes=False)) as client:
        result = await client.call_tool(
            "goprofit_open_invoice", {"invoice_id": INVOICE_ID, "accounts_for": ["bar"]}
        )
    data = result.structured_content
    assert not result.is_error
    assert data["supplier"] == "Fornitore Prova S.r.l."
    assert data["accounts"] == {"Bar": ["Alimenti -> Pesce", "Bevande -> Vino"]}
    assert data["e_invoice"]["notes"] == ["DDT 55 del 06-12-2026"]
    assert all(r.method == "GET" for r in fake.requests if r.url.path.endswith("movimenti.php"))
    assert pages.helper_calls[0]["Azione"] == "getSelectConti"
    assert pages.helper_calls[0]["id_fornitori"] == "77"


@pytest.mark.anyio
async def test_preview_sends_nothing(server_for, fake):
    pages = FakeInvoices(fake)
    async with Client(server_for(tools_on=True, client_writes=False)) as client:
        result = await client.call_tool(
            "goprofit_import_invoice",
            {
                "invoice_id": INVOICE_ID,
                "lines": [{"line": 2, "department": "Ristorante", "account": "Pesce"}],
                "period_start": "2026-12",
            },
        )
    data = result.structured_content
    assert data["status"] == "preview" and data["problems"] == []
    assert data["lines"][1] == {
        "line": 2,
        "description": "SPIGOLA FRESCA",
        "detail": "1.00 PZ x 20.25=20.25€",
        "net_amount": 20.25,
        "department": "Ristorante",
        "account": "Alimenti -> Pesce",
        "source": "set now",
    }
    assert data["lines"][0]["source"] == "prefilled"
    assert data["changes"] == [{"field": "MeseDa", "from": "11", "to": "12"}]
    assert data["period"]["start"] == "2026-12"
    assert pages.saves == []


@pytest.mark.anyio
async def test_preview_shows_problems(server_for, fake):
    form = INVOICE_FORM.replace('name="ValorePeriodo" value="1.0"', 'name="ValorePeriodo" value=""')
    pages = FakeInvoices(fake, form=form)
    async with Client(server_for(tools_on=True, client_writes=True)) as client:
        preview = await client.call_tool("goprofit_import_invoice", {"invoice_id": INVOICE_ID})
        assert preview.structured_content["problems"] == [
            "The period has no number of months. Give period_months.",
            "Line 2 (SPIGOLA FRESCA) has no department and account. Give them in `lines`.",
        ]
        refused = await client.call_tool(
            "goprofit_import_invoice", {"invoice_id": INVOICE_ID, "confirm": True}
        )
    assert refused.is_error and "Not imported" in refused.content[0].text
    assert pages.saves == []


@pytest.mark.anyio
async def test_confirm_needs_writes_on_in_the_client(server_for, fake, settings):
    pages = FakeInvoices(fake)
    async with Client(server_for(tools_on=True, client_writes=False)) as client:
        result = await client.call_tool(
            "goprofit_import_invoice",
            {
                "invoice_id": INVOICE_ID,
                "lines": [{"line": 2, "department": "Bar", "account": "Pesce"}],
                "confirm": True,
            },
        )
    assert result.is_error and "Writes are off" in result.content[0].text
    assert pages.saves == []
    audit = (settings.state_dir / "audit.jsonl").read_text("utf-8").splitlines()
    assert "Writes are off" in json.loads(audit[0])["error"]


@pytest.mark.anyio
async def test_confirm_sends_the_browser_fields(server_for, fake, settings):
    pages = FakeInvoices(fake)
    async with Client(server_for(tools_on=True, client_writes=True)) as client:
        result = await client.call_tool(
            "goprofit_import_invoice",
            {
                "invoice_id": INVOICE_ID,
                "lines": [{"line": 2, "department": "Bar", "account": "Alimenti -> Pesce"}],
                "confirm": True,
            },
        )
    assert not result.is_error, result.content[0].text
    data = result.structured_content
    assert data["status"] == "imported" and data["still_to_review"] is False
    assert [d["document_number"] for d in data["cost_documents"]] == ["FT-100"]

    [sent] = pages.saves
    expected = dict(invoices.parse_form(INVOICE_FORM, INVOICE_ID).fields)
    expected |= {
        "s_id_reparti_ripartizione_502_0": "11",
        "s_id_conti_ripartizione_502_0": "2002",
        "s_AI_502_0": "ai",  # 2002 is a GoProfit AI suggestion.
        "s_CostiFissi_502_0": "0",  # From getAttConto of 2002.
        "s_RipartisciSuChiusura_502_0": "1",
        "s_Valore_ripartizione_501_0": "40.5",
        "s_Valore_ripartizione_502_0": "20.25",
    }
    assert sent == expected
    assert list(sent) == [n for n in invoices.parse_form(INVOICE_FORM, 1).order if n in sent]

    entry = json.loads((settings.state_dir / "audit.jsonl").read_text("utf-8"))
    assert entry["tool"] == "goprofit_import_invoice" and entry["invoice_id"] == INVOICE_ID
    assert entry["reply"]["success"] is True


@pytest.mark.anyio
async def test_manual_account_and_other_lines(server_for, fake):
    pages = FakeInvoices(fake)
    async with Client(server_for(tools_on=True, client_writes=True)) as client:
        result = await client.call_tool(
            "goprofit_import_invoice",
            {
                "invoice_id": INVOICE_ID,
                "other_lines": {"department": "Ristorante", "account": "Pulizia"},
                "confirm": True,
            },
        )
    assert not result.is_error, result.content[0].text
    [sent] = pages.saves
    for key in ("501_0", "502_0"):
        assert sent[f"s_id_conti_ripartizione_{key}"] == "1003"
        assert sent[f"s_AI_{key}"] == "man"  # 1003 is not a GoProfit AI suggestion.
        assert sent[f"s_CostiFissi_{key}"] == "1"
    flag_calls = [c for c in pages.helper_calls if c["Azione"] == "getAttConto"]
    assert len(flag_calls) == 1  # The flags of one account are asked one time.


@pytest.mark.anyio
async def test_refused_import_shows_the_messages(server_for, fake):
    pages = FakeInvoices(fake)
    pages.save_reply = {"success": False, "fields": {"MeseDa": "<b>Periodo</b> chiuso"}}
    async with Client(server_for(tools_on=True, client_writes=True)) as client:
        result = await client.call_tool(
            "goprofit_import_invoice",
            {
                "invoice_id": INVOICE_ID,
                "lines": [{"line": 2, "department": "Bar", "account": "Pesce"}],
                "confirm": True,
            },
        )
    assert result.is_error and "Periodo chiuso" in result.content[0].text


@pytest.mark.anyio
async def test_failed_write_is_not_sent_again(server_for, fake):
    pages = FakeInvoices(fake)
    pages.save_status = 503
    async with Client(server_for(tools_on=True, client_writes=True)) as client:
        result = await client.call_tool(
            "goprofit_import_invoice",
            {
                "invoice_id": INVOICE_ID,
                "lines": [{"line": 2, "department": "Bar", "account": "Pesce"}],
                "confirm": True,
            },
        )
    assert result.is_error
    assert len(pages.saves) == 1


@pytest.mark.anyio
async def test_unknown_names_list_the_choices(server_for, fake):
    FakeInvoices(fake)
    async with Client(server_for(tools_on=True, client_writes=True)) as client:
        result = await client.call_tool(
            "goprofit_import_invoice",
            {
                "invoice_id": INVOICE_ID,
                "lines": [{"line": 2, "department": "Bar", "account": "Carne"}],
            },
        )
        line = await client.call_tool(
            "goprofit_import_invoice",
            {
                "invoice_id": INVOICE_ID,
                "lines": [{"line": 9, "department": "Bar", "account": "Pesce"}],
            },
        )
    assert result.is_error
    assert "Choices: Alimenti -> Pesce, Bevande -> Vino" in result.content[0].text
    assert line.is_error and "no line 9" in line.content[0].text
