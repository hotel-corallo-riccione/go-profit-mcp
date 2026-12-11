from __future__ import annotations

from urllib.parse import parse_qsl, urlencode

import httpx2
import pytest

from goprofit_mcp.client import GoProfitError
from goprofit_mcp.reports import (
    DELTA,
    ReportRequest,
    Reports,
    build_tree,
    parse_kpi_catalogue,
    parse_options,
    parse_outlets,
    parse_report,
)

from .conftest import FakeGoProfit, parse_multipart
from .fixtures import (
    KPI_CATALOGUE,
    OUTLETS_REPLY,
    REPORT_FORM,
    REPORT_PAGE,
    REPORT_PAGE_VALUES,
)


def test_parse_options():
    options = parse_options(REPORT_FORM)
    assert options.reports == {"42": "Sommario", "25": "Camere", "AB": "Food & Beverage"}
    assert options.departments == {"25": "Camere", "26": "Bar"}
    assert options.years == [2025, 2026]
    assert options.structure_fields == {"id_strutture_7": "7", "id_strutture_": "7"}


def test_parse_options_without_form():
    with pytest.raises(GoProfitError, match="no filter form"):
        parse_options("<html></html>")


def test_request_fields():
    options = parse_options(REPORT_FORM)
    fields = ReportRequest(
        report="food & beverage",
        year=2026,
        start_month=3,
        months=4,
        compare_with="three_years_ago",
        depreciation="exclude",
        cost_behaviour="fixed",
        cost_type="labour",
        average=True,
        departments=("Bar",),
    ).fields(options)
    assert fields == {
        "id_strutture_7": "7",
        "id_strutture_": "7",
        "TipoCalcolo": "M",
        "id_report_pivot": "AB",
        "id_report_pivot2_26": "26",
        "meseda": "3",
        "annoda": "2026",
        "mesida": "4",
        "annida": "1",
        "confrontacon": "a-3",
        "mostradeprezzamenti": "esc",
        "costifissi": "1",
        "tipocosto": "l",
        "Azione": "checkformpivot",
    }


def test_request_with_outlets():
    options = parse_options(REPORT_FORM)
    assert options.structure_ids == "7"
    outlets = parse_outlets(OUTLETS_REPLY)
    assert outlets == {"901": "Bar", "902": "Ristorante Uno"}
    fields = ReportRequest(report="Camere", year=2026, outlets=("ristorante",)).fields(
        options, outlets
    )
    assert fields["id_reparti_902"] == "902"
    assert "id_reparti_901" not in fields
    with pytest.raises(GoProfitError, match="Unknown outlet 'Spa'.*Bar, Ristorante Uno"):
        ReportRequest(year=2026, outlets=("Spa",)).fields(options, outlets)


def test_kpi_catalogue():
    assert parse_kpi_catalogue(KPI_CATALOGUE) == {
        "CostPAC": "Cost Per Available Customer (Costo per Cliente)",
        "FI": "Frequency Index (Media Persone per Camera)",
    }


def test_parse_report_has_dashboard():
    data = parse_report(REPORT_PAGE_VALUES, "Sommario", 2026)
    assert {row.section for row in data.dashboard} >= {"totals", "kpis", "occupancy"}


def test_request_defaults_use_all_departments():
    fields = ReportRequest(year=2026).fields(parse_options(REPORT_FORM))
    assert fields["id_report_pivot"] == "42"
    assert fields["confrontacon"] == "a-1"
    assert {"id_report_pivot2_25", "id_report_pivot2_26"} <= set(fields)


@pytest.mark.parametrize(
    ("request_", "message"),
    [
        (ReportRequest(report="Piscina", year=2026), "Unknown report 'Piscina'. Available"),
        (ReportRequest(year=2019), "No data for year 2019"),
        (ReportRequest(year=2026, departments=("Spa",)), "Unknown department 'Spa'"),
        (ReportRequest(year=2026, start_month=13), "start_month"),
    ],
)
def test_request_errors(request_, message):
    with pytest.raises(GoProfitError, match=message):
        request_.fields(parse_options(REPORT_FORM))


def test_parse_report():
    data = parse_report(REPORT_PAGE, "Sommario")
    assert len(data.leaves) == 10
    assert data.leaves[0].path == ("Reddito Netto", "EBITDA", "Ricavi", "Camere")
    assert data.columns == ["2026", "2025", DELTA]
    assert data.top_suppliers == [
        {"supplier": "Fornitore Due", "cost": 40.0},
        {"supplier": "Fornitore Uno", "cost": 15.0},
    ]


def test_parse_report_without_data():
    with pytest.raises(GoProfitError, match="no data"):
        parse_report("<html></html>", "Sommario")


def test_tree_sums_leaves():
    nodes = build_tree(parse_report(REPORT_PAGE, "Sommario"), depth=3)
    by_path = {node["path"]: node for node in nodes}
    assert [node["path"] for node in nodes] == [
        "Reddito Netto",
        "Reddito Netto > EBITDA",
        "Reddito Netto > EBITDA > Ricavi",
        "Reddito Netto > EBITDA > Costi",
        "Reddito Netto > Deprezzamenti",
        "Reddito Netto > Deprezzamenti > Bar",
    ]
    assert by_path["Reddito Netto"]["values"] == {"2026": 1100.0, "2025": 550.0, DELTA: 550.0}
    assert by_path["Reddito Netto > EBITDA > Costi"]["values"]["2026"] == -300.0
    assert by_path["Reddito Netto > EBITDA"]["level"] == 2


def test_tree_branch_and_months():
    data = parse_report(REPORT_PAGE, "Sommario")
    nodes = build_tree(data, depth=2, branch="ricavi", by_month=True)
    assert [node["name"] for node in nodes] == ["Ricavi", "Camere"]
    assert nodes[0]["level"] == 1
    assert nodes[0]["months"] == {
        "1": {"2026": 1000.0, "2025": 800.0, DELTA: 200.0},
        "2": {"2026": 500.0, "2025": 0.0, DELTA: 500.0},
    }
    with pytest.raises(GoProfitError, match="No part of the report"):
        build_tree(data, branch="Piscina")


class FakeReports:
    """Report routes for the fake GoProfit."""

    def __init__(self, fake: FakeGoProfit, reply: dict | None = None) -> None:
        self.posts: list[dict[str, str]] = []
        self.helper_posts: list[dict[str, str]] = []
        self.report_gets = 0
        self.reply = reply
        fake.routes["/gest/report.php"] = self.handle
        fake.routes["/gest/funzionitrasversali.php"] = self.helpers
        fake.routes["/gest/indici.php"] = lambda request: httpx2.Response(200, html=KPI_CATALOGUE)

    def helpers(self, request: httpx2.Request) -> httpx2.Response:
        fields = parse_multipart(request)
        self.helper_posts.append(fields)
        assert fields["Azione"] == "get_ReportSelectReparti"
        return httpx2.Response(200, json=OUTLETS_REPLY)

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        if request.method == "POST":
            fields = parse_multipart(request)
            self.posts.append(fields)
            query = urlencode({k: v for k, v in fields.items() if k != "Azione"})
            reply = self.reply or {"success": True, "url_location": f"/gest/report.php?{query}"}
            return httpx2.Response(200, json=reply)
        query = dict(parse_qsl(request.url.query.decode()))
        if query:
            self.report_gets += 1
            page = REPORT_PAGE_VALUES if query.get("confrontacon") == "0" else REPORT_PAGE
            return httpx2.Response(200, html=page)
        return httpx2.Response(200, html=REPORT_FORM)


@pytest.mark.anyio
async def test_reports_run_and_cache(make_client, fake: FakeGoProfit):
    fake.two_factor = False
    server = FakeReports(fake)
    reports = Reports(make_client())

    data = await reports.run(ReportRequest(year=2026, months=2))
    assert data.label == "Sommario"
    assert server.posts[0]["Azione"] == "checkformpivot"
    assert server.posts[0]["mesida"] == "2"

    await reports.run(ReportRequest(year=2026, months=2))
    assert len(server.posts) == 1 and server.report_gets == 1  # From the cache.

    await reports.run(ReportRequest(year=2026, months=3))
    assert len(server.posts) == 2


@pytest.mark.anyio
async def test_reports_outlets_are_looked_up_once(make_client, fake: FakeGoProfit):
    fake.two_factor = False
    server = FakeReports(fake)
    reports = Reports(make_client())

    await reports.run(ReportRequest(report="Camere", year=2026, outlets=("Bar",)))
    await reports.run(ReportRequest(report="Camere", year=2026, outlets=("Bar",)))
    assert server.posts[0]["id_reparti_901"] == "901"
    assert server.helper_posts == [
        {"Azione": "get_ReportSelectReparti", "id_report_pivot": "25", "id_strutture_concat": "7"}
    ]
    assert (await reports.kpi_descriptions())["FI"].startswith("Frequency Index")


@pytest.mark.anyio
async def test_reports_refused_filters(make_client, fake: FakeGoProfit):
    fake.two_factor = False
    FakeReports(fake, reply={"success": False, "fields": {"meseda": "Scegli <b>il mese</b>"}})
    with pytest.raises(GoProfitError, match="refused the report filters: Scegli il mese"):
        await Reports(make_client()).run(ReportRequest(year=2026))


@pytest.mark.anyio
async def test_report_form_is_tried_again(make_client, fake: FakeGoProfit):
    """GoProfit can send another page one time, for example after a login."""
    fake.two_factor = False
    pages = ["<html><title>GoProfit</title></html>", REPORT_FORM]
    fake.routes["/gest/report.php"] = lambda request: httpx2.Response(200, html=pages.pop(0))
    options = await Reports(make_client()).options()
    assert options.years == [2025, 2026]


@pytest.mark.anyio
async def test_report_form_missing_two_times(make_client, fake: FakeGoProfit):
    fake.two_factor = False
    fake.routes["/gest/report.php"] = lambda request: httpx2.Response(
        200, html="<html><title>Avviso</title></html>"
    )
    with pytest.raises(GoProfitError, match="no filter form \\(page title: 'Avviso'\\)"):
        await Reports(make_client()).options()
