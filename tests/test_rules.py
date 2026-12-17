"""Exact rules (rules.toml). Sample data only."""

from __future__ import annotations

from datetime import date

import pytest
from mcp import Client

from goprofit_mcp import rules
from goprofit_mcp.client import GoProfitError
from goprofit_mcp.server import create_server

from .test_invoices import INVOICE_ID, FakeInvoices

RULES = """
[[rule]]
name = "Gas sede (PDR ...555)"
supplier = "Fornitore Prova"
text = 'Spedito a: Via Mare'
department = "Utenze"
account = "Gas Sede 1"

[[rule]]
name = "Other supplier"
supplier = "Altro"
department = "Bar"
account = "Vino"
"""


def test_load_rules(tmp_path):
    assert rules.load_rules(tmp_path / "none.toml") == []
    path = tmp_path / "rules.toml"
    path.write_text(RULES, "utf-8")
    loaded = rules.load_rules(path)
    assert [r.name for r in loaded] == ["Gas sede (PDR ...555)", "Other supplier"]
    assert loaded[0].matches("FORNITORE PROVA S.r.l.", "... spedito a: via mare 1")
    assert not loaded[0].matches("Fornitore Prova", "Via Monte")
    assert loaded[1].matches("Altro srl", "")
    path.write_text('[[rule]]\nname = "x"\nsupplier = "a"\n', "utf-8")
    with pytest.raises(GoProfitError, match="needs department and account"):
        rules.load_rules(path)
    path.write_text('[[rule]]\ndepartment = "a"\naccount = "b"\ntext = "("\n', "utf-8")
    with pytest.raises(GoProfitError, match="wrong text pattern"):
        rules.load_rules(path)


@pytest.fixture
def server(make_client):
    return create_server(
        lambda: make_client(allow_write=True), today=lambda: date(2026, 12, 10), allow_write=True
    )


@pytest.mark.anyio
async def test_rule_sets_all_lines(server, fake, settings):
    settings.memory_path.mkdir(parents=True, exist_ok=True)
    (settings.memory_path / "rules.toml").write_text(RULES, "utf-8")
    pages = FakeInvoices(fake)
    async with Client(server) as client:
        review = await client.call_tool("goprofit_review_invoices", {})
        [invoice] = review.structured_content["invoices"]
        assert invoice["status"] == "ready"
        assert invoice["lines"] == [
            {
                "lines": "1-2",
                "description": "OLIO EXTRAVERGINE 5L (+1 more)",
                "net_amount": 60.75,
                "department": "Utenze",
                "account": "Gas Sede 1",
                "source": "rule",
                "why": "Gas sede (PDR ...555)",
            }
        ]
        known = await client.call_tool("goprofit_memory", {})
        assert known.structured_content["exact_rules"][1]["supplier"] == "Altro"
        result = await client.call_tool(
            "goprofit_import_invoice",
            {
                "invoice_id": INVOICE_ID,
                "use_proposals": True,
                "lines": [{"line": 1, "department": "Ristorante", "account": "Pulizia"}],
                "confirm": True,
            },
        )
    assert not result.is_error, result.content[0].text
    [sent] = pages.saves
    assert sent["s_id_conti_ripartizione_501_0"] == "1003"  # `lines` wins over the rule.
    assert sent["s_id_conti_ripartizione_502_0"] == "3001"  # The rule, also over AI lines.
    assert sent["s_id_reparti_ripartizione_502_0"] == "12"


@pytest.mark.anyio
async def test_two_rules_with_other_accounts_need_a_check(server, fake, settings):
    settings.memory_path.mkdir(parents=True, exist_ok=True)
    (settings.memory_path / "rules.toml").write_text(
        RULES.replace('supplier = "Altro"', 'supplier = "Fornitore"'), "utf-8"
    )
    FakeInvoices(fake)
    async with Client(server) as client:
        review = await client.call_tool("goprofit_review_invoices", {})
    [invoice] = review.structured_content["invoices"]
    assert invoice["status"] == "needs_choice"  # Line 2 has no account at all.
    assert "More than one rule" in invoice["rule_note"]
    assert invoice["lines"][0]["source"] == "GoProfit AI"
