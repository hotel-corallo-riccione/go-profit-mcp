"""Manual cost documents (Movimento Passivo - Manuale), for example monthly payroll.

The browser flow (see docs/API.md, "Manual cost document"):

1. `formaggiungi_movimenti_passivi_manuale`: choose the supplier. CONFERMA posts
   `Azione=check_aggiungi_movimenti_passivi` and opens `formscegli_movimenti_passivi`.
2. "Inserisci le Singole Righe del Movimento" -> `formrighe_movimenti_passivi`: lines
   with a description and an amount. CONFERMA posts `Azione=righe_movimenti_passivi`.
   GoProfit makes a draft (`id_fatture`) with the lines and opens the classic form.
3. The classic form (`form_gestisci_movimenti_passivi_ac&id_fatture=F&id_fornitori=S`):
   date, period, department and account of each line. CONFERMA posts
   `Azione=salvaform_gestisci_movimenti_passivi_ac`. Only now the cost document exists.

This module makes documents with one line. The line can have more than one part
(department and account): parts with a fixed amount, and one part that gets the rest.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from urllib.parse import parse_qs, unquote, unquote_plus, urlsplit

from . import html, invoices, tables
from .client import GoProfitClient, GoProfitError, parse_json
from .invoices import NO_CHOICE, InvoiceForm, Option, find_option, js_number
from .parse import amount

MOVEMENTS = invoices.MOVEMENTS
HELPERS = invoices.HELPERS
CHECK_ACTION = "check_aggiungi_movimenti_passivi"
LINES_ACTION = "righe_movimenti_passivi"
LINES_FORM_ID = "formadddoc"


def lines_url(supplier_id: int) -> str:
    return f"{MOVEMENTS}?Azione=formrighe_movimenti_passivi&id_fornitori={supplier_id}"


def draft_url(draft_id: int, supplier_id: int) -> str:
    return (
        f"{MOVEMENTS}?Azione=form_gestisci_movimenti_passivi_ac"
        f"&id_fatture={draft_id}&id_fornitori={supplier_id}"
    )


# ----------------------------------------------------------------------- model


@dataclass(frozen=True)
class PartRequest:
    department: str
    account: str
    amount: float | None = None  # None: this part gets the rest


@dataclass
class ManualRequest:
    supplier: str
    description: str
    amount: float
    document_date: date
    period_start: tuple[int, int]  # (year, month)
    period_months: float = 1.0
    parts: list[PartRequest] = field(default_factory=list)


@dataclass(frozen=True)
class Supplier:
    id: int
    name: str
    cost_type: str | None


@dataclass
class ResolvedPart:
    department: Option
    account: Option
    amount: float  # the amount of this part
    fixed: bool  # True: fixed amount. False: the rest (100 % of what is left)


def check_request(request: ManualRequest) -> list[str]:
    """Problems of the request that do not need GoProfit."""
    problems: list[str] = []
    if not request.description.strip():
        problems.append("The description is empty.")
    if round(request.amount, 2) <= 0:
        problems.append("The amount must be more than 0.")
    if request.period_months <= 0:
        problems.append("period_months must be more than 0.")
    parts = request.parts
    if len(parts) > 2:
        problems.append("At most two parts are supported. Do this document in the browser.")
    if len(parts) > 1:
        rest = [p for p in parts if p.amount is None]
        if len(rest) != 1:
            problems.append(
                "With more than one part, exactly one part has no amount. It gets the rest."
            )
        fixed = round(sum(p.amount or 0 for p in parts), 2)
        if any(p.amount is not None and round(p.amount, 2) <= 0 for p in parts):
            problems.append("Each part amount must be more than 0.")
        elif fixed >= round(request.amount, 2):
            problems.append(
                f"The fixed parts ({fixed:.2f}) must be less than the amount "
                f"({request.amount:.2f})."
            )
    elif (
        len(parts) == 1
        and parts[0].amount is not None
        and round(parts[0].amount, 2) != round(request.amount, 2)
    ):
        problems.append("With one part, its amount must be the document amount.")
    return problems


def part_amounts(total: float, fixed: list[float]) -> float:
    """Amount of the part that gets the rest, like sRicalcolaRipartizioniPerCentiDiCosto."""
    return round(total - sum(fixed), 2)


# --------------------------------------------------------------------- lookups


async def find_supplier(client: GoProfitClient, name: str) -> Supplier:
    """The supplier with this name (no case). A part of the name is enough if unique."""
    page = await tables.fetch(client, tables.SUPPLIERS, search=name.strip(), limit=50)
    rows = [row for row in page.rows if row.get("id") and row.get("name")]
    wanted = invoices.normalize(name)
    exact = [row for row in rows if invoices.normalize(row["name"]) == wanted]
    partial = [row for row in rows if wanted in invoices.normalize(row["name"])]
    found = exact or partial
    if len(found) == 1:
        row = found[0]
        return Supplier(int(row["id"]), row["name"], row.get("cost_type"))
    names = ", ".join(sorted(row["name"] for row in found or rows)) or "none"
    if len(found) > 1:
        raise GoProfitError(f"More than one supplier matches '{name}': {names}")
    raise GoProfitError(f"No supplier '{name}'. Similar: {names}")


def _select_html(value: Any) -> str:
    text = str(value or "")
    return unquote_plus(text) if "%3C" in text else text


async def departments(
    client: GoProfitClient,
    supplier_id: int | str,
    *,
    bac: str,
    structure_id: str = "",
    line_id: str = "0",
    key: str = "0_0",
) -> tuple[str, list[Option]]:
    """Structure id and all departments (getSelectRepartiMovimenti, SceltaAI=man).

    Changes nothing. Without a structure id GoProfit sends the default structure: then
    ask again with it.
    """

    async def ask(structure: str) -> dict[str, Any]:
        name = f"s_id_reparti_ripartizione{key}"
        response = await client.request(
            "POST",
            HELPERS,
            ajax=True,
            data={
                "Azione": "getSelectRepartiMovimenti",
                "SceltaAI": "man",
                "CostoRicavo": "C",
                "bac": bac,
                "id_strutture": structure,
                "name": name,
                "id": name,
                "chiave": key,
                "id_fatture_righe": line_id,
                "id_conti_filter": "0",
                "id_reparti_filter": "0",
                "id_strutture_filter": "0",
                "id_fornitori": str(supplier_id),
            },
        )
        data = parse_json(response)
        if not data.get("success") or str(data.get("success")).lower() == "false":
            raise GoProfitError("GoProfit did not send the departments.")
        return data

    data = await ask(structure_id)
    if not structure_id:
        fields = html.serialize_form(
            html.soup(f"<form>{_select_html(data.get('SelectStrutture'))}</form>").find("form")
        )
        structure_id = next((value for _, value in fields if value not in ("", "0")), "")
        if not structure_id:
            raise GoProfitError("GoProfit did not send the property (struttura).")
        data = await ask(structure_id)
    select = html.soup(_select_html(data.get("SelectReparti"))).find("select")
    return structure_id, invoices._options(select)


async def resolve_parts(
    client: GoProfitClient,
    request: ManualRequest,
    *,
    supplier_id: int | str,
    bac: str,
    structure_id: str = "",
    line_id: str = "0",
    key: str = "0_0",
) -> tuple[str, list[ResolvedPart]]:
    """Find the department and account of each part by name. Changes nothing.

    The part that gets the rest comes first, like documents made in the browser.
    """
    structure_id, options = await departments(
        client, supplier_id, bac=bac, structure_id=structure_id, line_id=line_id, key=key
    )
    accounts: dict[str, list[Option]] = {}
    fixed = [p.amount for p in request.parts if p.amount is not None and len(request.parts) > 1]
    rest = part_amounts(request.amount, [float(a) for a in fixed])
    resolved: list[ResolvedPart] = []
    for part in request.parts:
        department = find_option(options, part.department, "department")
        if department.id not in accounts:
            accounts[department.id] = await invoices.select_accounts(
                client,
                department,
                key=key,
                line_id=line_id,
                structure_id=structure_id,
                supplier_id=str(supplier_id),
                bac=bac,
            )
        account = find_option(
            accounts[department.id], part.account, f"account in '{department.name}'"
        )
        is_fixed = part.amount is not None and len(request.parts) > 1
        resolved.append(
            ResolvedPart(department, account, round(part.amount, 2) if is_fixed else rest, is_fixed)
        )
    resolved.sort(key=lambda part: part.fixed)
    return structure_id, resolved


async def existing_documents(
    client: GoProfitClient, supplier: Supplier, period_start: tuple[int, int]
) -> list[dict[str, Any]]:
    """Cost documents of the supplier that start in the same month."""
    year, month = period_start
    first = date(year, month, 1)
    last = date(year + month // 12, month % 12 + 1, 1)
    page = await tables.fetch(
        client,
        tables.COSTS,
        filters={"RagioneSociale": supplier.name},
        params={"DataRipartizioneDa": first.isoformat(), "DataRipartizioneA": last.isoformat()},
        limit=50,
    )
    start = f"{year:04d}-{month:02d}"
    return [
        row
        for row in page.rows
        if row.get("supplier") == supplier.name and row.get("period_start") == start
    ]


async def previous_document(client: GoProfitClient, supplier: Supplier) -> dict[str, Any] | None:
    """The newest cost document of the supplier: date, period, lines and parts. Reads only."""
    page = await tables.fetch(
        client,
        tables.COSTS,
        filters={"RagioneSociale": supplier.name},
        sort=tables.COSTS.default_sort,
        descending=True,
        limit=10,
    )
    rows = [row for row in page.rows if row.get("supplier") == supplier.name and row.get("id")]
    if not rows:
        return None
    row = rows[0]
    response = await client.get(invoices.edit_url(int(row["id"])))
    form = invoices.parse_form(response.text, int(row["id"]), existing=True)
    lines = []
    for line in form.lines:
        parts = []
        for split in line.splits:
            if split.department is None or split.account is None:
                continue
            fixed = form.fields.get(f"s_UsaPercentuale_ripartizione_{split.key}") != "1"
            parts.append(
                {
                    "department": split.department.name,
                    "account": split.account.name,
                    "amount": amount(form.fields.get(f"s_Valore_ripartizione_{split.key}")),
                    "kind": "fixed" if fixed else "rest",
                }
            )
        lines.append({"description": line.description, "amount": line.net_amount, "parts": parts})
    return {
        "id": row["id"],
        "document_date": row.get("document_date"),
        "period": row.get("period"),
        "net_amount": row.get("net_amount"),
        "lines": lines,
    }


# --------------------------------------------------------------------- the form


async def open_lines_form(client: GoProfitClient, supplier_id: int) -> dict[str, str]:
    """The fields of the lines page (step 2). GET, changes nothing."""
    response = await client.get(lines_url(supplier_id))
    form = html.soup(response.text).find("form", id=LINES_FORM_ID)
    if form is None:
        raise GoProfitError(f"GoProfit did not open the lines page for supplier {supplier_id}.")
    fields = dict(html.serialize_form(form))
    if fields.get("Azione") != LINES_ACTION or fields.get("id_fornitori") != str(supplier_id):
        raise GoProfitError("The lines page has unknown fields. Do not send it.")
    return fields


def line_fields(page_fields: dict[str, str], description: str, amount: float) -> dict[str, str]:
    """The fields of the lines page with one line."""
    fields = dict(page_fields)
    fields["Descrizione_0"] = description.strip()
    fields["Totale_0"] = f"{amount:.2f}"
    return fields


def bac_of(cost_type: str | None) -> str:
    """`bac` of the department and account helpers: `L` for labour, else `A`."""
    return "L" if cost_type == "L" else "A"


def draft_id_of(url_location: str) -> int:
    query = parse_qs(urlsplit(unquote(url_location)).query)
    value = (query.get("id_fatture") or [""])[0]
    if not value.isdigit() or int(value) <= 0:
        raise GoProfitError(f"GoProfit did not open a draft: {unquote(url_location)}")
    return int(value)


async def open_draft(
    client: GoProfitClient, draft_id: int, supplier_id: int
) -> tuple[InvoiceForm, str]:
    """The classic form of a draft, and the page. GET, changes nothing."""
    response = await client.get(draft_url(draft_id, supplier_id))
    form = invoices.parse_form(response.text, draft_id)
    if form.supplier_id != str(supplier_id) or form.fields.get("id_fatture") != str(draft_id):
        raise GoProfitError(f"Draft {draft_id} is not a draft of supplier {supplier_id}.")
    return form, response.text


async def new_part_fields(
    client: GoProfitClient, form: InvoiceForm, line: invoices.Line, page: str | None = None
) -> tuple[str, list[tuple[str, str]]]:
    """Fields of one more part of a line (getHTMLRowRipartizioniSingoliArticoli).

    The key comes from the add button of the line (`data-nuova-chiave`), like the page.
    Changes nothing: GoProfit only sends the HTML of the new part.
    """
    key_number = "1"
    if page is not None:
        container = html.soup(page).find(
            "button", attrs={"data-id_fatture_righe": line.line_id, "data-nuova-chiave": True}
        )
        if container is not None:
            key_number = str(container["data-nuova-chiave"])
    first = line.splits[0]
    response = await client.request(
        "POST",
        HELPERS,
        ajax=True,
        data={
            "Azione": "getHTMLRowRipartizioniSingoliArticoli",
            "Chiave": key_number,
            "id_fatture_righe": line.line_id,
            "id_fornitori": form.supplier_id,
            "RipartisciSuChiusura": "0",
            "id_conti_filter": ",".join(first.ai_account_ids),
        },
    )
    data = parse_json(response)
    if not data.get("success") or str(data.get("success")).lower() == "false":
        raise GoProfitError("GoProfit did not send a new part for the line.")
    fragment = _select_html(data.get("Html"))
    fields = html.serialize_form(html.soup(f"<form>{fragment}</form>").find("form"))
    key = f"{line.line_id}_{key_number}"
    if not any(name == f"s_id_conti_ripartizione_{key}" for name, _ in fields):
        raise GoProfitError("The new part from GoProfit has unknown fields.")
    return key, fields


@dataclass
class Prepared:
    fields: dict[str, str]
    parts: list[dict[str, Any]]
    problems: list[str]


async def prepare_save(
    client: GoProfitClient,
    form: InvoiceForm,
    request: ManualRequest,
    page: str | None = None,
) -> Prepared:
    """Fill in the classic form of the draft. Sends nothing that changes data."""
    problems: list[str] = []
    if len(form.lines) != 1:
        raise GoProfitError(f"The draft has {len(form.lines)} lines. Expected 1.")
    line = form.lines[0]
    if round(line.net_amount or 0, 2) != round(request.amount, 2):
        problems.append(f"The draft line amount is {line.net_amount}, not {request.amount:.2f}.")
    if len(line.splits) != 1:
        problems.append("The draft line already has more than one part.")
    first = line.splits[0]

    fields = dict(form.fields)
    order = list(form.order)
    year, month = request.period_start
    if form.years and year not in form.years:
        problems.append(f"Year {year} is not in the form. Years: {form.years}.")
    fields["DataDocumento"] = request.document_date.isoformat()
    fields["TipoPeriodo"] = "M"
    fields["MetaDa"] = "1"
    fields["MeseDa"] = str(month)
    fields["AnnoDa"] = str(year)
    fields["ValorePeriodo"] = f"{float(request.period_months)}"

    if request.parts:
        _, parts = await resolve_parts(
            client,
            request,
            supplier_id=form.supplier_id,
            bac=first.bac,
            structure_id=form.structure_id,
            line_id=line.line_id,
            key=first.key,
        )
    else:
        if first.department is None or first.account is None:
            raise GoProfitError(
                "GoProfit has no department and account for this supplier. Give `parts`."
            )
        parts = [ResolvedPart(first.department, first.account, round(request.amount, 2), False)]

    if len(parts) > 2:
        raise GoProfitError("At most two parts are supported.")
    keys = [first.key]
    insert_at = max(i for i, name in enumerate(order) if name.endswith(f"_{first.key}")) + 1
    for _ in parts[1:]:
        key, new_fields = await new_part_fields(client, form, line, page)
        if key in keys or f"s_id_conti_ripartizione_{key}" in fields:
            raise GoProfitError(f"The new part key {key} is already in the form.")
        for name, value in new_fields:
            fields[name] = value
            order.insert(insert_at, name)
            insert_at += 1
        keys.append(key)

    flags_cache: dict[str, dict[str, str]] = {}
    summary: list[dict[str, Any]] = []
    for key, part in zip(keys, parts, strict=True):
        if part.account.id not in flags_cache:
            flags_cache[part.account.id] = await invoices.account_flags(
                client, part.account.id, line.line_id
            )
        flags = flags_cache[part.account.id]
        suggested = part.account.id in first.ai_account_ids and (
            not first.ai_department_ids or part.department.id in first.ai_department_ids
        )
        fields[f"s_AI_{key}"] = "ai" if suggested else "man"
        fields[f"s_id_reparti_ripartizione_{key}"] = part.department.id
        fields[f"s_id_conti_ripartizione_{key}"] = part.account.id
        fields[f"s_CostiFissi_{key}"] = flags["CostiFissi"]
        fields[f"s_RipartisciSuChiusura_{key}"] = flags["RipartisciSuChiusura"]
        if part.fixed:
            fields.pop(f"s_UsaPercentuale_ripartizione_{key}", None)
            fields[f"s_Percentuale_ripartizione_{key}"] = "0"
            fields[f"s_Valore_ripartizione_{key}"] = f"{part.amount:.2f}"
        else:
            fields[f"s_UsaPercentuale_ripartizione_{key}"] = "1"
            fields[f"s_Percentuale_ripartizione_{key}"] = "100.00"
            fields[f"s_Valore_ripartizione_{key}"] = js_number(part.amount)
        summary.append(
            {
                "department": part.department.name,
                "account": part.account.name,
                "amount": part.amount,
                "kind": "fixed" if part.fixed else "rest",
            }
        )

    if round(sum(p.amount for p in parts), 2) != round(request.amount, 2):
        problems.append("The parts do not add up to the amount.")
    for name in ("MeseDa", "AnnoDa"):
        if fields.get(name, NO_CHOICE) == NO_CHOICE:
            problems.append("The period has no start month.")
    if form.fields.get("Azione") != invoices.SAVE_ACTION:
        problems.append("The form has an unknown action. Do not send it.")
    if fields.get("id_movimenti") not in ("", "0"):
        problems.append("The form edits an existing document. Do not send it.")

    position = {name: index for index, name in enumerate(order)}
    ordered = dict(sorted(fields.items(), key=lambda item: position.get(item[0], len(position))))
    return Prepared(fields=ordered, parts=summary, problems=problems)


# --------------------------------------------------------------------- writes

Audit = Callable[[dict[str, Any]], None]


async def _write(
    client: GoProfitClient, fields: dict[str, str], audit: Audit, entry: dict[str, Any]
) -> dict[str, Any]:
    """Send one form that changes data. Every try goes to the audit log."""
    try:
        reply = parse_json(await client.post_form(MOVEMENTS, fields, write=True))
    except Exception as error:
        audit({**entry, "error": str(error)})
        raise
    audit({**entry, "reply": reply})
    if not reply.get("success"):
        raise GoProfitError(
            f"GoProfit did not accept the step '{entry['step']}': {invoices.save_error(reply)}"
        )
    return reply


@dataclass
class Saved:
    draft_id: int
    parts: list[dict[str, Any]]
    reply: dict[str, Any]


async def submit(
    client: GoProfitClient,
    request: ManualRequest,
    supplier: Supplier,
    audit: Audit,
    draft_id: int | None = None,
) -> Saved:
    """Make the cost document like the browser. Changes real data.

    Without `draft_id`: choose the supplier, send the line (GoProfit makes a draft),
    then save the classic form. With `draft_id`: only save the form of that draft (a
    draft that an earlier call made but did not save).
    """
    entry: dict[str, Any] = {
        "tool": "goprofit_add_manual_cost",
        "supplier": supplier.name,
        "supplier_id": supplier.id,
        "description": request.description,
        "amount": round(request.amount, 2),
        "document_date": request.document_date.isoformat(),
        "period_start": "{:04d}-{:02d}".format(*request.period_start),
        "period_months": request.period_months,
    }
    if draft_id is None:
        reply = await _write(
            client,
            {
                "id_fornitori_text": supplier.name,
                "id_fornitori": str(supplier.id),
                "Azione": CHECK_ACTION,
                "cf": "movimenti_passivi_form_forn",
                "id_movimenti": "",
            },
            audit,
            {**entry, "step": "supplier"},
        )
        if "formscegli_movimenti_passivi" not in unquote(str(reply.get("url_location"))):
            raise GoProfitError(
                f"GoProfit opened an unknown page after the supplier: {reply.get('url_location')}"
            )
        page_fields = await open_lines_form(client, supplier.id)
        reply = await _write(
            client,
            line_fields(page_fields, request.description, request.amount),
            audit,
            {**entry, "step": "lines"},
        )
        draft_id = draft_id_of(str(reply.get("url_location") or ""))
    entry["draft_id"] = draft_id
    try:
        form, page = await open_draft(client, draft_id, supplier.id)
        prepared = await prepare_save(client, form, request, page)
        if prepared.problems:
            raise GoProfitError(" ".join(prepared.problems))
    except GoProfitError as error:
        raise GoProfitError(
            f"Not saved: {error} GoProfit has an unsaved draft {draft_id}. Fix the problem "
            f"and call again with draft_id={draft_id}."
        ) from error
    changes = {
        name: value for name, value in prepared.fields.items() if form.fields.get(name) != value
    }
    reply = await _write(
        client, prepared.fields, audit, {**entry, "step": "save", "changes": changes}
    )
    return Saved(draft_id=draft_id, parts=prepared.parts, reply=reply)
