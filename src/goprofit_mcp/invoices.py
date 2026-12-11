"""Import e-invoices from the Cassetto Fiscale with the classic GoProfit form.

The browser flow (see docs/API.md, "Invoice import"):

1. GET `check_aggiungi_movimenti_passivi_xml_cassetto&id_cassetto_scansionati=N`. GoProfit
   redirects to the classic form (`form_gestisci_movimenti_passivi_ac`). The form has all
   values filled in: document, payments, period, and one block per invoice line with the
   department and account that GoProfit AI chose. Opening the form changes nothing.
2. The user sets the department and account of the lines without a choice, or changes
   them. The page asks GoProfit for the accounts of a department (`getSelectConti`) and
   for the flags of an account (`getAttConto`).
3. CONFERMA sends the whole form (multipart) with `Azione=salvaform_...`.

We read the form like the browser (`html.serialize_form`), change only the fields that
the user changes, and fill in the fields that the page JavaScript computes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote_plus

from bs4 import Tag

from . import html
from .client import GoProfitClient, GoProfitError, parse_json
from .parse import amount

MOVEMENTS = "/gest/movimenti.php"
HELPERS = "/gest/funzionitrasversali.php"
FORM_ID = "formaddmovatt"
SAVE_ACTION = "salvaform_gestisci_movimenti_passivi_ac"
TITLE_PREFIX = "Gestione Movimento Passivo"
NO_CHOICE = "0"


def form_url(invoice_id: int) -> str:
    return (
        f"{MOVEMENTS}?Azione=check_aggiungi_movimenti_passivi_xml_cassetto"
        f"&id_cassetto_scansionati={invoice_id}"
    )


def edit_url(document_id: int) -> str:
    """Edit page of an existing cost document (same form, `id_movimenti` set)."""
    return f"{MOVEMENTS}?Azione=form_gestisci_movimenti_passivi_ac&id_movimenti={document_id}"


def xml_url(invoice_id: int) -> str:
    return f"{MOVEMENTS}?Azione=xml_modal&id_cassetto_scansionati={invoice_id}"


# ----------------------------------------------------------------------- model


@dataclass(frozen=True)
class Option:
    id: str
    name: str


@dataclass
class Split:
    """One part of an invoice line: department, account and percent."""

    key: str  # "<line id>_<n>", the suffix of the field names
    choice: str  # "ai" or "man"
    department: Option | None
    account: Option | None
    percent: float | None
    department_options: list[Option]
    account_options: list[Option]
    ai_account_ids: list[str]
    ai_department_ids: list[str]
    cost_revenue: str = "C"
    bac: str = "A"


@dataclass
class Line:
    number: int  # 1, 2, ... in the order of the form
    line_id: str
    description: str
    detail: str | None
    net_amount: float | None
    splits: list[Split]


@dataclass
class InvoiceForm:
    invoice_id: int
    supplier: str | None
    supplier_id: str
    structure_id: str
    fields: dict[str, str]
    lines: list[Line]
    departments: list[Option]
    years: list[int]
    order: list[str] = field(default_factory=list)  # field names in page order
    labels: dict[str, dict[str, str]] = field(default_factory=dict)  # select name -> id -> text

    def line(self, number: int) -> Line:
        for line in self.lines:
            if line.number == number:
                return line
        raise GoProfitError(
            f"Invoice {self.invoice_id} has no line {number}. Lines: 1 to {len(self.lines)}."
        )

    def document(self) -> dict[str, Any]:
        f = self.fields
        return {
            "date": f.get("DataDocumento") or None,
            "number": f.get("NumeroDocumento") or None,
            "net_amount": amount(f.get("Prezzo")),
            "vat": amount(f.get("ImpostaImportoDocumento")),
            "total": amount(f.get("TotaleImportoPagamento")),
        }

    def period(self) -> dict[str, Any]:
        return period_of(self.fields)

    def payments(self) -> list[dict[str, Any]]:
        result = []
        index = 0
        while f"DataPagamento_{index}" in self.fields:
            due = self.fields.get(f"DataPagamento_{index}")
            if due:
                method = self.fields.get(f"ModalitaPagamento_{index}", NO_CHOICE)
                iban = self.fields.get(f"IBAN_{index}", NO_CHOICE)
                result.append(
                    {
                        "due_date": due,
                        "amount": amount(self.fields.get(f"ImportoPagamento_{index}")),
                        "method": self.labels.get(f"ModalitaPagamento_{index}", {}).get(method)
                        if method != NO_CHOICE
                        else None,
                        "iban": iban if iban != NO_CHOICE else None,
                    }
                )
            index += 1
        return result


def period_of(fields: dict[str, str]) -> dict[str, Any]:
    month = int(fields.get("MeseDa") or 0)
    year = int(fields.get("AnnoDa") or 0)
    return {
        "unit": {"M": "months", "Y": "years", "D": "dates"}.get(fields.get("TipoPeriodo", "")),
        "start": f"{year:04d}-{month:02d}" if month and year else None,
        "from_middle": fields.get("MetaDa") == "15",
        "length": amount(fields.get("ValorePeriodo")),
    }


# --------------------------------------------------------------------- parsing


def _options(select: Tag | None) -> list[Option]:
    if select is None:
        return []
    result = []
    for option in select.find_all("option"):
        value = html.option_value(option)
        if value in ("", NO_CHOICE) or option.has_attr("disabled"):
            continue
        result.append(Option(value, " ".join(option.get_text(" ").split())))
    return result


def _ids(value: Any) -> list[str]:
    return [part for part in str(value or "").replace("%2C", ",").split(",") if part.strip()]


def _selected(options: list[Option], value: str | None) -> Option | None:
    if not value or value == NO_CHOICE:
        return None
    for option in options:
        if option.id == value:
            return option
    return Option(value, value)


def _description(block: Tag) -> tuple[str, str | None]:
    small = block.find("small")
    column = small.find_parent("div", class_="col") if small else None
    description = ""
    if column is not None:
        for piece in column.find_all(string=True, recursive=False):
            if piece.strip():
                description = " ".join(piece.split())
                break
    detail = " ".join(small.get_text(" ").split()) if small else None
    return description, detail


def parse_form(page: str, invoice_id: int, *, existing: bool = False) -> InvoiceForm:
    """Read the classic import form. Error if the page is not the form.

    existing=True reads the edit page of a saved cost document (for the line history).
    """
    doc = html.soup(page)
    form = doc.find("form", id=FORM_ID)
    if form is None or form.find("input", attrs={"name": "Azione", "value": SAVE_ACTION}) is None:
        raise GoProfitError(
            f"GoProfit did not open the import form for invoice {invoice_id}. "
            "It can be already imported or deleted. Check goprofit_list_invoices_to_review."
        )
    fields = dict(html.serialize_form(form))
    if not existing and fields.get("id_movimenti") not in ("", "0", None):
        raise GoProfitError(
            f"The form of invoice {invoice_id} edits the existing cost document "
            f"{fields['id_movimenti']}. This tool only imports new invoices."
        )

    labels = {
        select["name"]: {option.id: option.name for option in _options(select)}
        for select in form.find_all("select")
        if select.get("name")
    }

    supplier = None
    for heading in doc.find_all(["h1", "h2", "h3", "h4", "h5"]):
        title = " ".join(" ".join(heading.find_all(string=True, recursive=False)).split())
        if title.startswith(TITLE_PREFIX):
            supplier = title.removeprefix(TITLE_PREFIX).strip(" -") or None
            break

    lines = []
    for number, block in enumerate(form.select(".fattura_riga_div"), start=1):
        line_id = block.get("data-id_fatture_righe", "")
        description, detail = _description(block)
        splits = []
        prefix = f"s_id_conti_ripartizione_{line_id}_"
        for account_select in block.find_all("select", attrs={"name": re.compile(prefix)}):
            key = account_select["name"].removeprefix("s_id_conti_ripartizione_")
            ai_select = block.find("select", attrs={"name": f"s_AI_{key}"})
            department_name = f"s_id_reparti_ripartizione_{key}"
            department_select = block.find("select", attrs={"name": department_name})
            department_options = _options(department_select)
            account_options = _options(account_select)
            source = department_select or ai_select
            splits.append(
                Split(
                    key=key,
                    choice=fields.get(f"s_AI_{key}", "man"),
                    department=_selected(department_options, fields.get(department_name)),
                    account=_selected(account_options, fields.get(account_select["name"])),
                    percent=amount(fields.get(f"s_Percentuale_ripartizione_{key}")),
                    department_options=department_options,
                    account_options=account_options,
                    ai_account_ids=_ids(ai_select.get("data-id_conti_filter") if ai_select else ""),
                    ai_department_ids=_ids(
                        ai_select.get("data-id_reparti_filter") if ai_select else ""
                    ),
                    cost_revenue=(source.get("data-costoricavo") if source else None) or "C",
                    bac=(source.get("data-bac") if source else None) or "A",
                )
            )
        lines.append(
            Line(
                number=number,
                line_id=line_id,
                description=description,
                detail=detail,
                net_amount=amount(fields.get(f"Totale_{line_id}")),
                splits=splits,
            )
        )

    departments = _options(form.find("select", attrs={"name": "id_reparti_ripartizione_0"}))
    if not departments:  # Fallback: the departments of the lines.
        seen: dict[str, Option] = {}
        for line in lines:
            for split in line.splits:
                for option in split.department_options:
                    seen.setdefault(option.id, option)
        departments = list(seen.values())

    structure_id = fields.get("id_strutture_ripartizione_0", "")
    if not structure_id:
        for name, value in fields.items():
            if name.startswith("s_id_strutture_ripartizione_"):
                structure_id = value
                break

    years = sorted(int(year) for year in labels.get("AnnoDa", {}) if year.isdigit())
    return InvoiceForm(
        invoice_id=invoice_id,
        supplier=supplier,
        supplier_id=fields.get("id_fornitori", ""),
        structure_id=structure_id,
        fields=fields,
        lines=lines,
        departments=departments,
        years=years,
        order=html.field_names(form),
        labels=labels,
    )


def _cells(row: Tag) -> list[str]:
    return [" ".join(cell.get_text(" ").split()) for cell in row.find_all(["td", "th"])]


LINE_COLUMNS = {
    "Cod. articolo": "code",
    "Descrizione": "description",
    "Quantità": "quantity",
    "Prezzo unitario": "unit_price",
    "UM": "unit",
    "Sconto o magg.": "discount",
    "%IVA": "vat_percent",
    "Prezzo totale": "total",
}
NUMBER_COLUMNS = {"quantity", "unit_price", "vat_percent", "total"}


def parse_xml_view(data: dict[str, Any]) -> dict[str, Any]:
    """Read the e-invoice view (`xml_modal`): lines, notes and the other data tables.

    `notes` are description rows without an amount (orders, delivery notes, delivery
    place). `details` has one entry per data row of the other tables: header -> value.
    """
    raw = str(data.get("sRet") or "")
    page = unquote_plus(raw) if "%3C" in raw[:2000] else raw
    doc = html.soup(page)
    lines: list[dict[str, Any]] = []
    notes: list[str] = []
    details: list[dict[str, str]] = []
    for table in doc.select("table.tbFoglio"):
        rows = table.find_all("tr")
        if not rows:
            continue
        header = _cells(rows[0])
        if "Descrizione" in header and any(h.startswith("Quantit") for h in header):
            for row in rows[1:]:
                values = dict(zip(header, _cells(row), strict=False))
                item: dict[str, Any] = {}
                for column, key in LINE_COLUMNS.items():
                    value = values.get(column) or ""
                    if key == "code":
                        value = value.split("(")[0].strip()
                    if not value:
                        continue
                    item[key] = amount(value) if key in NUMBER_COLUMNS else value
                if item.get("total") is None and item.get("quantity") is None:
                    if item.get("description") and not set(item["description"]) <= set("-_= "):
                        notes.append(item["description"])
                    continue
                lines.append(item)
            continue
        names: list[str] = []
        for row in rows:
            if row.find("th"):
                names = _cells(row)
                continue
            values = {
                name: value
                for name, value in zip(names, _cells(row), strict=False)
                if name and value
            }
            if values:
                details.append(values)
    return {"file": data.get("sTitle"), "lines": lines, "notes": notes, "details": details}


# --------------------------------------------------------------------- choices


def normalize(name: str) -> str:
    result = " ".join(name.replace("→", "->").lower().split())
    return re.sub(r"\s*->\s*", " -> ", result)


def find_option(options: list[Option], wanted: str, what: str) -> Option:
    """Find by id, by full name, or by the last part of 'Group -> Account'."""
    wanted_norm = normalize(wanted)
    for option in options:
        if option.id == wanted.strip() or normalize(option.name) == wanted_norm:
            return option
    leaf = [o for o in options if normalize(o.name).split(" -> ")[-1] == wanted_norm]
    if len(leaf) == 1:
        return leaf[0]
    names = ", ".join(sorted({o.name for o in options})) or "none"
    if len(leaf) > 1:
        raise GoProfitError(
            f"More than one {what} is called '{wanted}'. Use the full name: {names}"
        )
    raise GoProfitError(f"No {what} '{wanted}'. Choices: {names}")


@dataclass
class LineChoice:
    line: int
    department: str
    account: str


def js_number(value: float) -> str:
    """Like String(number) in JavaScript for an amount with two decimals."""
    text = f"{round(value, 2):.2f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def split_values(total: float, splits: list[tuple[str, float]]) -> dict[str, str] | None:
    """Amounts of the parts of a line, like sRicalcolaRipartizioniPerCentiDiCosto.

    `splits`: (key, percent) of the parts that have an account. None if the percents do
    not add up to 100 (the page then leaves the amounts empty).
    """
    if not splits or round(sum(p for _, p in splits), 6) != 100:
        return None
    result: dict[str, float] = {}
    done = 0.0
    for key, percent in splits:
        part = round(total / 100 * percent, 2)
        if total >= 0 and done + part > total or total < 0 and done + part < total:
            part = round(total - done, 2)
        done = round(done + part, 2)
        result[key] = part
    last = splits[-1][0]
    if done != total:
        result[last] = round(result[last] + total - done, 2)
    return {key: js_number(value) for key, value in result.items()}


# --------------------------------------------------------------------- requests


async def open_form(client: GoProfitClient, invoice_id: int) -> InvoiceForm:
    response = await client.get(form_url(invoice_id))
    return parse_form(response.text, invoice_id)


async def open_xml(client: GoProfitClient, invoice_id: int) -> dict[str, Any]:
    data = parse_json(await client.get(xml_url(invoice_id), ajax=True))
    if not data.get("success"):
        raise GoProfitError(f"GoProfit did not show the e-invoice {invoice_id}.")
    return parse_xml_view(data)


async def department_accounts(
    client: GoProfitClient, form: InvoiceForm, line: Line, department: Option
) -> list[Option]:
    """All accounts of a department, like the page after a department change (manual)."""
    split = line.splits[0]
    return await select_accounts(
        client,
        department,
        key=split.key,
        line_id=line.line_id,
        structure_id=form.structure_id,
        supplier_id=form.supplier_id,
        cost_revenue=split.cost_revenue,
        bac=split.bac,
    )


async def select_accounts(
    client: GoProfitClient,
    department: Option,
    *,
    key: str,
    line_id: str,
    structure_id: str,
    supplier_id: str,
    cost_revenue: str = "C",
    bac: str = "A",
) -> list[Option]:
    """All accounts of a department (getSelectConti). Changes nothing."""
    name = f"s_id_conti_ripartizione_{key}"
    response = await client.request(
        "POST",
        HELPERS,
        ajax=True,
        data={
            "Azione": "getSelectConti",
            "id_reparti": department.id,
            "CostoRicavo": cost_revenue,
            "bac": bac,
            "id_strutture": structure_id,
            "name": name,
            "id": name,
            "chiave": key,
            "id_fatture_righe": line_id,
            "id_conti_filter": "",
            "id_fornitori": supplier_id,
        },
    )
    data = parse_json(response)
    if not data.get("success"):
        raise GoProfitError(f"GoProfit did not send the accounts of '{department.name}'.")
    select_html = str(data.get("SelectConti") or "")
    if "%3C" in select_html:
        select_html = unquote_plus(select_html)
    return _options(html.soup(select_html).find("select"))


async def account_flags(client: GoProfitClient, account_id: str, line_id: str) -> dict[str, str]:
    """Fixed cost and closing period flags of an account (getAttConto), as form values."""
    response = await client.get(
        HELPERS,
        ajax=True,
        params={"Azione": "getAttConto", "id_conti": account_id, "id_fatture_righe": line_id},
    )
    account = parse_json(response).get("aConto") or {}
    return {
        "CostiFissi": "1" if str(account.get("CostiFissi")) == "1" else "0",
        "RipartisciSuChiusura": "1" if str(account.get("RipartisciSuChiusura")) == "1" else "0",
    }


@dataclass
class Prepared:
    form: InvoiceForm
    fields: dict[str, str]
    lines: list[dict[str, Any]]
    changes: list[dict[str, str | None]]  # every changed field
    problems: list[str]

    @property
    def document_changes(self) -> list[dict[str, str | None]]:
        """Changed fields that are not line fields (the lines show their own changes)."""
        return [c for c in self.changes if not str(c["field"]).startswith("s_")]


async def prepare_import(
    client: GoProfitClient,
    invoice_id: int,
    choices: list[LineChoice],
    period_start: tuple[int, int] | None = None,
    period_months: int | None = None,
    other_lines: tuple[str, str] | None = None,
    proposals: dict[int, LineChoice] | None = None,
    default_months: float | None = None,
    form: InvoiceForm | None = None,
) -> Prepared:
    """Open the form and apply the choices. Sends nothing that changes data.

    `other_lines` (department, account) is used for each line that is not in `choices`.
    `proposals` (by line number) are used for lines without a choice and without an
    account in GoProfit. `default_months` is used if the period has no length.
    """
    if form is None:
        form = await open_form(client, invoice_id)
    fields = dict(form.fields)
    changed_lines: set[int] = set()
    accounts_cache: dict[str, list[Option]] = {}
    flags_cache: dict[str, dict[str, str]] = {}

    seen: set[int] = set()
    for choice in choices:
        if choice.line in seen:
            raise GoProfitError(f"Line {choice.line} is given more than one time.")
        seen.add(choice.line)
    if other_lines is not None:
        choices = choices + [
            LineChoice(line.number, other_lines[0], other_lines[1])
            for line in form.lines
            if line.number not in seen
        ]
    elif proposals:
        choices = choices + [
            proposals[line.number]
            for line in form.lines
            if line.number not in seen
            and line.number in proposals
            and not any(split.account for split in line.splits)
        ]
    for choice in choices:
        line = form.line(choice.line)
        if len(line.splits) != 1:
            raise GoProfitError(
                f"Line {line.number} is split in {len(line.splits)} parts. "
                "Do this invoice in the browser."
            )
        split = line.splits[0]
        department = find_option(form.departments, choice.department, "department")
        if department.id not in accounts_cache:
            accounts_cache[department.id] = await department_accounts(
                client, form, line, department
            )
        account = find_option(
            accounts_cache[department.id], choice.account, f"account in '{department.name}'"
        )
        key = split.key
        same = (
            split.department is not None
            and split.account is not None
            and split.department.id == department.id
            and split.account.id == account.id
        )
        if not same:
            if account.id not in flags_cache:
                flags_cache[account.id] = await account_flags(client, account.id, line.line_id)
            flags = flags_cache[account.id]
            fields[f"s_id_reparti_ripartizione_{key}"] = department.id
            fields[f"s_id_conti_ripartizione_{key}"] = account.id
            fields[f"s_CostiFissi_{key}"] = flags["CostiFissi"]
            fields[f"s_RipartisciSuChiusura_{key}"] = flags["RipartisciSuChiusura"]
            keep_ai = split.choice == "ai" and account.id in split.ai_account_ids
            fields[f"s_AI_{key}"] = "ai" if keep_ai else "man"
            changed_lines.add(line.number)
        fields[f"s_UsaPercentuale_ripartizione_{key}"] = "1"
        fields[f"s_Percentuale_ripartizione_{key}"] = "100.00"
        split.department, split.account, split.percent = department, account, 100.0

    if period_start is not None:
        year, month = period_start
        if form.years and year not in form.years:
            raise GoProfitError(f"Year {year} is not in the form. Years: {form.years}.")
        fields["MeseDa"] = str(month)
        fields["AnnoDa"] = str(year)
    if period_months is not None:
        fields["ValorePeriodo"] = f"{float(period_months)}"
    elif default_months and not (amount(fields.get("ValorePeriodo")) or 0) > 0:
        fields["ValorePeriodo"] = f"{float(default_months)}"

    problems: list[str] = []
    if not (amount(fields.get("ValorePeriodo")) or 0) > 0:
        problems.append("The period has no number of months. Give period_months.")
    if fields.get("MeseDa", NO_CHOICE) == NO_CHOICE or fields.get("AnnoDa", NO_CHOICE) == NO_CHOICE:
        problems.append("The period has no start month. Give period_start.")
    lines: list[dict[str, Any]] = []
    for line in form.lines:
        parts = [
            (split.key, split.percent or 0.0)
            for split in line.splits
            if fields.get(f"s_id_conti_ripartizione_{split.key}", NO_CHOICE) != NO_CHOICE
            and fields.get(f"s_UsaPercentuale_ripartizione_{split.key}") == "1"
        ]
        values = split_values(line.net_amount or 0.0, parts)
        if values is None:
            problems.append(
                f"Line {line.number} ({line.description}) has no department and account. "
                "Give them in `lines`."
                if not parts
                else f"Line {line.number} ({line.description}): the percents are not 100."
            )
        else:
            for key, value in values.items():
                fields[f"s_Valore_ripartizione_{key}"] = value
        lines.append(_line_summary(line, fields, changed=line.number in changed_lines))

    if form.fields.get("Azione") != SAVE_ACTION:
        problems.append("The form has an unknown action. Do not send it.")

    changes = [
        {"field": name, "from": form.fields.get(name), "to": value}
        for name, value in fields.items()
        if form.fields.get(name) != value
    ]
    position = {name: index for index, name in enumerate(form.order)}
    ordered = dict(sorted(fields.items(), key=lambda item: position.get(item[0], len(position))))
    return Prepared(form=form, fields=ordered, lines=lines, changes=changes, problems=problems)


def _line_summary(line: Line, fields: dict[str, str], *, changed: bool) -> dict[str, Any]:
    split = line.splits[0] if line.splits else None
    parts = len(line.splits)
    summary: dict[str, Any] = {
        "line": line.number,
        "description": line.description,
        "detail": line.detail,
        "net_amount": line.net_amount,
    }
    if split is not None:
        has_account = fields.get(f"s_id_conti_ripartizione_{split.key}", NO_CHOICE) != NO_CHOICE
        summary |= {
            "department": split.department.name if split.department and has_account else None,
            "account": split.account.name if split.account and has_account else None,
            "source": "set now" if changed else ("prefilled" if has_account else None),
        }
    if parts > 1:
        summary["parts"] = parts
    return summary


def describe_form(form: InvoiceForm) -> dict[str, Any]:
    """Short view of the form for the model."""
    lines = []
    for line in form.lines:
        summary = _line_summary(line, form.fields, changed=False)
        split = line.splits[0] if line.splits else None
        if split is not None:
            names = {d.id: d.name for d in form.departments}
            suggested = [names[i] for i in split.ai_department_ids if i in names]
            if suggested:
                summary["ai_departments"] = suggested
            summary["needs_choice"] = summary.get("account") is None
        lines.append(summary)
    missing = [
        f"Line {line['line']} has no department and account."
        for line in lines
        if line.get("needs_choice")
    ]
    period = form.period()
    if not (period["length"] or 0) > 0:
        missing.append("The period has no number of months.")
    if not period["start"]:
        missing.append("The period has no start month.")
    return {
        "invoice_id": form.invoice_id,
        "supplier": form.supplier,
        "missing": missing,
        "document": form.document(),
        "period": period,
        "payments": form.payments(),
        "lines": lines,
        "departments": [d.name for d in form.departments],
    }


def save_error(data: dict[str, Any]) -> str:
    """Message of a `success: false` reply of the form."""
    messages = [html.text(str(value)) for value in (data.get("fields") or {}).values()]
    for key in ("messaggio_errore", "return_string", "message"):
        if data.get(key):
            messages.append(html.text(str(data[key])))
    return "; ".join(m for m in messages if m) or "no reason given"
