# Specifications

## Goal

A local MCP server (stdio) that gives an AI assistant access to a GoProfit account.
GoProfit has no public API. The server acts like the browser and calls the internal
endpoints of the web app.

Phase 1: read-only tools. Phase 2: write tools, behind a guard.

## Components

| Module | Job |
| --- | --- |
| `config.py` | Settings from env vars and `.env` files (`GOPROFIT_` prefix). |
| `state.py` | Session file: cookies, home URL, pending 2FA fields. Mode 600, folder 700. |
| `client.py` | Login, 2FA, session reuse, new login when the session ends, keepalive, write guard. |
| `html.py` | HTML helpers (form fields, plain text). |
| `parse.py` | Value converters: Italian amounts and dates, HTML cells, ids, JS data arrays. |
| `tables.py` | Lists (bootstrap-table JSON): fetch, paging, search reset, row converters. |
| `reports.py` | Report options, outlets, KPI catalogue, report request and data, P&L tree, cache. |
| `dashboard.py` | KPI dashboard tables of a report page: parse, number formats, merge values and changes. |
| `checks.py` | Data status per month (what is entered) and data checks (documents that look wrong). |
| `allocations.py` | Cost lines (cost search "Dati Raggruppati"): departments, parameters, summary. |
| `invoices.py` | Invoice import: classic form, e-invoice view, accounts, preview and form fields. |
| `manual.py` | Manual cost documents (payroll): supplier, line, draft, parts, save. |
| `history.py` | Line history (SQLite): read past documents, similar lines, proposals, review. |
| `rules.py` | Exact rules (`rules.toml`): supplier and e-invoice text → department and account. |
| `selftest.py` | Read-only check of every endpoint (`goprofit-mcp selftest`). |
| `discover.py` | Development tool: maps pages, scripts, endpoints, `Azione` values and tables. |
| `server.py` | MCP server (`MCPServer`, SDK v2). Tools and server instructions. |
| `cli.py` | `serve`, `login`, `status`, `logout`, `keepalive`, `selftest`, `history`, `discover`. |

## Settings

| Variable | Default | Use |
| --- | --- | --- |
| `GOPROFIT_USERNAME` | none | Login username. |
| `GOPROFIT_PASSWORD` | none | Login password. Never written to the state file. |
| `GOPROFIT_BASE_URL` | `https://goprofit.cloud` | App URL. |
| `GOPROFIT_STATE_DIR` | `$XDG_STATE_HOME/goprofit-mcp` | Session file folder. |
| `GOPROFIT_ALLOW_WRITE` | `false` | Allow requests marked `write=True`, and show the write tools. |
| `GOPROFIT_MEMORY_DIR` | `<state dir>/memory` | The user's memory: Markdown notes and `rules.toml`. |
| `GOPROFIT_TIMEOUT` | `30` | HTTP timeout in seconds. |
| `GOPROFIT_CODE_RESEND_AFTER` | `600` | Seconds before a new email code can be requested. |
| `GOPROFIT_KEEPALIVE_INTERVAL` | `600` | Seconds between keepalive calls in `serve`. `0` = off. |
| `GOPROFIT_MAX_CONCURRENCY` | `2` | Requests sent to GoProfit at the same time. |

Files read, low to high priority: `$XDG_CONFIG_HOME/goprofit-mcp/config.env`, `./.env`,
then the environment.

## Login flow

See `docs/API.md` for the request fields.

1. `GET /login`. Read the hidden fields of `form_login` and `form_2factor`, and the
   element id to field name map of `form_2factor`.
2. `POST /panelbs4dev/lib/login3.php` with `Azione=login`, username and password.
   - `dest_url` in the reply: logged in.
   - `div_mostrare` has `div_login_codice`: GoProfit sent an email code. Copy
     `parametri_settare` (keyed by element id) into the 2FA fields (keyed by name).
     Save them as `pending_2fa`.
   - `div_mostrare` has `div_updatepass`: password expired. Error.
   - `success: false`: error with `messaggio_errore` as plain text.
3. `POST` the same endpoint with `Azione=login_2factor`, the saved fields and `2factcode`.
   `dest_url` in the reply: logged in.
4. `GET dest_url`, like the browser. Without it, the first request of the new session
   gets a wrong page (no report form, HTML instead of JSON).

A pending code is used again for `GOPROFIT_CODE_RESEND_AFTER` seconds. This prevents a
new email for each tool call.

## Session handling

- GoProfit ends a session after 1440 s (24 min) without requests.
- Keepalive: `POST /panelbs4dev/api/Session.php` `Azione=upd_remaining_seconds`. `serve`
  calls it every `GOPROFIT_KEEPALIVE_INTERVAL` seconds. `goprofit-mcp keepalive` does the
  same as a separate process. Keepalive never starts a login (no surprise emails).
- Live check: `Azione=get_remaining_seconds` (does not reset the timer).
- The state file is shared. Before a request, a process loads the file again if it is newer
  (`updated_at`). So a login with the CLI works in a running MCP server, and the code can be
  given to another process than the one that asked for it.
- Cookies are saved when they change.
- A response is a "login page" if: the final host is not the app host, the path ends with
  `/login`, or the HTML contains `id="form_login"`.
- On a login page: log in again one time, then send the request again. If a code is
  needed, raise `TwoFactorRequired`. The MCP tool shows it to the model, and the model
  asks the user for the code.
- A different `GOPROFIT_USERNAME` discards the saved session.

## Write guard

- Every client call that can change data must use `write=True`.
- `write=True` with `GOPROFIT_ALLOW_WRITE=false` raises `WriteNotAllowed` before any
  network request.
- Write tools exist only when writes are on (setting read when the server starts).
- Each write tool has `confirm: bool = False`. Without `confirm`, the tool returns a
  preview and sends no write. With `confirm=True`, it sends one time, then reads the
  result back.
- Each write that is tried goes to the audit log `<state dir>/audit.jsonl` (mode 600):
  time, tool, invoice, changed fields, GoProfit reply or error. No password, no cookies.

## Invoice import

1. `goprofit_open_invoice` opens the classic form (GET, changes nothing) and the e-invoice
   view. It shows the lines with the department and account of GoProfit, and what is
   missing (lines without an account, period without a length).
2. `goprofit_import_invoice` opens the form again, applies `lines` (line number,
   department, account), `other_lines`, `period_start` and `period_months`:
   - Names match without case. An account can be `Group -> Account` or only the account
     if it is unique in the department. Unknown names: error with the choices.
   - Accounts of a department come from `getSelectConti`. If the account changes, the
     flags come from `getAttConto` (as in the browser). `s_AI` stays `ai` only if the
     account is an AI suggestion of the line.
   - The line amounts are computed like the page JS.
   - Problems (no account, no period length or start) block `confirm`.
   - Lines split in more than one part are not supported: do them in the browser.
3. `use_proposals=True` applies the history proposals to lines without an account in
   GoProfit and not in `lines`, and the supplier's usual months if the period has none.
4. With `confirm=True`: POST of all fields in page order. `success: false` → error with
   the field messages. Then it reads the review list and the cost documents, and adds
   the new document to the line history.

## Manual cost documents

`goprofit_add_manual_cost` makes a "Movimento Passivo - Manuale" with one line, like the
browser (see `docs/API.md`). Used for monthly payroll.

- Input: supplier (name, no case; part of the name if unique), description, amount
  (net), `period_start` (`YYYY-MM`), `period_months` (default 1), `document_date`
  (default today), `parts`.
- `parts`: none = the supplier's usual department and account (GoProfit's choice). One
  part = that department and account. More parts (at most 8): parts with a fixed
  `amount`, and parts without amount that share the rest by `percent` (total 100; one
  such part alone gets 100). The percent amounts are computed like the page: rounded to
  cents, the last one gets the rounding difference.
- Order in the form: the percent parts first (the first one uses the part of the draft),
  then the fixed parts. Each new part comes from `getHTMLRowRipartizioniSingoliArticoli`:
  the first key from the add button, the next ones from `NuovaChiave`.
- Preview (reads only): the supplier, the resolved parts and amounts, the newest document
  of the supplier (`previous_document`, with its parts), the documents of the supplier
  that start in the same month (`already_entered`), problems.
- `confirm=True`, three writes: the supplier step, the line step (GoProfit makes a draft),
  then the save of the classic form. Each one goes to the audit log with its `step`.
  Before the save, the draft is checked: one line, the same amount, the period year in
  the form. A problem stops before the save. The error gives the draft id.
- `draft_id`: save an existing draft (made by an earlier call that stopped). Only the
  save is sent.
- After the save: the cost list of the supplier from the document date. The new document
  has the period start and the amount of the request.

## Line history and review

File `<state dir>/history.sqlite` (mode 600, real data). Tables: `documents` (id,
supplier, date, number, period), `lines` (document, description, department, account,
percent), `suppliers` (last listing time, document ids).

- Sync of a supplier: the cost list (`RagioneSociale` filter, last 24 months, at most 400
  documents, exact name) gives the documents and their period. The list is used again
  for 15 minutes. Then the edit page of each document that is not read yet, newest
  first. Each document is read one time.
- `sync(budget)` shares the budget between the suppliers (round robin). Errors of one
  page do not stop the others.
- Matching: words in lower case, without stop words and numbers, a short stem (`pile`,
  `pila` → `pil`). Score: IDF-weighted cosine. Words that no past line has are left
  out of the query. Same supplier: score × 1.25. Lines with a score of 0.25 or more
  vote for their department and account (score × percent).
- Proposal: the account with the most votes, its share, an example line. Confident if
  the share ≥ 0.75, the best score ≥ 0.45 and the best line shares ≥ 2 words. Without
  similar lines: the usual account of the supplier, if ≥ 80% of its lines (at least 3
  documents) use it.
- Period: the most common length and start offset of the supplier's documents. Used
  only if GoProfit has no length.
- `goprofit_review_invoices`: the invoices to review (oldest first), sync with
  `history_budget` (default 60), one entry per invoice. Status: `ready`, `check` (low
  confidence, `history_says` differs from GoProfit AI, uncertain period), `needs_choice`.
  Lines with the same department, account and source are grouped.
- Exact rules: `<memory dir>/rules.toml`. Each `[[rule]]`
  has `name`, `supplier` (part of the name), `text` (regex, no case, in the plain text of
  the e-invoice view), `department`, `account`. The review reads the e-invoice only for
  invoices of a supplier with a `text` rule. A matching rule sets all lines (source
  `rule`), also lines of GoProfit AI. `lines` of the import still win. Rules with
  different accounts that all match: no rule, status `check` or worse, `rule_note`.
- CLI `goprofit-mcp history [--supplier NAME] [--all] [--months 24] [--budget 2000]`:
  fill the history before the first review.

## Requests

- At most `GOPROFIT_MAX_CONCURRENCY` requests run at the same time (also when the model
  calls tools in parallel).
- Reads are retried 2 times (after 1 s and 3 s) on network errors and HTTP 502, 503,
  504. Writes are never retried: GoProfit may have saved them before the error.

## Lists

- Every call sends `search`, `filter`, `sort`, `order`, `offset`, `limit` (max 200).
- `search` is sticky in the GoProfit session, so every call sends it, also when empty.
  The user's browser has its own session and does not see it.
- Rows are converted to English keys, numbers, ISO dates and plain text. Empty values are
  left out of the tool result.
- The date of a cost document is `document_date` in all tools. Manual documents have no
  `document_number`.
- Cost rows also have `period_start` (`YYYY-MM`) and `period_months`, read from the period
  text (`da Inizio Ottobre 2026 per 1.0 Mesi`, `... per 5 Anni`, `Dal dd/mm/yyyy al
  dd/mm/yyyy`). `Impostata per Singoli Articoli` (each line has its own period) gives no
  values.
- Paging is not stable. When many rows have the same value in the sort column (for
  example the year), the order changes between requests, so pages overlap and some rows
  are on no page. A sort on an unknown column is ignored, so a unique sort is not
  possible for all lists.
- `fetch_all` (for summaries) gets all rows in one request (`limit` = max + 1). Limit:
  20000 rows. Error if GoProfit sends fewer rows than its `total`.
- A list request that gets HTML instead of JSON is sent again one time. The report form
  too.
- A result that is only one page has a `note`: do not add up these rows. Tools that the
  model uses for totals have `summarize=True` (costs, revenue, cost lines).

## Cost lines

- `goprofit_cost_lines`: the cost search by accrual month. Parameters: period (year,
  start month, months), departments (names from the search form, resolved to
  `id_reparti_<id>`), and filters on account, supplier, document number, plus `search`.
- Default sort: value ascending, so the biggest costs come first (costs are negative).
- `summarize=True`: totals by month, department, account and supplier. The totals use
  all lines. The department, account and supplier lists have the `top` biggest items
  (default 25), then one `other` item, so each list adds up to the total.

## Reports

- Options (reports, departments, years, property fields) come from the form on
  `/gest/report.php`, so other accounts with other ids work.
- Flow: POST the fields (`Azione=checkformpivot`), GET `url_location`, read `getData()`.
- The tree: sum of the leaves per path prefix. `depth` levels from the root or from the
  first node that matches `branch`. Optional per month. Max 400 nodes per result.
- Columns: years (newest first) and `delta`.
- `compare_with`: none, previous year, 2 or 3 years before. No budgets and no historic
  data (not used, see DECISIONS D20).
- Outlets: department reports take `outlets` (names). They become `id_reparti_<id>`
  fields. The ids come from `get_ReportSelectReparti` (cached).
- Cache: 10 minutes, 12 reports, per server process. The outlet lists and the KPI
  catalogue are cached too.

## KPIs (dashboard)

- `goprofit_kpis` loads the report page with `confrontacon=0` (values). With
  `compare_with`, it also loads the page with the comparison (changes). Both are in the
  report cache, so a `goprofit_report` call for the same period uses them too.
- Each row: `values`, `pct_of_revenue`, `change`, `change_pct`, and `description` for
  KPIs (from the KPI catalogue). Columns: `YYYY-MM`, `average`, `weighted_average`,
  `total`, `period` (transposed tables).
- Rows only on the comparison page are left out. `Giorni Apertura` gets no change. Rows
  that are all zero (features not used, for example external labour cost) are left out.
- `by_month` default: on for 3 months or less. Off keeps only the summary columns, so a
  full year of the Sommario stays at about 12 KB.
- Costs are positive here, as on the GoProfit page.

## Data status and checks

`goprofit_data_status(year)`, about 5 s:

- Labour cost per month: payroll documents (`TipoCosto` contains `Lavoro`) with a document
  date from 1 January to 31 March of the next year, spread evenly over their period.
- Revenue per month: revenue entries of the year. Occupancy: number of occupancy values.
- Flags (hints, not errors): current month in progress; revenue but no payroll; fewer
  payroll documents than 60% of the usual (median) count; payroll but no revenue; revenue
  but no occupancy data; fewer occupancy values than 60% of the usual count. A closed month
  (no data at all) gets no flag.
- Also: invoices to review (count, oldest), date of the latest cost document.

`goprofit_check_data(date_from, date_to)`, default the last 90 days (about 15 s), at most
one year (about 75 s):

- `period_12_years`: period of exactly 12 years. Probably 12 months.
- `period_differs_from_supplier`: periods of 24 months or more from a supplier whose other
  documents (the last 100) use exactly 1 year. Grouped by supplier. Equipment from a
  supplier of monthly invoices is not flagged.
- `period_far_from_date`: period starts more than 12 months from the document date.
- `negative_amount`: negative amount on a document that is not a credit note.
- `possible_duplicate`: same supplier (or VAT id) and document number.
- `invoice_waiting_review`: e-invoice older than 30 days, still in the review list.

## Self test

`goprofit-mcp selftest` needs a saved session and never logs in. It checks: session,
report options, outlets, a one-month Sommario report (rows and the `totals` section), KPI
catalogue, and one row of every list (the main fields must be read). Exit code 1 if a
check fails. It also checks the cost search (one month).

## MCP tools

| Tool | Read only | Job |
| --- | --- | --- |
| `goprofit_status` | yes | Login state and live session time. Never logs in. |
| `goprofit_login` | no | Login step 1. Can send an email code. |
| `goprofit_login_verify` | no | Login step 2 with the email code. |
| `goprofit_report_options` | yes | Reports, departments, years, compare options, outlets of a report. |
| `goprofit_report` | yes | USALI P&L tree with comparison. |
| `goprofit_kpis` | yes | GoProfit dashboard: KPIs, totals, occupancy, labour %, top 10 lists. |
| `goprofit_data_status` | yes | What is entered per month, and what looks missing. |
| `goprofit_check_data` | yes | Cost documents that look wrong. |
| `goprofit_cost_lines` | yes | Where costs are booked: lines by month, department, account. |
| `goprofit_list_costs` | yes | Cost documents with filters. |
| `goprofit_summarize_costs` | yes | Cost totals by month, cost type, supplier. |
| `goprofit_list_revenue` | yes | Monthly revenue by department and account. `summarize` for totals. |
| `goprofit_list_occupancy` | yes | Occupancy and consumption data by month. |
| `goprofit_list_suppliers` | yes | Suppliers. |
| `goprofit_list_payments` | yes | Payment due dates and payment method. Not the paid status. |
| `goprofit_list_invoices_to_review` | yes | Cassetto Fiscale invoices to check. |
| `goprofit_memory` | yes | The user's memory: `INDEX.md`, or one Markdown file of the memory folder. With the index: the exact rules. |
| `goprofit_review_invoices` | yes | All invoices to review with proposals from GoProfit AI and the line history. |
| `goprofit_open_invoice` | yes | One invoice: lines, GoProfit choices, missing data, e-invoice notes. |
| `goprofit_import_invoice` | no | Only when writes are on. Preview, then import with `confirm=True`. |
| `goprofit_add_manual_cost` | no | Only when writes are on. Manual cost document (payroll). Preview, then `confirm=True`. |

Errors: `GoProfitError` and HTTP errors become `ToolError`, so the model reads the message.

## Tests

- `uv run pytest`. A fake GoProfit (`httpx2.MockTransport`) in `tests/conftest.py`.
- Only sample data in tests and fixtures. Real captures stay in `capture/` (git ignores it).
