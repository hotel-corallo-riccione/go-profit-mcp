# Changelog

## Unreleased

- License: GNU AGPL 3.0 or later.
- Project setup: Python package, `uv`, MCP SDK v2.
- Login to GoProfit with the email code (2FA). The session is saved and used again.
- New login when the GoProfit session ends.
- Keepalive: the session stays active while the server runs. New command `keepalive`.
- The MCP server, the CLI and `keepalive` share one session.
- Write guard: changes to GoProfit data are blocked unless `GOPROFIT_ALLOW_WRITE=true`.
- Read tools:
  - `goprofit_report` and `goprofit_report_options`: profit and loss (USALI) by
    department, with comparison to other years or budgets.
  - `goprofit_list_costs` and `goprofit_summarize_costs`: cost documents and totals.
  - `goprofit_list_revenue`, `goprofit_list_occupancy`, `goprofit_list_suppliers`,
    `goprofit_list_payments`, `goprofit_list_invoices_to_review`.
  - `goprofit_kpis`: GoProfit's own dashboard for a period: KPIs (for example cost per
    guest, food cost per guest, RevPAR), totals, results by month, break-even point,
    occupancy data, profit by department, labour cost, top 10 costs and suppliers. With
    the change against another year or a budget.
  - Reports and KPIs for one outlet of a department (for example one restaurant).
  - `goprofit_data_status`: what is entered for each month (revenue, payroll, occupancy),
    with hints when data looks missing.
  - `goprofit_check_data`: cost documents that look wrong (for example a period of 12
    years, possible duplicates, old invoices to review).
  - `goprofit_cost_lines`: where costs are booked (month, department, account), with
    totals. Shows which documents make up a cost of the report.
  - Revenue totals by month, department and account (`summarize`).
  - A list result that is only one page says so, so that the assistant does not add up
    a part of the rows.
  - Cost documents now show the start and length of their period.
  - `refresh` option for reports and KPIs, to skip the cache.
- Server instructions with a glossary of Italian terms (costo pasto, coperto, presenze).
- Command `selftest`: checks that the GoProfit pages still work (read only).
- At most 2 requests to GoProfit at the same time. Reads are tried again after a network
  error.
- Other MCP tools: `goprofit_status`, `goprofit_login`, `goprofit_login_verify`.
- Removed the features that are not used in GoProfit (paid status of payments,
  comparisons with budgets and historic data, empty supplier fields), so that the
  assistant does not answer from empty data.
- Commands: `serve`, `login`, `status`, `logout`, `keepalive`, `discover`.
- Invoice import (first write):
  - `goprofit_open_invoice`: one invoice to review with its lines, the department and
    account that GoProfit chose, what is missing, and the e-invoice notes (orders,
    delivery notes, delivery address).
  - `goprofit_import_invoice`: imports the invoice with the classic GoProfit form. First
    a preview, then the import with `confirm=True`. Only when writes are on.
  - `goprofit_memory`: the assistant's memory. Markdown files with an index
    (`INDEX.md`) in `<state dir>/memory/`: one file for each task (for example invoices,
    payroll). Setting `GOPROFIT_MEMORY_DIR`.
  - Audit log of the writes in `audit.jsonl`.
  - `goprofit_review_invoices`: all invoices to review in one call. Each line has a
    proposed department and account (from GoProfit AI or from similar past lines) with
    the reason, and the period. Lines with the same booking are grouped.
  - Line history: the server keeps a copy of past invoice lines on this computer to
    find similar products. New command `history` fills it.
  - `goprofit_import_invoice` can use these proposals (`use_proposals`).
  - Exact rules (`memory/rules.toml`): for example the meter number of a utility bill gives the
    account. The server applies them by itself.
- README: set up for pi, Claude Code and Claude Desktop.
- Summaries get all rows in one request (max 20000) and stop with an error if rows are
  missing.
- Summary lists of accounts, suppliers and departments end with an `other` item. New
  option `top` for their length.
- `goprofit_list_costs`: the document date is now `document_date`, like in the other
  tools.
- `goprofit_add_manual_cost`: adds a manual cost document, for example the monthly
  payroll of one department. Can split the amount in fixed parts and percent parts of
  the rest. The preview
  shows the last document of the supplier and documents already entered for the month.
  Only when writes are on.
