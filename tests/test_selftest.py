from __future__ import annotations

from datetime import date

import pytest

from goprofit_mcp.selftest import run_selftest

from .conftest import FakeGoProfit, serve_lists
from .fixtures import cost_row
from .test_reports import FakeReports

pytestmark = pytest.mark.anyio


async def test_selftest_passes(make_client, fake: FakeGoProfit):
    fake.two_factor = False
    FakeReports(fake)
    serve_lists(fake, {"elenco_movimenti_passivi": [cost_row(1)]})
    client = make_client()
    await client.start_login()

    results = await run_selftest(client, date(2026, 3, 10))
    failed = [(r.name, r.detail) for r in results if not r.ok]
    assert failed == []
    names = [r.name for r in results]
    assert names[:3] == ["session", "report options", "report outlets"]
    assert "list costs" in names and "list invoices_to_review" in names


async def test_selftest_reports_broken_fields(make_client, fake: FakeGoProfit):
    fake.two_factor = False
    FakeReports(fake)
    serve_lists(fake, {"elenco_movimenti_passivi": [{"RagioneSociale": "x"}]})  # No date, id.
    client = make_client()
    await client.start_login()

    results = {r.name: r for r in await run_selftest(client, date(2026, 3, 10))}
    assert not results["list costs"].ok
    assert "fields not read" in results["list costs"].detail


async def test_selftest_needs_a_session(make_client, fake: FakeGoProfit):
    results = await run_selftest(make_client(), date(2026, 3, 10))
    assert [(r.name, r.ok) for r in results] == [("session", False)]
    assert fake.login_posts == []  # Never starts a login.
