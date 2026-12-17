"""Exact booking rules that the server applies by itself (`rules.toml`).

Free text rules for the model stay in the Markdown memory files. This file is for rules
that a program can check, for example: "Gas bills with POD/PDR ...123 go to Utenze / Gas Sede 1".

    [[rule]]
    name = "Gas Sede 1"
    supplier = "Energia SpA"                  # part of the supplier name (optional)
    text = 'POD/PDR Rif\\. testo: \\w*123\\b'  # regex in the e-invoice text (optional)
    department = "Utenze"
    account = "Gas -> Gas Sede 1"

A rule without `text` applies to every invoice of the supplier. A rule sets the
department and account of all lines of the invoice (also lines that GoProfit AI filled
in). If rules with different accounts match, no rule is used and the invoice is marked
for a check.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote_plus

from . import html, invoices
from .client import GoProfitClient, GoProfitError, parse_json


@dataclass(frozen=True)
class Rule:
    name: str
    department: str
    account: str
    supplier: str | None = None
    text: re.Pattern[str] | None = None

    def for_supplier(self, supplier: str | None) -> bool:
        return self.supplier is None or self.supplier.lower() in (supplier or "").lower()

    def matches(self, supplier: str | None, text: str) -> bool:
        return self.for_supplier(supplier) and (self.text is None or bool(self.text.search(text)))


def load_rules(path: Path) -> list[Rule]:
    """Read the rules file. No file: no rules. A wrong file: error with the reason."""
    try:
        data = tomllib.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return []
    except (tomllib.TOMLDecodeError, OSError) as error:
        raise GoProfitError(f"The rules file {path} has an error: {error}") from error
    rules = []
    for index, item in enumerate(data.get("rule") or [], start=1):
        name = str(item.get("name") or f"rule {index}")
        if not item.get("department") or not item.get("account"):
            raise GoProfitError(f"Rule '{name}' in {path} needs department and account.")
        if not item.get("supplier") and not item.get("text"):
            raise GoProfitError(f"Rule '{name}' in {path} needs supplier or text.")
        try:
            pattern = re.compile(item["text"], re.IGNORECASE) if item.get("text") else None
        except re.error as error:
            raise GoProfitError(f"Rule '{name}' in {path}: wrong text pattern: {error}") from error
        rules.append(
            Rule(
                name=name,
                department=str(item["department"]),
                account=str(item["account"]),
                supplier=str(item["supplier"]) if item.get("supplier") else None,
                text=pattern,
            )
        )
    return rules


@dataclass
class RuleMatch:
    rule: Rule | None
    note: str | None = None  # why no rule was used, if rules matched


async def invoice_text(client: GoProfitClient, invoice_id: int) -> str:
    data = parse_json(await client.get(invoices.xml_url(invoice_id), ajax=True))
    raw = str(data.get("sRet") or "")
    return html.text(unquote_plus(raw) if "%3C" in raw[:2000] else raw)


async def match_invoice(
    client: GoProfitClient, rules: list[Rule], form: invoices.InvoiceForm
) -> RuleMatch:
    """The rule for this invoice. Reads the e-invoice only if a rule needs its text."""
    candidates = [rule for rule in rules if rule.for_supplier(form.supplier)]
    if not candidates:
        return RuleMatch(None)
    text = ""
    if any(rule.text for rule in candidates):
        text = await invoice_text(client, form.invoice_id)
    found = [rule for rule in candidates if rule.matches(form.supplier, text)]
    bookings = {(rule.department, rule.account) for rule in found}
    if len(bookings) > 1:
        names = ", ".join(rule.name for rule in found)
        return RuleMatch(None, f"More than one rule matches ({names}). Choose the account.")
    return RuleMatch(found[0] if found else None)


def describe(rules: list[Rule]) -> list[dict[str, Any]]:
    return [
        {
            "name": rule.name,
            "supplier": rule.supplier,
            "text": rule.text.pattern if rule.text else None,
            "department": rule.department,
            "account": rule.account,
        }
        for rule in rules
    ]
