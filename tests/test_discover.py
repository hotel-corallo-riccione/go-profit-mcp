from __future__ import annotations

import json

import pytest

from goprofit_mcp.discover import discover, find_actions, find_endpoints, is_safe_link

from .conftest import HOME_PATH, FakeGoProfit

pytestmark = pytest.mark.anyio

SAMPLE_JS = """
var ENDPOINT = '/panelbs4dev/lib/login3.php';
$.ajax({ url: '/panelbs4dev/lib/reparti.php', data: { Azione: 'lista_reparti' } });
$.post("/panelbs4dev/lib/costi.php?Azione=elenco_costi", {});
fetch(`/api/v1/report`);
table.DataTable({ ajax: '/panelbs4dev/lib/dt_fatture.php' });
"""


def test_find_endpoints():
    assert find_endpoints(SAMPLE_JS) >= {
        "/panelbs4dev/lib/login3.php",
        "/panelbs4dev/lib/reparti.php",
        "/panelbs4dev/lib/costi.php?Azione=elenco_costi",
        "/api/v1/report",
        "/panelbs4dev/lib/dt_fatture.php",
    }


def test_find_actions():
    page = '<input type="hidden" name="Azione" value="login">'
    assert find_actions(SAMPLE_JS + page) >= {"lista_reparti", "elenco_costi", "login"}


@pytest.mark.parametrize(
    ("url", "safe"),
    [
        ("https://goprofit.test/panelbs4dev/costi.php", True),
        ("https://goprofit.test/gest/movimenti.php?Azione=elenco_movimenti_passivi", True),
        ("https://goprofit.test/gest/movimenti.php?Azione=form_gestisci_movimenti_ac&id=3", True),
        ("https://goprofit.test/gest/movimenti.php?Azione=elimina_movimenti_passivi&id=3", False),
        ("https://goprofit.test/gest/movimenti.php?Azione=elenco_x&export_excel=1", False),
        ("https://goprofit.test/gest/x.php?Azione=nuova_azione_sconosciuta", False),
        ("https://goprofit.test/panelbs4dev/lib/login.php?logout=1", False),
        ("https://goprofit.test/logout", False),
        ("https://goprofit.test/panelbs4dev/report.pdf", False),
        ("https://other.test/page", False),
        ("javascript:void(0)", False),
    ],
)
def test_is_safe_link(url, safe):
    assert is_safe_link(url, "goprofit.test") is safe


async def test_discover_follows_only_safe_links(make_client, fake: FakeGoProfit, tmp_path):
    fake.two_factor = False
    fake.pages = {
        HOME_PATH: """<html><head><title>Home</title>
            <script src="/panelbs4dev/js/app.js"></script>
            <script src="https://cdn.example/jquery.js"></script></head><body>
            <a href="/panelbs4dev/costi.php?Azione=elenco_costi">Costi</a>
            <a href="/panelbs4dev/logout.php">Esci</a>
            <a href="/panelbs4dev/lib/x.php?Azione=elimina&id=1">Elimina</a>
            <form id="f1" method="post"><input type="hidden" name="Azione" value="salva"></form>
            </body></html>""",
        "/panelbs4dev/costi.php": """<html><title>Costi</title><body><h4>Elenco costi</h4>
            <table id="tab_costi" data-toggle="table" data-side-pagination="server"
              data-url="/panelbs4dev/costi.php?Azione=elenco_costi&get_data=1">
              <thead><tr><th data-field="Totale">Totale</th></tr></thead></table>
            </body></html>""",
        "/panelbs4dev/js/app.js": "$.ajax({url: '/panelbs4dev/lib/costi.php'});",
    }
    client = make_client()
    out = tmp_path / "capture"

    result = await discover(client, out, depth=1, delay=0)

    paths = [request.url.path for request in fake.requests]
    assert "/panelbs4dev/logout.php" not in paths
    assert "/panelbs4dev/lib/x.php" not in paths
    assert "/panelbs4dev/costi.php" in paths
    assert "/panelbs4dev/lib/costi.php" in result.endpoints
    assert "salva" in result.actions
    summary = json.loads((out / "summary.json").read_text())
    assert "https://cdn.example/jquery.js" in summary["external_scripts"]
    assert len(summary["pages"]) == 2

    table_url = "https://goprofit.test/panelbs4dev/costi.php?Azione=elenco_costi&get_data=1"
    table = summary["tables"][table_url]
    assert table["table_id"] == "tab_costi"
    assert table["columns"] == [{"field": "Totale", "title": "Totale"}]
    sample = [r for r in fake.requests if r.url.params.get("get_data") == "1"][0]
    assert sample.url.params["limit"] == "1"
    assert sample.headers["x-requested-with"] == "XMLHttpRequest"
