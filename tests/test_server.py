from __future__ import annotations

import asyncio
from datetime import date

import httpx2
import pytest
from mcp import Client

from goprofit_mcp.server import create_server, keep_alive_loop, summarize_costs

from .conftest import serve_lists
from .fixtures import cost_line, cost_row
from .test_reports import FakeReports
from .test_tables import serve_rows

pytestmark = pytest.mark.anyio

DATA_TOOLS = {
    "goprofit_report_options",
    "goprofit_report",
    "goprofit_kpis",
    "goprofit_data_status",
    "goprofit_check_data",
    "goprofit_cost_lines",
    "goprofit_list_costs",
    "goprofit_summarize_costs",
    "goprofit_list_revenue",
    "goprofit_list_occupancy",
    "goprofit_list_suppliers",
    "goprofit_list_payments",
    "goprofit_list_invoices_to_review",
    "goprofit_invoice_rules",
    "goprofit_open_invoice",
    "goprofit_review_invoices",
}


@pytest.fixture
async def mcp_client(make_client):
    server = create_server(
        lambda: make_client(), today=lambda: date(2026, 3, 20), allow_write=False
    )
    async with Client(server, raise_exceptions=True) as client:
        yield client


async def test_tools_are_listed(mcp_client):
    result = await mcp_client.list_tools()
    tools = {tool.name: tool for tool in result.tools}
    assert set(tools) == {
        "goprofit_status",
        "goprofit_login",
        "goprofit_login_verify",
        *DATA_TOOLS,
    }
    for name in DATA_TOOLS | {"goprofit_status"}:
        assert tools[name].annotations.read_only_hint is True, name


async def test_status(mcp_client):
    result = await mcp_client.call_tool("goprofit_status", {})
    assert not result.is_error
    data = result.structured_content
    assert data["username"] == "mario"
    assert data["logged_in"] is False
    assert data["write_enabled"] is False


async def test_login_with_code(mcp_client):
    result = await mcp_client.call_tool("goprofit_login", {})
    assert result.structured_content["status"] == "code_required"

    wrong = await mcp_client.call_tool("goprofit_login_verify", {"code": "000000"})
    assert wrong.is_error
    assert "Codice errato" in wrong.content[0].text

    right = await mcp_client.call_tool("goprofit_login_verify", {"code": "123456"})
    assert right.structured_content["status"] == "logged_in"

    status = await mcp_client.call_tool("goprofit_status", {})
    assert status.structured_content["logged_in"] is True
    assert status.structured_content["session_seconds_left"] == 1200


async def test_data_tool_asks_for_code(mcp_client):
    result = await mcp_client.call_tool("goprofit_list_costs", {})
    assert result.is_error
    assert "goprofit_login_verify" in result.content[0].text


async def test_report_tool(mcp_client, fake):
    fake.two_factor = False
    FakeReports(fake)
    result = await mcp_client.call_tool("goprofit_report", {"year": 2026, "depth": 1})
    assert not result.is_error, result.content[0].text
    data = result.structured_content
    assert data["columns"] == ["2026", "2025", "delta"]
    assert data["nodes"] == [
        {
            "level": 1,
            "name": "Reddito Netto",
            "path": "Reddito Netto",
            "values": {"2026": 1100.0, "2025": 550.0, "delta": 550.0},
        }
    ]
    assert data["top_suppliers"][0]["supplier"] == "Fornitore Due"

    bad = await mcp_client.call_tool("goprofit_report", {"year": 2026, "report": "Piscina"})
    assert bad.is_error
    assert "Available: Sommario, Camere" in bad.content[0].text


async def test_kpis_tool(mcp_client, fake):
    fake.two_factor = False
    server = FakeReports(fake)
    result = await mcp_client.call_tool(
        "goprofit_kpis",
        {"year": 2026, "start_month": 11, "months": 3, "report": "Camere", "outlets": ["Bar"]},
    )
    assert not result.is_error, result.content[0].text
    data = result.structured_content
    assert data["outlets"] == ["Bar"]
    assert [post["confrontacon"] for post in server.posts] == ["0", "a-1"]
    assert all(post["id_reparti_901"] == "901" for post in server.posts)
    kpis = next(s for s in data["sections"] if s["section"] == "kpis")
    cost = kpis["rows"][0]
    assert cost["name"] == "CostPAC"
    assert cost["description"].startswith("Cost Per Available Customer")
    assert cost["values"]["2026-11"] == 31.4  # 3 months: monthly columns by default.
    assert cost["change"]["weighted_average"] == 1.48

    only = await mcp_client.call_tool(
        "goprofit_kpis",
        {"year": 2026, "months": 12, "compare_with": "none", "sections": ["totals"]},
    )
    sections = only.structured_content["sections"]
    assert [s["section"] for s in sections] == ["totals"]
    assert "change" not in sections[0]["rows"][0]


async def test_report_options_with_outlets(mcp_client, fake):
    fake.two_factor = False
    FakeReports(fake)
    result = await mcp_client.call_tool("goprofit_report_options", {"report": "Camere"})
    assert result.structured_content["outlets"] == ["Bar", "Ristorante Uno"]


async def test_list_costs_tool(mcp_client, fake):
    fake.two_factor = False
    seen = serve_rows(fake, [cost_row(1), cost_row(2)])
    result = await mcp_client.call_tool(
        "goprofit_list_costs",
        {"supplier": "Uno", "cost_type": "labour", "document_date_from": "2026-01-01"},
    )
    data = result.structured_content
    assert data["total"] == 2 and data["returned"] == 2 and not data["has_more"]
    assert "notes" not in data["rows"][0]  # Empty values are left out.
    params = seen[0].url.params
    assert params["filter"] == '{"RagioneSociale": "Uno", "TipoCosto": "Lavoro"}'
    assert params["DataDocumentoDa"] == "2026-01-01"


async def test_partial_pages_have_a_note(mcp_client, fake):
    fake.two_factor = False
    serve_rows(fake, [cost_row(n) for n in range(1, 6)])
    page = await mcp_client.call_tool("goprofit_list_costs", {"limit": 2})
    assert page.structured_content["note"].startswith("Partial: rows 1-2 of 5.")
    full = await mcp_client.call_tool("goprofit_list_costs", {"limit": 10})
    assert "note" not in full.structured_content or full.structured_content["note"] is None


async def test_revenue_summary(mcp_client, fake):
    fake.two_factor = False

    def entry(month: str, amount: str, department: str = "Camere") -> dict:
        return {"MeseText": month, "Anno": "2026", "RepartoIT": department,
                "ContoIT": "Ricavi Camere", "Prezzo": amount, "Azioni": ""}  # fmt: skip

    rows = [entry("Gennaio", "1.000,00"), entry("Gennaio", "500,50", "Bar"), entry("Marzo", "10")]
    seen = serve_lists(fake, {"elenco_movimenti_attivi": rows})
    result = await mcp_client.call_tool("goprofit_list_revenue", {"year": 2026, "summarize": True})
    assert not result.is_error, result.content[0].text
    data = result.structured_content
    assert data["entries"] == 3 and data["net_amount"] == 1510.5
    assert data["by_month"] == {"2026-01": 1500.5, "2026-03": 10.0}
    assert data["by_department"] == {"Bar": 500.5, "Camere": 1010.0}
    assert seen[0].url.params["limit"] == "20001"  # All rows in one request.


async def test_summarize_costs_tool(mcp_client, fake):
    fake.two_factor = False
    serve_rows(fake, [cost_row(1), cost_row(2, supplier="Fornitore Due", day="10/02/2026")])
    result = await mcp_client.call_tool("goprofit_summarize_costs", {})
    data = result.structured_content
    assert data["documents"] == 2
    assert data["net_amount"] == 2501.0
    assert set(data["by_month"]) == {"2026-02", "2026-03"}


async def test_list_tools_answer(mcp_client, fake):
    """Every list tool reads its URL and returns rows."""
    fake.two_factor = False
    rows_reply = httpx2.Response(200, json={"total": 0, "rows": []})
    for path in ("/gest/movimenti.php", "/gest/dati_occupazione.php", "/gest/fornitori.php"):
        fake.routes[path] = lambda request, reply=rows_reply: reply
    for name, args in [
        ("goprofit_list_revenue", {"year": 2026, "month": 1}),
        ("goprofit_list_occupancy", {"metric": "Presenze"}),
        ("goprofit_list_suppliers", {"search": "x"}),
        ("goprofit_list_payments", {"due_from": "2026-12-01"}),
        ("goprofit_list_invoices_to_review", {}),
    ]:
        result = await mcp_client.call_tool(name, args)
        assert not result.is_error, (name, result.content[0].text)
        assert result.structured_content["total"] == 0


async def test_cost_lines_tool(mcp_client, fake):
    fake.two_factor = False
    FakeReports(fake)
    lines = [cost_line(1, "Alimenti -> Pesce", "-100,00"), cost_line(2, "Bevande", "-5,00")]
    seen = serve_lists(fake, {"ricerca_movimenti_passivi": lines})

    result = await mcp_client.call_tool(
        "goprofit_cost_lines",
        {"year": 2026, "start_month": 3, "departments": ["Ristorante Due"], "account": "Pesce"},
    )
    assert not result.is_error, result.content[0].text
    assert result.structured_content["total"] == 2
    params = seen[0].url.params
    assert params["get_data_bs_vReportData2Slow"] == "1"
    assert (params["AnnoDa"], params["MeseDa"], params["ValorePeriodo"]) == ("2026", "3", "1")
    assert params["id_reparti_903"] == "903" and params["id_strutture_concat_work"] == "7"
    assert params["filter"] == '{"ContoIT": "Pesce"}'
    assert (params["sort"], params["order"]) == ("Valore", "asc")

    summary = await mcp_client.call_tool("goprofit_cost_lines", {"year": 2026, "summarize": True})
    assert summary.structured_content["value"] == -105.0

    bad = await mcp_client.call_tool(
        "goprofit_cost_lines", {"year": 2026, "departments": ["Piscina"]}
    )
    assert bad.is_error and "Available: Bar" in bad.content[0].text


async def test_data_status_tool(mcp_client, fake):
    fake.two_factor = False
    payroll = cost_row(1)
    payroll["Periodo"] = "da Inizio Febbraio 2026 per 1.0 Mesi"
    seen = serve_lists(fake, {"elenco_movimenti_passivi": [payroll]})
    result = await mcp_client.call_tool("goprofit_data_status", {})
    assert not result.is_error, result.content[0].text
    data = result.structured_content
    assert data["year"] == 2026
    months = {m["month"]: m for m in data["months"]}
    assert list(months) == ["2026-01", "2026-02", "2026-03"]
    assert months["2026-02"]["payroll_documents"] == 1
    assert "labour cost but no revenue" in months["2026-02"]["issues"][0]
    labour_request = seen[0].url.params
    assert labour_request["filter"] == '{"TipoCosto": "Lavoro"}'
    assert labour_request["DataDocumentoA"] == "2027-03-31"


async def test_check_data_tool(mcp_client, fake):
    fake.two_factor = False
    seen = serve_lists(fake, {"elenco_movimenti_passivi": [cost_row(1), cost_row(1)]})
    result = await mcp_client.call_tool("goprofit_check_data", {})
    assert not result.is_error, result.content[0].text
    data = result.structured_content
    assert (data["date_from"], data["date_to"]) == ("2025-12-20", "2026-03-20")
    assert data["documents_checked"] == 1  # The same id twice is one document.
    assert seen[0].url.params["DataDocumentoDa"] == "2025-12-20"

    bad = await mcp_client.call_tool(
        "goprofit_check_data", {"date_from": "2026-03-01", "date_to": "2026-01-01"}
    )
    assert bad.is_error


def test_summarize_costs_groups():
    rows = [
        {"document_date": "2026-01-05", "supplier": "A", "cost_type": "x", "net_amount": 10.0,
         "total_amount": 12.2},
        {"document_date": "2026-01-20", "supplier": "B", "cost_type": "x", "net_amount": 5.0,
         "total_amount": None},
    ]  # fmt: skip
    summary = summarize_costs(rows)
    assert summary.by_month["2026-01"] == {"documents": 2, "net_amount": 15.0, "total_amount": 12.2}
    assert summary.top_suppliers[0]["supplier"] == "A"
    assert summary.note is None

    cut = summarize_costs(rows, top=1)
    assert cut.top_suppliers[1] == {
        "supplier": "other (1 suppliers)",
        "documents": 1,
        "net_amount": 5.0,
        "total_amount": 0,
    }
    assert "1 biggest of 2 suppliers" in cut.note


async def test_keep_alive_loop(make_client, fake):
    fake.two_factor = False
    client = make_client()
    await client.start_login()
    task = asyncio.create_task(keep_alive_loop(client, 0.01))
    await asyncio.sleep(0.1)
    task.cancel()
    assert fake.keepalive_calls >= 2
