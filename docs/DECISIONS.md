# Decisions

## D1. Python, uv and the official MCP SDK v2

Python with `uv`, as for other projects. `mcp` 2.x (`MCPServer`) is the current SDK. It
serves both MCP protocol versions (2025 and 2026-07-28) over stdio.

## D2. httpx2 for HTTP

`mcp` 2.x already depends on `httpx2` (the maintained fork of `httpx`). We use it too, so
there is one HTTP library. Tests use `httpx2.MockTransport`, so no `respx`.

## D3. Act like the browser

No public API exists. `/api/` returns 403 and is probably for PMS partners. The client
sends the same requests as the web pages: multipart form bodies (like `FormData`),
`X-Requested-With: XMLHttpRequest` on AJAX calls, and a desktop browser user agent.

## D4. Map the app with a script first

`goprofit-mcp discover` opens the pages after login (GET only, unsafe links skipped),
saves HTML and JS, and lists endpoints and `Azione` values. A browser HAR capture can add
the calls that only run after user actions. We write `docs/API.md` from these, then the
tools.

## D5. Email 2FA through the chat

The server cannot read the email code. When a code is needed, the tool error tells the
model to ask the user and call `goprofit_login_verify`. The CLI has the same flow
(`login`, then `login --code`). Each step is a separate call because the pending login is
in the state file.

Options for later:
- MCP elicitation (`Resolve` in SDK v2) to ask for the code in the host UI, if the host
  supports it.
- Read the code from the mailbox over IMAP (optional settings).

## D6. Read only first, writes behind a guard

Phase 1 has read tools only. The client already has a `write=True` flag that is blocked
unless `GOPROFIT_ALLOW_WRITE=true`. Write tools will also need `confirm=True`. See SPECS.

## D7. Session file outside the project

`$XDG_STATE_HOME/goprofit-mcp/session.json`, mode 600. The password is never written to it.

## D8. Keepalive instead of frequent codes

GoProfit ends a session after 24 idle minutes, and each new login needs an email code.
The web app has a keepalive call (`upd_remaining_seconds`). We use it every 10 minutes
while `serve` runs, and in the optional `keepalive` command. Keepalive never starts a
login, so it never sends an email.

## D9. Read the JSON endpoints, not the HTML

Lists use the bootstrap-table data URLs (JSON). Reports use the `getData()` array in the
report page and we sum the tree ourselves. HTML parsing is only for the report form and
for cell values. This is faster and breaks less when the layout changes.

## D10. Always send the search

GoProfit keeps the last `search` of each list in the session. A test showed that it is per
session, not per user: a search of the AI does not show in the user's browser. So we only
send all list parameters (also an empty search) and do not clear the search afterwards.

## D11. Read report options from the form

Report ids (for example 42 = Sommario), department ids and the property field
(`id_strutture_<id>`) come from the report form, not from constants. Other accounts and
chains with more properties can have other ids.

## D13. KPIs come from GoProfit, not from the model

In a test, the model computed "cost per meal" itself. It mixed the restaurant and the
breakfast and used only food costs. Its value was about a fifth of GoProfit's CostPAC.
The report page has GoProfit's own KPIs and dashboard. `goprofit_kpis` returns them, the
server instructions tell the model not to compute KPIs, and a glossary maps the words of
the users (costo pasto, coperto) to GoProfit acronyms.

With a comparison, the dashboard shows only changes. So the tool loads two pages (no
comparison, and comparison). The JSON endpoint `reportpivot_json_indici` did not work.

## D14. Outlets

A department report mixes its outlets (Ristorante, Colazione, Bar), and KPIs per guest
are then not useful. Both report tools take `outlets`. Names are resolved with
GoProfit's own helper (`get_ReportSelectReparti`), so other accounts work.

## D15. Data completeness before conclusions

In a test, the model explained a better result of November, but the payroll of November
was not entered yet. `goprofit_data_status` shows, for each month, what is entered and
flags gaps. The server instructions tell the model to call it before it explains a recent
month.

## D16. Hints, tuned on real data

The checks give hints, not errors. A rule "period longer than 2 years" gave many false
hints: equipment is spread over 3 to 10 years. The real error that we saw was an
insurance with "12 Anni" where the supplier's other documents had "1 Anni". So the rules
are: exactly 12 years, and long periods only for suppliers that also have yearly
documents, grouped by supplier.

## D17. Protect the GoProfit server

The model can call many tools in parallel. The client sends at most 2 requests at the
same time and retries reads only for network errors and 502-504. Writes are never retried.

## D18. Cost lines from the GoProfit search

The report drill-down links show that the cost search can group documents by accrual
month, department and account. It answers "which documents make up this cost" and "where
is this booked". The links are only on some report rows, so the tool builds the search
itself. The totals match the report.

## D19. Partial pages are marked

In a test, the model added up one page of the revenue list and found
false problems ("August revenue is too low"). Now a partial page has a `note`, and the
revenue list has `summarize=True`, like the cost tools.

## D20. Only the features that the account uses

The tools do not offer GoProfit features that have no data in this account. The AI must
not answer from empty data (for example "all payments are unpaid"). Checked on real data:

- Payments: the paid checkbox (never set in a full year), bank, installment notes.
- Suppliers: auto approve, bank, payment type (never set). Default split: about 2% of
  the suppliers.
- Comparisons with budgets 1-3 and historic data 1-3: empty for 2024-2026.
- Consumption data (kWh, m³) and external labour cost: none.

One property only: no support for chains.

If the account starts to use one of these features, add it again (the endpoints are in
API.md).

## D21. Invoice import with the classic form

The user always uses the classic form ("Inserimento Classico"). The quick AI form shows
less and has other fields. We open the classic form directly with the link of the quick
form (`check_aggiungi_..._cassetto`). The user checked that opening it changes nothing,
so the read tools can open it.

We do not build the POST from a list of known fields. We read all fields from the page
like the browser and change only what the user chose. New fields in GoProfit then still
go through with their default values. One real import was used to check that the result
is equal to the browser POST.

## D22. Behave like the browser for line flags

Lines that GoProfit AI fills in have `CostiFissi=1`. When the user picks an account, the
page takes the flags of the account (`getAttConto`), often `0`. The account does not use
fixed and variable costs, so we keep the browser behaviour (user decision).

## D23. One invoice at a time, rules from the user

The import tool does one invoice per call, and it needs `confirm=True` after a preview.
The rules (which supplier or product goes to which department and account) are in a file
of the user (`rules.md`, outside git: it has real supplier names). The model reads it with
`goprofit_invoice_rules`. Changed by D30: memory folder, `goprofit_memory`.

## D24. Line history on this computer

The first import showed the cost: the model read more than a hundred documents to find
how batteries were booked. GoProfit has no search by line text, and GoProfit AI knows only the same
product text. So the server keeps a copy of past lines (SQLite in the state folder,
outside git) and finds similar text itself. The model gets a proposal with a reason, not
the raw documents.

The copy is filled one supplier at a time, when its invoices are reviewed, with a
budget per call (MCP host timeout). The CLI fills it for many suppliers at one time.
Changes to old documents after they were read are not seen. This is acceptable: the
history is for proposals, not for reports.

## D25. Simple matching, strict confidence

IDF-weighted word matching is enough for product titles, has no dependencies and is
easy to explain ("like 'Pile AAA confezione 40', 80% of 8 similar lines"). One shared word
("Rimborso") is not enough for a confident proposal. Tuned on real lines: a new battery
invoice gets the account that the user chose, without its own import in the history.

## D26. Exact rules in the server

Some bookings follow a fixed key in the e-invoice, for example the meter number
(POD/PDR) of utility bills: one account per meter. The model does not need to think
about them, and the history cannot learn them (all meters have the same line texts).
`rules.toml` holds these rules; the server applies them in the review and the import.
Free text rules stay in the Markdown memory for the model (D30). Checked on one year of utility
invoices before the first use.

## D27. Summaries get all rows in one request

GoProfit paging is not stable when rows have the same sort value. In a test, the revenue
summary of one year missed some rows, and one month showed a small part of its real
value. A sort on a
unique id is not possible for all lists (unknown columns are ignored). GoProfit accepts a
large `limit`, so `fetch_all` sends one request and checks the count against `total`.
Lists with `offset` keep the problem; their `note` says so.

## D28. Summaries show the rest as "other"

Summary lists (accounts, suppliers, departments) were cut to the top 25 without a note,
so the model took them as complete. Now each cut list ends with one `other` item, the
lists add up to the total, and a `note` says how many items there are. `top` sets the
length.

## D29. Manual documents: the browser steps, and the draft id

A manual cost document needs three posts. The second one makes a draft in GoProfit
before the document exists. We keep all browser steps (D3) instead of a shortcut. If a
step after the draft fails, the error gives the draft id, and `draft_id` saves that
draft. So a second call does not make a second draft. The preview reads only: it
resolves names with `id_fatture_righe=0`, which GoProfit accepts.

Fixed parts and percent parts of the rest copy how the user splits payroll between
departments in the browser (for example two fixed parts, and the rest 50/50 on two other
departments). The preview shows the parts of the last document, so the model can copy
them.

## D30. Memory: Markdown files with an index

The notes of the user (rules, procedures) were in one file, `rules.md`. With more tasks,
the model reads all of it each time, and procedures were outside the server (payroll was
in a private note of the repo). Now the memory is a folder of Markdown files with an
index (`INDEX.md`). The model reads the index, then only the file of the task.

Simple files, not a database or a write tool: the user reads and changes them, and the
model edits them with its own file tools. The index tells the model how to add a rule.
`goprofit_memory` reads one file by name, never a path out of the folder. `rules.toml`
stays in the same folder, because the server applies it (D26).

## D12. Discovery opens read actions only

Some deletes are GET links. `discover` opens a link with an `Azione` only if the action
name starts with a read prefix (`elenco`, `form`, `ricerca`, ...). It never opens links
with words like `elimina`, `export`, `logout`, `aggiungi`.
