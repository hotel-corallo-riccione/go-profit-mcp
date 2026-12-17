"""The MCP server: GoProfit tools for an AI assistant."""

from __future__ import annotations

import asyncio
import logging
import re
from collections import defaultdict
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Annotated, Any, Literal, get_args

import httpx2
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from . import allocations, checks, history, invoices, manual, rules, tables
from .client import GoProfitClient, GoProfitError, LoginStatus, parse_json
from .config import Settings
from .dashboard import SECTION_KEYS, merge
from .history import HistoryStore
from .parse import MONTHS_IT
from .reports import (
    COMPARE_CODES,
    CompareWith,
    CostBehaviour,
    CostType,
    Depreciation,
    ReportRequest,
    Reports,
    build_tree,
)
from .state import append_audit

log = logging.getLogger(__name__)

INSTRUCTIONS = """\
GoProfit (goprofit.cloud) is an Italian cost control platform for hotels and other
hospitality businesses. It uses the USALI model: revenue and costs per department,
GOP, EBITDA, net income, occupancy data and payment due dates.

Data completeness: before you explain why a recent month is better or worse, call
goprofit_data_status. GoProfit only shows what was entered: a month without payroll or
occupancy data looks much better or worse than it is. Tell the user about such gaps.
goprofit_check_data finds documents that look wrong (period, duplicates, old invoices
to review).

Which tool to use:
- KPIs and values per guest, room or m², labour cost %, break-even, profit by
  department, top costs and top suppliers: goprofit_kpis. Use GoProfit's values. Do not
  compute KPIs yourself from other tools.
- Profit and loss tree, comparisons with previous years: goprofit_report. Start
  with a small depth, then use `branch` to go deeper.
- Which documents make up a cost of the report, where a cost is booked (department and
  account), how one document is split over months: goprofit_cost_lines.
- Single cost documents (invoices, payslips): goprofit_list_costs.
  Totals for a supplier or a period: goprofit_summarize_costs.
- Monthly revenue entries: goprofit_list_revenue. Occupancy and consumption data
  (guests per outlet, rooms sold and available, m²): goprofit_list_occupancy.
  Payment due dates: goprofit_list_payments.

Outlets: a department report (for example 'Food & Beverage') mixes all its outlets
(Ristorante, Colazione, Bar). For one outlet, give `outlets`, for example
["Ristorante Centrale"]. goprofit_report_options(report=...) lists the outlets.

Glossary (Italian terms that users write):
- costo pasto, costo coperto, costo per cliente = CostPAC (all costs of the outlet
  divided by its guests, "Clienti Presenze"). Food cost per guest = FCPAC, beverage
  cost per guest = BCPAC, revenue per guest = RevPAC, profit per guest = GOPPAC.
- PAR = per available room, POR = per occupied room, PASM = per m², Occ. = occupancy,
  ALOS = average length of stay, FI = guests per room, LC = labour cost.
- Sommario KPIs start with T (total), for example TRevPAR, TGOPPAR.
- Camere = rooms, Costo del Lavoro = labour cost, Altri Costi = other costs,
  Presenze = guests, Coperti = covers.

Amounts are in euro. In goprofit_report, revenue and profit are positive and costs are
negative. In goprofit_kpis, costs are positive (as GoProfit shows them).

Memory: goprofit_memory gives the user's notes (Markdown files with an index). Read the
index before a task that changes data, then the file of the task. When the user gives a
new rule or corrects you, update the file as the index tells.

Invoices (e-invoices from the Cassetto Fiscale):
1. goprofit_memory: the index, then the invoice notes (exceptions, for example delivery
   places). Read them one time. Exact rules (rules.toml, for example meter numbers) are
   applied by the server: lines with source "rule" are correct, do not check them.
2. goprofit_review_invoices: all invoices to review in one call, with a proposal for each
   line (GoProfit AI, or similar past lines from the history) and the period. Do not
   search the history yourself: the proposals already use it.
3. Only for lines without a proposal, with low confidence, with `history_says`, or where
   the rules apply: goprofit_open_invoice (e-invoice notes: delivery place, meters).
4. Show the user one short table. If writes are on, goprofit_import_invoice with
   use_proposals=True, `lines` only for your changes: first without confirm, then with
   confirm=True after the user agrees. One invoice per call.

Manual cost documents (for example monthly payroll, one per staff supplier and month):
read the procedure in goprofit_memory. If writes are on, goprofit_add_manual_cost. Do
the preview first and compare it with previous_document (same description style,
departments and fixed parts). If already_entered is not empty, ask the user. Then
confirm=True after the user agrees.

Login: GoProfit uses a code sent by email. If a tool says that a code is needed, ask
the user for the code from the GoProfit email, then call goprofit_login_verify.
Do not call goprofit_login again only to get a new code: the code stays valid for some
minutes and each call can send a new email.

This server is unofficial. It reads the same pages as the web app.
"""

READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=True)
LOCAL_READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
MEMORY_INDEX = "INDEX.md"
MEMORY_FILE = re.compile(r"[\w.-]+\.md")  # One file in the memory folder, no path.
MAX_SUMMARY_ROWS = 20000  # In one request (see DECISIONS D27).
Top = Annotated[
    int,
    Field(
        ge=1,
        le=1000,
        description="Number of biggest items in each list. The rest is one 'other' item.",
    ),
]
MAX_REPORT_NODES = 400

Limit = Annotated[int, Field(ge=1, le=tables.MAX_LIMIT, description="Rows per page (max 200).")]
Offset = Annotated[int, Field(ge=0, description="Rows to skip. Use it to get the next page.")]
Year = Annotated[int, Field(ge=2000, le=2100)]
Month = Annotated[int, Field(ge=1, le=12, description="Month number, 1 = January.")]


@dataclass
class AppContext:
    client: GoProfitClient
    reports: Reports
    history_store: HistoryStore | None = None

    @property
    def history(self) -> HistoryStore:
        if self.history_store is None:
            self.history_store = HistoryStore(self.client.settings.history_path)
        return self.history_store


# ----------------------------------------------------------------------- models


class ConnectionStatus(BaseModel):
    base_url: str
    username: str | None
    credentials_set: bool
    logged_in: bool = Field(description="A login worked before. The server can still end it.")
    logged_in_at: float | None
    waiting_for_email_code: bool
    code_requested_at: float | None
    write_enabled: bool
    session_seconds_left: int | None = Field(
        default=None, description="Seconds until GoProfit ends the idle session (live check)."
    )


class LoginResult(BaseModel):
    status: Literal["logged_in", "code_required"]
    message: str


class ListResult(BaseModel):
    total: int = Field(description="Number of rows that match the filters.")
    offset: int
    returned: int
    has_more: bool = Field(description="True if there are more rows. Use offset to get them.")
    note: str | None = Field(
        default=None, description="Warning when this is only one page of the rows."
    )
    rows: list[dict[str, Any]]


class RevenueSummary(BaseModel):
    entries: int
    net_amount: float
    by_month: dict[str, float] = Field(description="Key: YYYY-MM.")
    by_department: dict[str, float]
    by_account: dict[str, float]


class CostSummary(BaseModel):
    documents: int
    net_amount: float = Field(description="Sum of the net amounts (imponibile).")
    total_amount: float = Field(description="Sum of the totals with VAT.")
    by_month: dict[str, dict[str, int | float]] = Field(
        description="Key: YYYY-MM of the document date."
    )
    by_cost_type: dict[str, dict[str, int | float]]
    top_suppliers: list[dict[str, Any]]
    note: str | None = None


class ReportOptionsResult(BaseModel):
    reports: list[str]
    departments: list[str] = Field(description="Departments of the 'Sommario' report.")
    years: list[int]
    compare_with: list[str]
    outlets: list[str] | None = Field(
        default=None, description="Outlets of the requested department report."
    )


KpiSection = Literal[
    "totals",
    "revenue_use",
    "monthly_results",
    "break_even",
    "kpis",
    "occupancy",
    "department_profits",
    "fixed_variable_costs",
    "labour_cost",
    "top_costs",
    "top_suppliers",
]
assert set(get_args(KpiSection)) == set(SECTION_KEYS.values())  # Keep both lists equal.


class KpiResult(BaseModel):
    report: str
    outlets: list[str]
    year: int
    start_month: int
    months: int
    compare_with: str
    sections: list[dict[str, Any]] = Field(
        description="GoProfit dashboard sections. Each row has `values` by column "
        "('YYYY-MM', 'average', 'weighted_average', 'total', 'period'), and can have "
        "`pct_of_revenue`, `change` and `change_pct` (against compare_with)."
    )


class ReportResult(BaseModel):
    report: str
    year: int
    start_month: int
    months: int
    compare_with: str
    columns: list[str] = Field(
        description="Value columns: years and 'delta' (first year minus comparison)."
    )
    nodes: list[dict[str, Any]] = Field(
        description="Tree in display order. level 1 = top. Costs are negative."
    )
    top_suppliers: list[dict[str, Any]] = Field(
        default_factory=list, description="Biggest suppliers in the period (GoProfit chart)."
    )


class InvoiceView(BaseModel):
    invoice_id: int
    supplier: str | None
    missing: list[str] = Field(description="What the import still needs.")
    document: dict[str, Any] = Field(description="Date, number, net amount, VAT, total.")
    period: dict[str, Any] = Field(
        description="Accrual period that GoProfit proposes: start month (YYYY-MM), length."
    )
    payments: list[dict[str, Any]]
    lines: list[dict[str, Any]] = Field(
        description="Invoice lines with the department and account of GoProfit. "
        "needs_choice = no account yet. ai_departments = departments that GoProfit AI "
        "suggests for the line."
    )
    departments: list[str] = Field(description="All departments that a line can use.")
    accounts: dict[str, list[str]] | None = Field(
        default=None, description="Accounts of the departments in `accounts_for`."
    )
    e_invoice: dict[str, Any] | None = Field(
        default=None,
        description="From the e-invoice XML: lines (their text can have the delivery "
        "address), notes (orders, delivery notes) and details (document type, reason "
        "(Causale), totals, payment).",
    )


class InvoiceReview(BaseModel):
    invoices: list[dict[str, Any]] = Field(
        description="One entry per invoice. status: ready (all lines have a confident "
        "proposal), check (low confidence, or history differs from GoProfit AI: see "
        "`history_says`), needs_choice (a line or the period has no proposal)."
    )
    total_to_review: int
    history: dict[str, Any] = Field(description="Line history: what was read now and in total.")


class Memory(BaseModel):
    folder: str = Field(description="The memory folder. Edit its files with your file tools.")
    file: str
    exists: bool
    text: str | None
    files: list[str] = Field(description="All Markdown files of the memory folder.")
    exact_rules: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Rules of rules.toml (only with INDEX.md). The server applies them in "
        "the review: do not apply them again.",
    )


class LineChoiceInput(BaseModel):
    line: int = Field(ge=1, description="Line number from goprofit_open_invoice.")
    department: str = Field(description="Department name, for example 'Bar'.")
    account: str = Field(
        description="Account name: 'Group -> Account' (for example 'Alimenti -> Pesce'), "
        "or only the account if it is unique in the department."
    )


class OtherLinesInput(BaseModel):
    department: str
    account: str


class ImportResult(BaseModel):
    status: Literal["preview", "imported"]
    invoice_id: int
    supplier: str | None
    document: dict[str, Any]
    period: dict[str, Any]
    lines: list[dict[str, Any]] = Field(description="Department and account of each line.")
    changes: list[dict[str, Any]] = Field(
        description="Document and period fields that differ from GoProfit."
    )
    problems: list[str] = Field(description="Fix these before confirm.")
    message: str
    cost_documents: list[dict[str, Any]] | None = Field(
        default=None, description="After import: the new cost document in GoProfit."
    )
    still_to_review: bool | None = Field(
        default=None, description="After import: True if the invoice is still in the list."
    )


class PartInput(BaseModel):
    department: str = Field(description="Department name, for example 'Camere'.")
    account: str = Field(
        description="Account name, for example 'Salari e Stipendi - Non Management'."
    )
    amount: float | None = Field(
        default=None,
        description="Fixed amount of this part. Leave it out for parts that share the rest.",
    )
    percent: float | None = Field(
        default=None,
        description="Share of the rest (what is left after the fixed parts), for example 50. "
        "Only for parts without amount. Not needed if only one part has no amount.",
    )


class ManualCostResult(BaseModel):
    status: Literal["preview", "saved"]
    supplier: str
    document: dict[str, Any]
    period: dict[str, Any]
    parts: list[dict[str, Any]] | None = Field(
        description="Department, account and amount of each part. None: GoProfit's usual "
        "choice for the supplier (see previous_document)."
    )
    previous_document: dict[str, Any] | None = Field(
        default=None, description="The newest document of the supplier, to compare."
    )
    already_entered: list[dict[str, Any]] = Field(
        description="Documents of the supplier that start in the same month. Not empty: "
        "ask the user before confirm, it can be a double entry."
    )
    problems: list[str] = Field(description="Fix these before confirm.")
    message: str
    cost_documents: list[dict[str, Any]] | None = Field(
        default=None, description="After the save: the new cost document in GoProfit."
    )


CODE_SENT = (
    "GoProfit sent a login code by email to the account owner. Ask the user for the "
    "code, then call goprofit_login_verify with it."
)


# ---------------------------------------------------------------------- helpers


@contextmanager
def tool_errors() -> Iterator[None]:
    """Show GoProfit and network errors to the model as tool errors."""
    try:
        yield
    except GoProfitError as error:
        raise ToolError(str(error)) from error
    except httpx2.HTTPError as error:
        raise ToolError(f"Cannot reach GoProfit: {error}") from error


def _compact(row: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in row.items() if v is not None and v != ""}


def _list_result(page: tables.Page) -> ListResult:
    note = None
    if page.has_more or page.offset:
        note = (
            f"Partial: rows {page.offset + 1}-{page.offset + len(page.rows)} of {page.total}. "
            "Do not add up these rows as a total. Use summarize=True if the tool has it. "
            "Pages are not reliable for totals: rows with the same sort value can be on "
            "two pages or on none. Use filters to get all rows on one page."
        )
    return ListResult(
        total=page.total,
        offset=page.offset,
        returned=len(page.rows),
        has_more=page.has_more,
        note=note,
        rows=[_compact(row) for row in page.rows],
    )


def summarize_revenue(rows: list[dict[str, Any]]) -> RevenueSummary:
    def total(key: Callable[[dict[str, Any]], str]) -> dict[str, float]:
        sums: dict[str, float] = defaultdict(float)
        for row in rows:
            sums[key(row)] += row.get("net_amount") or 0
        return {k: round(v, 2) for k, v in sorted(sums.items())}

    return RevenueSummary(
        entries=len(rows),
        net_amount=round(sum(row.get("net_amount") or 0 for row in rows), 2),
        by_month=total(lambda r: f"{r.get('year')}-{(r.get('month') or 0):02d}"),
        by_department=total(lambda r: r.get("department") or "unknown"),
        by_account=total(lambda r: r.get("account") or "unknown"),
    )


def _month_name(month: int | None) -> str | None:
    return MONTHS_IT[month - 1].capitalize() if month else None


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value else None


def _params(**values: str | None) -> dict[str, str]:
    return {k: v for k, v in values.items() if v}


COST_TYPE_FILTER = {"all": None, "labour": "Lavoro", "other": "Altri Costi"}


def _cost_query(
    search: str | None,
    supplier: str | None,
    cost_type: str,
    document_date_from: date | None,
    document_date_to: date | None,
    period_from: date | None,
    period_to: date | None,
) -> dict[str, Any]:
    return {
        "search": search or "",
        "filters": _params(RagioneSociale=supplier, TipoCosto=COST_TYPE_FILTER[cost_type]),
        "params": _params(
            DataDocumentoDa=_iso(document_date_from),
            DataDocumentoA=_iso(document_date_to),
            DataRipartizioneDa=_iso(period_from),
            DataRipartizioneA=_iso(period_to),
        ),
    }


def summarize_costs(rows: list[dict[str, Any]], top: int = 25) -> CostSummary:
    def add(bucket: dict[str, int | float], row: dict[str, Any]) -> None:
        bucket["documents"] = bucket.get("documents", 0) + 1
        bucket["net_amount"] = round(bucket.get("net_amount", 0.0) + (row["net_amount"] or 0), 2)
        bucket["total_amount"] = round(
            bucket.get("total_amount", 0.0) + (row["total_amount"] or 0), 2
        )

    months: dict[str, dict[str, int | float]] = defaultdict(dict)
    types: dict[str, dict[str, int | float]] = defaultdict(dict)
    suppliers: dict[str, dict[str, int | float]] = defaultdict(dict)
    for row in rows:
        add(months[(row["document_date"] or "unknown")[:7]], row)
        add(types[row["cost_type"] or "unknown"], row)
        add(suppliers[row["supplier"] or "unknown"], row)
    ordered = sorted(suppliers.items(), key=lambda item: -abs(item[1]["net_amount"]))
    top_suppliers = [{"supplier": name, **values} for name, values in ordered[:top]]
    note = None
    if len(ordered) > top:
        other: dict[str, int | float] = {}
        for _, values in ordered[top:]:
            for key, value in values.items():
                other[key] = round(other.get(key, 0) + value, 2)
        rest = len(ordered) - top
        top_suppliers.append({"supplier": f"other ({rest} suppliers)", **other})
        note = (
            f"top_suppliers shows the {top} biggest of {len(ordered)} suppliers, then one "
            "'other' item. Use a bigger top for more."
        )
    return CostSummary(
        note=note,
        documents=len(rows),
        net_amount=round(sum(r["net_amount"] or 0 for r in rows), 2),
        total_amount=round(sum(r["total_amount"] or 0 for r in rows), 2),
        by_month=dict(sorted(months.items())),
        by_cost_type=dict(types),
        top_suppliers=top_suppliers,
    )


async def _no_rule() -> rules.RuleMatch:
    return rules.RuleMatch(None)


async def _remember(
    context: AppContext, documents: list[dict[str, Any]], supplier: str | None
) -> None:
    """Add an imported document to the line history. Errors only go to the log."""
    for row in documents:
        try:
            context.history.add_document(row, supplier or row.get("supplier") or "")
            lines = await history.read_document(context.client, row["id"])
            context.history.save_lines(row["id"], lines)
        except Exception as error:  # The import worked: do not fail the tool.
            log.warning("Cannot add document %s to the history: %s", row.get("id"), error)


async def keep_alive_loop(client: GoProfitClient, interval: float) -> None:
    """Reset the GoProfit idle timer at each interval. Never starts a login."""
    while True:
        await asyncio.sleep(interval)
        try:
            if not await client.keep_alive():
                log.debug("Keepalive: no GoProfit session")
        except Exception as error:  # Network errors must not stop the loop.
            log.warning("Keepalive failed: %s", error)


# ----------------------------------------------------------------------- server


def create_server(
    client_factory: Callable[[], GoProfitClient] | None = None,
    today: Callable[[], date] = date.today,
    allow_write: bool | None = None,
) -> MCPServer:
    """Make the server. Tests give a client_factory with a fake GoProfit, and a date.

    Write tools exist only if writes are on (GOPROFIT_ALLOW_WRITE, or allow_write).
    """
    if allow_write is None:
        allow_write = Settings().allow_write

    @asynccontextmanager
    async def lifespan(server: MCPServer) -> AsyncIterator[AppContext]:
        client = client_factory() if client_factory else GoProfitClient(Settings())
        interval = client.settings.keepalive_interval
        task = asyncio.create_task(keep_alive_loop(client, interval)) if interval > 0 else None
        context = AppContext(client=client, reports=Reports(client))
        try:
            yield context
        finally:
            if task:
                task.cancel()
            if context.history_store:
                context.history_store.close()
            await client.aclose()

    mcp = MCPServer("GoProfit", instructions=INSTRUCTIONS, lifespan=lifespan)

    def app(ctx: Context[AppContext]) -> AppContext:
        return ctx.request_context.lifespan_context

    # --------------------------------------------------------------- login

    @mcp.tool(title="GoProfit connection status", annotations=READ_ONLY)
    async def goprofit_status(
        ctx: Context[AppContext],
        check: Annotated[
            bool, Field(description="Ask GoProfit if the session is still valid.")
        ] = True,
    ) -> ConnectionStatus:
        """Show the login state of the GoProfit connection. Never starts a login."""
        client = app(ctx).client
        seconds_left = None
        if check:
            with tool_errors():
                info = await client.session_info()
            seconds_left = info["remaining_seconds"] if info else None
        return ConnectionStatus(**client.status(), session_seconds_left=seconds_left)

    @mcp.tool(
        title="Log in to GoProfit",
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True
        ),
    )
    async def goprofit_login(
        ctx: Context[AppContext],
        new_code: Annotated[
            bool,
            Field(description="Ask for a new email code, also if a recent code is pending."),
        ] = False,
    ) -> LoginResult:
        """Log in to GoProfit with the configured account.

        GoProfit can send a code by email. Then ask the user for it and call
        goprofit_login_verify. Other tools log in automatically, so use this tool only
        to log in before other work or to get a new code.
        """
        with tool_errors():
            status = await app(ctx).client.start_login(new_code=new_code)
        if status is LoginStatus.CODE_REQUIRED:
            return LoginResult(status="code_required", message=CODE_SENT)
        return LoginResult(status="logged_in", message="Logged in to GoProfit.")

    @mcp.tool(
        title="Send the GoProfit email code",
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        ),
    )
    async def goprofit_login_verify(
        ctx: Context[AppContext],
        code: Annotated[
            str,
            Field(min_length=3, max_length=20, description="The code from the GoProfit email."),
        ],
    ) -> LoginResult:
        """Finish the GoProfit login with the code that the user got by email."""
        with tool_errors():
            await app(ctx).client.verify_code(code)
        return LoginResult(status="logged_in", message="Logged in to GoProfit.")

    # ------------------------------------------------------------- reports

    @mcp.tool(title="GoProfit report options", annotations=READ_ONLY)
    async def goprofit_report_options(
        ctx: Context[AppContext],
        report: Annotated[
            str | None,
            Field(description="A department report. Then the result lists its outlets."),
        ] = None,
    ) -> ReportOptionsResult:
        """List the reports, departments, years and outlets for goprofit_report and
        goprofit_kpis."""
        reports = app(ctx).reports
        with tool_errors():
            options = await reports.options()
            outlets = list((await reports.outlets(report)).values()) if report else None
        return ReportOptionsResult(
            reports=list(options.reports.values()),
            departments=list(options.departments.values()),
            years=options.years,
            compare_with=list(COMPARE_CODES),
            outlets=outlets,
        )

    @mcp.tool(title="GoProfit cost lines (where costs are booked)", annotations=READ_ONLY)
    async def goprofit_cost_lines(
        ctx: Context[AppContext],
        year: Annotated[Year, Field(description="Year of the first accrual month.")],
        start_month: Month = 1,
        months: Annotated[int, Field(ge=1, le=36, description="Number of months.")] = 1,
        departments: Annotated[
            list[str] | None,
            Field(
                description="Only these departments or outlets, for example ['Bar']. Default: all."
            ),
        ] = None,
        account: Annotated[
            str | None,
            Field(description="Part of the account name, for example 'Pesce' or 'Assicura'."),
        ] = None,
        supplier: Annotated[str | None, Field(description="Part of the supplier name.")] = None,
        document_number: str | None = None,
        search: Annotated[
            str | None, Field(description="Text in supplier, number, account or notes.")
        ] = None,
        summarize: Annotated[
            bool,
            Field(
                description="Return totals by month, department, account and supplier "
                "(all matching lines, max 20000) instead of single lines."
            ),
        ] = False,
        top: Top = 25,
        sort: Literal["value", "date", "supplier"] = "value",
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Find cost lines by accrual month (competenza). A line is the part of a cost
        document that is booked to one month, department and account.

        Use it to see which documents make up a cost of goprofit_report (filter by
        department and account), where a supplier or a cost was booked, or how one
        document is split (supplier, document_number, and its period). Values are
        negative for costs, like in goprofit_report. Sort 'value' shows the biggest
        costs first. Manual documents have no document_number.

        With summarize, the totals use all lines. The department, account and supplier
        lists show the `top` biggest items, then one 'other' item.
        """
        context = app(ctx)
        with tool_errors():
            options = await context.reports.options()
            ids = []
            if departments:
                ids = allocations.department_ids(departments, await context.reports.departments())
            params = allocations.search_params(
                year, start_month, months, options.structure_ids, ids
            )
            filters = _params(
                ContoIT=account, RagioneSociale=supplier, NumeroDocumento=document_number
            )
            query: dict[str, Any] = {"search": search or "", "filters": filters, "params": params}
            if summarize:
                page = await tables.fetch_all(
                    context.client, allocations.COST_LINES, max_rows=MAX_SUMMARY_ROWS, **query
                )
                return allocations.summarize(page.rows, top=top)
            page = await tables.fetch(
                context.client,
                allocations.COST_LINES,
                sort=allocations.COST_LINES.sort_columns[sort],
                descending=sort != "value",  # Costs are negative: ascending = biggest.
                offset=offset,
                limit=limit,
                **query,
            )
        return _list_result(page).model_dump()

    @mcp.tool(title="GoProfit data completeness", annotations=READ_ONLY)
    async def goprofit_data_status(
        ctx: Context[AppContext],
        year: Annotated[Year | None, Field(description="Default: this year.")] = None,
    ) -> dict[str, Any]:
        """Show what is entered for each month: revenue, labour cost (payroll), occupancy
        data. Flags months where data looks missing or incomplete. Also: invoices that
        wait for review and the date of the latest cost document. Takes some seconds.
        """
        with tool_errors():
            return await checks.data_status(app(ctx).client, year or today().year, today())

    @mcp.tool(title="GoProfit data checks", annotations=READ_ONLY)
    async def goprofit_check_data(
        ctx: Context[AppContext],
        date_from: Annotated[
            date | None, Field(description="Document date from. Default: 90 days ago.")
        ] = None,
        date_to: Annotated[date | None, Field(description="Default: today.")] = None,
    ) -> dict[str, Any]:
        """Find cost documents that look wrong: a period very different from the
        supplier's other documents (for example 12 years instead of 12 months), a period
        far from the document date, possible duplicates, negative invoices, and
        e-invoices that wait for review for more than 30 days.

        These are hints for the user to check, not errors for sure.
        """
        end = date_to or today()
        start = date_from or end - timedelta(days=90)
        if start > end:
            raise ToolError("date_from is after date_to.")
        with tool_errors():
            return await checks.check_data(app(ctx).client, start, end, today())

    @mcp.tool(title="GoProfit KPIs and dashboard", annotations=READ_ONLY)
    async def goprofit_kpis(
        ctx: Context[AppContext],
        year: Annotated[Year, Field(description="Year of the first month.")],
        start_month: Month = 1,
        months: Annotated[int, Field(ge=1, le=36, description="Number of months.")] = 12,
        report: Annotated[
            str,
            Field(
                description="'Sommario' (whole property) or a department report, for "
                "example 'Camere' or 'Food & Beverage'."
            ),
        ] = "Sommario",
        outlets: Annotated[
            list[str] | None,
            Field(
                description="Only for department reports: limit to these outlets, for "
                "example ['Ristorante Centrale']. Without it, all outlets are mixed."
            ),
        ] = None,
        compare_with: CompareWith = "previous_year",
        sections: Annotated[
            list[KpiSection] | None,
            Field(description="Only these sections. Default: all."),
        ] = None,
        by_month: Annotated[
            bool | None,
            Field(
                description="Add a column for each month. Default: only when the period "
                "has 3 months or less. Without it, GoProfit's average and total stay."
            ),
        ] = None,
        refresh: Annotated[
            bool, Field(description="Load again, also if a recent copy is in the cache.")
        ] = False,
    ) -> KpiResult:
        """Get GoProfit's own dashboard for a period: KPIs (for example CostPAC = cost
        per guest, FCPAC = food cost per guest, RevPAR, GOPPAR, occupancy), totals,
        results by month, break-even point, occupancy data, profit by department, fixed
        and variable costs, labour cost %, top 10 costs and top 10 suppliers.

        Values are as GoProfit shows them (costs are positive). With compare_with, each
        row also has the change against the comparison. Takes 2 to 20 seconds.
        """
        reports = app(ctx).reports
        request = ReportRequest(
            report=report,
            year=year,
            start_month=start_month,
            months=months,
            compare_with="none",
            outlets=tuple(outlets or ()),
        )
        with tool_errors():
            current = await reports.run(request, refresh=refresh)
            changes = None
            if compare_with != "none":
                compared = replace(request, compare_with=compare_with)
                changes = (await reports.run(compared, refresh=refresh)).dashboard
            descriptions = await reports.kpi_descriptions()
        return KpiResult(
            report=current.label,
            outlets=list(outlets or []),
            year=year,
            start_month=start_month,
            months=months,
            compare_with=compare_with,
            sections=merge(
                current.dashboard,
                changes,
                descriptions,
                set(sections) if sections else None,
                by_month=months <= 3 if by_month is None else by_month,
            ),
        )

    @mcp.tool(title="GoProfit profit and loss report", annotations=READ_ONLY)
    async def goprofit_report(
        ctx: Context[AppContext],
        year: Annotated[Year, Field(description="Year of the first month.")],
        start_month: Month = 1,
        months: Annotated[int, Field(ge=1, le=36, description="Number of months.")] = 12,
        report: Annotated[
            str,
            Field(
                description="'Sommario' (whole property) or one department report, for "
                "example 'Camere' or 'Food & Beverage'. See goprofit_report_options."
            ),
        ] = "Sommario",
        compare_with: CompareWith = "previous_year",
        depth: Annotated[
            int, Field(ge=1, le=10, description="Tree levels to show from the start node.")
        ] = 3,
        branch: Annotated[
            str | None,
            Field(
                description="Start the tree at the first node with this text in its name, "
                "for example 'EBITDA', 'Costi Operativi' or 'Food & Beverage'."
            ),
        ] = None,
        by_month: Annotated[bool, Field(description="Add the values of each month.")] = False,
        depreciation: Depreciation = "include",
        cost_behaviour: CostBehaviour = "all",
        cost_type: CostType = "all",
        average: Annotated[bool, Field(description="Monthly average instead of the sum.")] = False,
        departments: Annotated[
            list[str] | None,
            Field(description="Only for 'Sommario': limit to these departments."),
        ] = None,
        outlets: Annotated[
            list[str] | None,
            Field(
                description="Only for department reports: limit to these outlets, for "
                "example ['Ristorante Centrale']."
            ),
        ] = None,
        refresh: Annotated[
            bool, Field(description="Load again, also if a recent copy is in the cache.")
        ] = False,
    ) -> ReportResult:
        """Get the USALI profit and loss tree: revenue, costs, GOP, EBITDA, net income.

        Values are in euro. Revenue and profit are positive, costs are negative. Each node
        has one value per column: the report year, the comparison year and
        'delta' (report year minus comparison). A report takes 3 to 15 seconds. Results
        are cached for 10 minutes, so changing depth, branch or by_month is fast.
        For KPIs (per guest, per room, labour %), use goprofit_kpis.
        """
        request = ReportRequest(
            report=report,
            year=year,
            start_month=start_month,
            months=months,
            compare_with=compare_with,
            depreciation=depreciation,
            cost_behaviour=cost_behaviour,
            cost_type=cost_type,
            average=average,
            departments=tuple(departments or ()),
            outlets=tuple(outlets or ()),
        )
        with tool_errors():
            data = await app(ctx).reports.run(request, refresh=refresh)
            nodes = build_tree(data, depth=depth, branch=branch, by_month=by_month)
        if len(nodes) > MAX_REPORT_NODES:
            raise ToolError(f"The result has {len(nodes)} nodes. Use a smaller depth or a branch.")
        return ReportResult(
            report=data.label,
            year=year,
            start_month=start_month,
            months=months,
            compare_with=compare_with,
            columns=data.columns,
            nodes=nodes,
            top_suppliers=data.top_suppliers if not branch else [],
        )

    # --------------------------------------------------------------- lists

    @mcp.tool(title="GoProfit cost documents", annotations=READ_ONLY)
    async def goprofit_list_costs(
        ctx: Context[AppContext],
        search: Annotated[
            str | None,
            Field(description="Text in supplier, VAT number, document number or notes."),
        ] = None,
        supplier: Annotated[str | None, Field(description="Part of the supplier name.")] = None,
        cost_type: Literal["all", "labour", "other"] = "all",
        document_date_from: date | None = None,
        document_date_to: date | None = None,
        period_from: Annotated[
            date | None, Field(description="Cost allocation (competenza) date from.")
        ] = None,
        period_to: date | None = None,
        sort: Literal["date", "amount", "supplier"] = "date",
        descending: bool = True,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> ListResult:
        """List cost documents (movimenti passivi): invoices, payslips, other costs.

        Amounts: net_amount = imponibile (without VAT), total_amount = with VAT.
        Manual documents have no document_number.
        """
        query = _cost_query(
            search,
            supplier,
            cost_type,
            document_date_from,
            document_date_to,
            period_from,
            period_to,
        )
        with tool_errors():
            page = await tables.fetch(
                app(ctx).client,
                tables.COSTS,
                sort=tables.COSTS.sort_columns[sort],
                descending=descending,
                offset=offset,
                limit=limit,
                **query,
            )
        return _list_result(page)

    @mcp.tool(title="GoProfit cost totals", annotations=READ_ONLY)
    async def goprofit_summarize_costs(
        ctx: Context[AppContext],
        search: Annotated[
            str | None,
            Field(description="Text in supplier, VAT number, document number or notes."),
        ] = None,
        supplier: Annotated[str | None, Field(description="Part of the supplier name.")] = None,
        cost_type: Literal["all", "labour", "other"] = "all",
        document_date_from: date | None = None,
        document_date_to: date | None = None,
        period_from: Annotated[
            date | None, Field(description="Cost allocation (competenza) date from.")
        ] = None,
        period_to: date | None = None,
        top: Top = 25,
    ) -> CostSummary:
        """Sum the cost documents that match: totals by month (document date), cost type
        and supplier. top_suppliers shows the `top` biggest, then one 'other' item.

        Gets all matching documents (max 20000), so it can take some seconds. For profit
        and loss by department, use goprofit_report.
        """
        query = _cost_query(
            search,
            supplier,
            cost_type,
            document_date_from,
            document_date_to,
            period_from,
            period_to,
        )
        with tool_errors():
            page = await tables.fetch_all(
                app(ctx).client, tables.COSTS, max_rows=MAX_SUMMARY_ROWS, **query
            )
        return summarize_costs(page.rows, top=top)

    @mcp.tool(title="GoProfit revenue entries", annotations=READ_ONLY)
    async def goprofit_list_revenue(
        ctx: Context[AppContext],
        year: Year | None = None,
        month: Month | None = None,
        department: Annotated[
            str | None, Field(description="Part of the department name, e.g. 'Camere'.")
        ] = None,
        account: Annotated[str | None, Field(description="Part of the revenue account.")] = None,
        sort: Literal["year", "amount", "department"] = "year",
        descending: bool = True,
        limit: Limit = 100,
        offset: Offset = 0,
        summarize: Annotated[
            bool,
            Field(
                description="Return totals by month, department and account (all matching "
                "entries) instead of single entries."
            ),
        ] = False,
    ) -> dict[str, Any]:
        """List monthly revenue entries (movimenti attivi) by department and account.

        For totals, use summarize=True: a page has only some of the entries.
        """
        filters = _params(
            Anno=str(year) if year else None,
            MeseText=_month_name(month),
            RepartoIT=department,
            ContoIT=account,
        )
        with tool_errors():
            if summarize:
                everything = await tables.fetch_all(
                    app(ctx).client, tables.REVENUE, max_rows=MAX_SUMMARY_ROWS, filters=filters
                )
                return summarize_revenue(everything.rows).model_dump()
            page = await tables.fetch(
                app(ctx).client,
                tables.REVENUE,
                filters=filters,
                sort=tables.REVENUE.sort_columns[sort],
                descending=descending,
                offset=offset,
                limit=limit,
            )
        return _list_result(page).model_dump()

    @mcp.tool(title="GoProfit occupancy data", annotations=READ_ONLY)
    async def goprofit_list_occupancy(
        ctx: Context[AppContext],
        year: Year | None = None,
        month: Month | None = None,
        metric: Annotated[
            str | None,
            Field(description="Part of the metric name, e.g. 'Camere Occupate', 'Presenze'."),
        ] = None,
        limit: Limit = 100,
        offset: Offset = 0,
    ) -> ListResult:
        """List occupancy and consumption data by month (rooms sold, guests, and more)."""
        filters = _params(
            AnnoOccupazione=str(year) if year else None,
            MeseText=_month_name(month),
            DatoOccupazione=metric,
        )
        with tool_errors():
            page = await tables.fetch(
                app(ctx).client, tables.OCCUPANCY, filters=filters, offset=offset, limit=limit
            )
        return _list_result(page)

    @mcp.tool(title="GoProfit suppliers", annotations=READ_ONLY)
    async def goprofit_list_suppliers(
        ctx: Context[AppContext],
        search: Annotated[str | None, Field(description="Text in name or VAT number.")] = None,
        cost_type: Literal["all", "labour", "other"] = "all",
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> ListResult:
        """List suppliers with their default cost type, allocation and payment data."""
        with tool_errors():
            page = await tables.fetch(
                app(ctx).client,
                tables.SUPPLIERS,
                search=search or "",
                filters=_params(TipoCostoText=COST_TYPE_FILTER[cost_type]),
                descending=False,
                offset=offset,
                limit=limit,
            )
        return _list_result(page)

    @mcp.tool(title="GoProfit payment due dates", annotations=READ_ONLY)
    async def goprofit_list_payments(
        ctx: Context[AppContext],
        due_from: date | None = None,
        due_to: date | None = None,
        supplier: Annotated[str | None, Field(description="Part of the supplier name.")] = None,
        sort: Literal["due_date", "amount"] = "due_date",
        descending: bool = False,
        limit: Limit = 100,
        offset: Offset = 0,
    ) -> ListResult:
        """List payment due dates (scadenziario) of cost documents, with payment method.

        This shows when payments are due. It does not show if a payment was made: the
        "paid" checkbox of GoProfit is not used.
        """
        params = _params(DataDa=_iso(due_from), DataA=_iso(due_to))
        with tool_errors():
            page = await tables.fetch(
                app(ctx).client,
                tables.PAYMENTS,
                filters=_params(RagioneSociale=supplier),
                sort=tables.PAYMENTS.sort_columns[sort],
                descending=descending,
                offset=offset,
                limit=limit,
                params=params,
            )
        return _list_result(page)

    @mcp.tool(title="GoProfit invoices to review", annotations=READ_ONLY)
    async def goprofit_list_invoices_to_review(
        ctx: Context[AppContext], limit: Limit = 50, offset: Offset = 0
    ) -> ListResult:
        """List e-invoices from the Cassetto Fiscale that wait for a check before import."""
        with tool_errors():
            page = await tables.fetch(
                app(ctx).client, tables.INVOICES_TO_REVIEW, offset=offset, limit=limit
            )
        return _list_result(page)

    # ------------------------------------------------------------ invoices

    @mcp.tool(title="GoProfit memory (the user's notes and rules)", annotations=LOCAL_READ)
    async def goprofit_memory(
        ctx: Context[AppContext],
        file: Annotated[
            str | None,
            Field(description="A file of the index, for example 'invoices.md'. Empty: INDEX.md."),
        ] = None,
    ) -> Memory:
        """The user's memory: Markdown notes about the hotel, procedures, suppliers, rules.

        Read INDEX.md (no file) before a task. It tells which file to read for the task and
        how to update the notes. If the memory is empty, ask the user how to do the task.
        """
        settings = app(ctx).client.settings
        folder = settings.memory_path
        name = (file or MEMORY_INDEX).strip()
        if not name.endswith(".md"):
            name += ".md"
        if not MEMORY_FILE.fullmatch(name):
            raise ToolError(f"'{file}' is not a file name of the memory folder.")
        exact: list[dict[str, Any]] = []
        if name == MEMORY_INDEX:
            with tool_errors():
                exact = rules.describe(rules.load_rules(settings.auto_rules_path))
        try:
            files = sorted(path.name for path in folder.glob("*.md"))
            text: str | None = (folder / name).read_text("utf-8")
        except FileNotFoundError:
            text = None
        except OSError as error:
            raise ToolError(f"Cannot read the memory file {folder / name}: {error}") from error
        return Memory(
            folder=str(folder),
            file=name,
            exists=text is not None,
            text=text,
            files=files if folder.is_dir() else [],
            exact_rules=exact,
        )

    @mcp.tool(title="GoProfit review invoices", annotations=READ_ONLY)
    async def goprofit_review_invoices(
        ctx: Context[AppContext],
        limit: Annotated[int, Field(ge=1, le=60, description="Invoices, oldest first.")] = 30,
        history_budget: Annotated[
            int,
            Field(
                ge=0,
                le=300,
                description="Past documents to read now for the line history. "
                "The history is kept: later calls read only new documents.",
            ),
        ] = 60,
    ) -> InvoiceReview:
        """All invoices to review, each line with a proposed department and account.

        Sources: rule (an exact rule of the user, for example a meter number: always
        correct), GoProfit AI (filled in by GoProfit), history (similar lines of past
        documents, with an example and the share), supplier (usual account of the
        supplier). The period comes from GoProfit or from the supplier history.
        Changes nothing.
        """
        context = app(ctx)
        client = context.client
        with tool_errors():
            page = await tables.fetch_all(
                client, tables.INVOICES_TO_REVIEW, max_rows=MAX_SUMMARY_ROWS, descending=False
            )
            rows = page.rows[:limit]
            forms = await asyncio.gather(
                *(invoices.open_form(client, row["id"]) for row in rows if row.get("id")),
                return_exceptions=True,
            )
            opened = [f for f in forms if isinstance(f, invoices.InvoiceForm)]
            store = context.history
            synced = await history.sync(
                client,
                store,
                [f.supplier for f in opened if f.supplier],
                since=today() - timedelta(days=730),
                budget=history_budget,
            )
            matcher = history.Matcher(store.all_lines())
            auto_rules = rules.load_rules(client.settings.auto_rules_path)
            matches = await asyncio.gather(
                *(
                    rules.match_invoice(client, auto_rules, form)
                    if isinstance(form, invoices.InvoiceForm)
                    else _no_rule()
                    for form in forms
                )
            )
        result = []
        for row, form, match in zip([r for r in rows if r.get("id")], forms, matches, strict=True):
            if isinstance(form, BaseException):
                result.append(
                    {"invoice_id": row["id"], "status": "error", "error": str(form)[:200]}
                )
                continue
            result.append(history.review_form(form, matcher, store, match).summary)
        info: dict[str, Any] = {**store.counts(), "read_now": synced.read}
        if synced.unread:
            info["not_read_yet"] = synced.unread
            info["note"] = "Some past documents are not read yet. A later call reads more."
        if synced.errors:
            info["errors"] = synced.errors[:5]
        return InvoiceReview(invoices=result, total_to_review=page.total, history=info)

    @mcp.tool(title="GoProfit open invoice", annotations=READ_ONLY)
    async def goprofit_open_invoice(
        ctx: Context[AppContext],
        invoice_id: Annotated[
            int, Field(description="`id` from goprofit_list_invoices_to_review.")
        ],
        accounts_for: Annotated[
            list[str] | None,
            Field(description="Also list the accounts of these departments, for example ['Bar']."),
        ] = None,
        e_invoice: Annotated[
            bool, Field(description="Also read the e-invoice XML (notes, delivery place).")
        ] = True,
    ) -> InvoiceView:
        """Open an invoice to review in the classic GoProfit import form. Changes nothing.

        Shows each line with the department and account that GoProfit filled in. Lines
        with needs_choice=True have no account: choose one with the user's rules. The
        e-invoice notes can show the delivery place (restaurant, breakfast, bar).
        """
        client = app(ctx).client
        with tool_errors():
            form = await invoices.open_form(client, invoice_id)
            view = invoices.describe_form(form)
            accounts = None
            if accounts_for:
                if not form.lines:
                    raise GoProfitError("The invoice has no lines.")
                accounts = {}
                for name in accounts_for:
                    department = invoices.find_option(form.departments, name, "department")
                    options = await invoices.department_accounts(
                        client, form, form.lines[0], department
                    )
                    accounts[department.name] = [option.name for option in options]
            xml = None
            if e_invoice:
                xml = await invoices.open_xml(client, invoice_id)
        return InvoiceView(**view, accounts=accounts, e_invoice=xml)

    if allow_write:

        @mcp.tool(
            title="GoProfit import invoice",
            annotations=ToolAnnotations(
                read_only_hint=False,
                destructive_hint=False,
                idempotent_hint=False,
                open_world_hint=True,
            ),
        )
        async def goprofit_import_invoice(
            ctx: Context[AppContext],
            invoice_id: Annotated[
                int, Field(description="`id` from goprofit_list_invoices_to_review.")
            ],
            lines: Annotated[
                list[LineChoiceInput] | None,
                Field(
                    description="Department and account for lines. Lines that you do not "
                    "give keep the values of GoProfit."
                ),
            ] = None,
            other_lines: Annotated[
                OtherLinesInput | None,
                Field(
                    description="Department and account for every line that is not in "
                    "`lines`. Also replaces the values of GoProfit on those lines."
                ),
            ] = None,
            period_start: Annotated[
                str | None,
                Field(
                    pattern=r"^\d{4}-(0[1-9]|1[0-2])$",
                    description="First accrual month, YYYY-MM. Default: GoProfit's value.",
                ),
            ] = None,
            period_months: Annotated[
                int | None,
                Field(ge=1, le=120, description="Number of months. Default: GoProfit's value."),
            ] = None,
            use_proposals: Annotated[
                bool,
                Field(
                    description="Use the proposals of goprofit_review_invoices: rules for all "
                    "lines, history for lines without an account in GoProfit; never for "
                    "lines in `lines`. Also the supplier's usual number of months if the "
                    "period has none."
                ),
            ] = False,
            confirm: Annotated[
                bool,
                Field(
                    description="False: preview only, nothing is sent. True: import the "
                    "invoice. Use True only after the user agreed to the preview."
                ),
            ] = False,
        ) -> ImportResult:
            """Import an invoice to review as a cost document (classic GoProfit form).

            Without confirm: shows what will be saved, and problems (lines without an
            account). Show it to the user. With confirm=True: saves it in GoProfit, then
            reads the new cost document back. This changes real data.
            """
            client = app(ctx).client
            choices = [invoices.LineChoice(c.line, c.department, c.account) for c in lines or []]
            start = None
            if period_start:
                year, month = period_start.split("-")
                start = (int(year), int(month))
            context = app(ctx)
            with tool_errors():
                form = await invoices.open_form(client, invoice_id)
                proposals, default_months = None, None
                if use_proposals:
                    store = context.history
                    match = await rules.match_invoice(
                        client, rules.load_rules(client.settings.auto_rules_path), form
                    )
                    review = history.review_form(
                        form, history.Matcher(store.all_lines()), store, match
                    )
                    proposals, default_months = review.proposals, review.default_months
                    given = {choice.line for choice in choices}
                    if other_lines is None:
                        choices += [
                            choice
                            for number, choice in review.rule_choices.items()
                            if number not in given
                        ]
                prepared = await invoices.prepare_import(
                    client,
                    invoice_id,
                    choices,
                    start,
                    period_months,
                    (other_lines.department, other_lines.account) if other_lines else None,
                    proposals=proposals,
                    default_months=default_months,
                    form=form,
                )
            form = prepared.form
            result = ImportResult(
                status="preview",
                invoice_id=invoice_id,
                supplier=form.supplier,
                document=form.document(),
                period=invoices.period_of(prepared.fields),
                lines=prepared.lines,
                changes=prepared.document_changes,
                problems=prepared.problems,
                message="Preview: nothing was sent. Show it to the user. Call again with "
                "confirm=True after the user agrees.",
            )
            if not confirm:
                return result
            if prepared.problems:
                raise ToolError("Not imported: " + " ".join(prepared.problems))

            entry = {
                "tool": "goprofit_import_invoice",
                "invoice_id": invoice_id,
                "supplier": form.supplier,
                "document": form.document(),
                "changes": prepared.changes,
            }
            with tool_errors():
                try:
                    response = await client.post_form(
                        invoices.MOVEMENTS, prepared.fields, write=True
                    )
                    reply = parse_json(response)
                except Exception as error:
                    append_audit(client.settings.audit_path, {**entry, "error": str(error)})
                    raise
                append_audit(client.settings.audit_path, {**entry, "reply": reply})
                if not reply.get("success"):
                    raise GoProfitError(
                        f"GoProfit did not import the invoice: {invoices.save_error(reply)}"
                    )
                review = await tables.fetch_all(
                    client, tables.INVOICES_TO_REVIEW, max_rows=MAX_SUMMARY_ROWS
                )
                number = form.document()["number"]
                costs = await tables.fetch(client, tables.COSTS, search=number or "", limit=20)
            documents = [
                _compact(row)
                for row in costs.rows
                if row.get("document_number") == number
                and (row.get("invoice_file_id") in (invoice_id, None))
            ]
            await _remember(context, documents, form.supplier)
            return result.model_copy(
                update={
                    "status": "imported",
                    "message": "Imported. Check the cost document below.",
                    "cost_documents": documents,
                    "still_to_review": any(row.get("id") == invoice_id for row in review.rows),
                }
            )

        @mcp.tool(
            title="GoProfit add manual cost",
            annotations=ToolAnnotations(
                read_only_hint=False,
                destructive_hint=False,
                idempotent_hint=False,
                open_world_hint=True,
            ),
        )
        async def goprofit_add_manual_cost(
            ctx: Context[AppContext],
            supplier: Annotated[
                str,
                Field(description="Supplier name, for example 'Staff Bar'. Part is enough."),
            ],
            description: Annotated[
                str, Field(description="Line text, for example 'stipendi novembre'.")
            ],
            amount: Annotated[float, Field(gt=0, description="Net amount (imponibile).")],
            period_start: Annotated[
                str,
                Field(
                    pattern=r"^\d{4}-(0[1-9]|1[0-2])$",
                    description="First accrual month (competenza), YYYY-MM.",
                ),
            ],
            period_months: Annotated[int, Field(ge=1, le=120, description="Number of months.")] = 1,
            document_date: Annotated[
                date | None, Field(description="Document date. Default: today.")
            ] = None,
            parts: Annotated[
                list[PartInput] | None,
                Field(
                    description="Department and account. Default: GoProfit's usual choice "
                    "for the supplier. More parts: parts with a fixed `amount`, and parts "
                    "without amount that share the rest (`percent`, total 100). Copy the "
                    "parts of previous_document."
                ),
            ] = None,
            draft_id: Annotated[
                int | None,
                Field(
                    description="Only after an error that gives a draft id: save that draft "
                    "instead of making a new one."
                ),
            ] = None,
            confirm: Annotated[
                bool,
                Field(
                    description="False: preview only, nothing is sent. True: save the "
                    "document. Use True only after the user agreed to the preview."
                ),
            ] = False,
        ) -> ManualCostResult:
            """Add a manual cost document (Movimento Passivo - Manuale) with one line.

            Use it for monthly payroll: one document per staff supplier and
            month. Look at previous_document and do it the same way.
            Without confirm: shows what will be saved, the previous document of the
            supplier, and documents already entered for the month. With confirm=True:
            saves it in GoProfit, then reads the new document back. This changes real
            data.
            """
            context = app(ctx)
            client = context.client
            year, month = (int(part) for part in period_start.split("-"))
            request = manual.ManualRequest(
                supplier=supplier,
                description=description,
                amount=round(amount, 2),
                document_date=document_date or date.today(),
                period_start=(year, month),
                period_months=period_months,
                parts=[
                    manual.PartRequest(p.department, p.account, p.amount, p.percent)
                    for p in parts or []
                ],
            )
            problems = manual.check_request(request)
            with tool_errors():
                found = await manual.find_supplier(client, supplier)
                request.supplier = found.name
                lines_page = await manual.open_lines_form(client, found.id)
                resolved = None
                if request.parts and not problems:
                    _, resolved_parts = await manual.resolve_parts(
                        client,
                        request,
                        supplier_id=found.id,
                        bac=manual.bac_of(lines_page.get("TipoCosto")),
                    )
                    resolved = [manual.describe_part(p) for p in resolved_parts]
                previous = await manual.previous_document(client, found)
                existing = await manual.existing_documents(client, found, (year, month))
            result = ManualCostResult(
                status="preview",
                supplier=found.name,
                document={
                    "date": request.document_date.isoformat(),
                    "description": description,
                    "amount": request.amount,
                },
                period={"start": period_start, "months": period_months},
                parts=resolved,
                previous_document=previous,
                already_entered=[_compact(row) for row in existing],
                problems=problems,
                message="Preview: nothing was sent. Show it to the user. Call again with "
                "confirm=True after the user agrees.",
            )
            if not confirm:
                return result
            if problems:
                raise ToolError("Not saved: " + " ".join(problems))

            with tool_errors():
                saved = await manual.submit(
                    client,
                    request,
                    found,
                    lambda entry: append_audit(client.settings.audit_path, entry),
                    draft_id=draft_id,
                )
                costs = await tables.fetch(
                    client,
                    tables.COSTS,
                    filters={"RagioneSociale": found.name},
                    params={"DataDocumentoDa": request.document_date.isoformat()},
                    limit=20,
                )
            start = f"{year:04d}-{month:02d}"
            documents = [
                _compact(row)
                for row in costs.rows
                if row.get("supplier") == found.name
                and row.get("period_start") == start
                and round(row.get("net_amount") or 0, 2) == request.amount
                and not any(row.get("id") == old.get("id") for old in existing)
            ]
            await _remember(context, documents, found.name)
            return result.model_copy(
                update={
                    "status": "saved",
                    "parts": saved.parts,
                    "message": "Saved. Check the cost document below."
                    if documents
                    else "Saved, but the new document is not in the list yet. Check it later "
                    "with goprofit_list_costs.",
                    "cost_documents": documents,
                }
            )

    return mcp


mcp = create_server()
