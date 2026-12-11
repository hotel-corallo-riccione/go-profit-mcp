# GoProfit internal endpoints

Reverse engineered from the web app. Not official. Can change without notice.

- App: `https://goprofit.cloud` (nginx, PHP, framework "21BS4"). Pages are in `/gest/` and
  `/admin/`. Shared code is in `/panelbs4dev/`.
- Public website: `https://sito.goprofit.cloud` (WordPress). `/` of the app goes there when
  there is no session.
- Session: cookie `PHPSESSID`, no expiry date. Idle limit: 1440 s (24 min).
- `/api/` exists and returns 403 without credentials.
- `/login` with a session redirects to `/gest/index.php`, then to
  `/gest/movimenti.php?Azione=elenco_movimenti_passivi`.

**Danger:** some changes are plain GET links, for example
`/gest/movimenti.php?Azione=elimina_movimenti_passivi&id_movimenti=N`. Never open a link
with an unknown `Azione`.

## Login

### `GET /login`

HTML page with five forms (`form_login`, `form_2factor`, `form_updatepass`,
`form_recoveruser`, `form_recoverpass`). Script: `/panelbs4dev/js/login3.js`.

### `POST /panelbs4dev/lib/login3.php`

Body: `multipart/form-data`. Reply: JSON.

| `Azione` | Fields |
| --- | --- |
| `login` | `redirjs=1`, `page_redir=%2Flogin`, `CodiceDevice`, `username`, `password` |
| `login_2factor` | `page_redir`, `CodiceDevice`, `2factcode` |
| `passwordscaduta` | `username`, `password`, `passwordnew`, `passwordnewconfirm` |
| `recuperodaemail` | `email` |
| `recuperodausername` | `username` |

Reply fields:

| Field | Meaning |
| --- | --- |
| `success` | `true` or `false`. |
| `dest_url` | URL-encoded page to open. Present means logged in. Open it: before that, the first request of the new session can get a wrong page (seen: `/gest/report.php` without the filter form). Seen value: `/login`. |
| `div_mostrare`, `div_nascondere` | Element ids to show or hide. `div_login_codice` = 2FA step. `div_updatepass` = password expired. |
| `parametri_settare` | Element id to value. Ids, not field names (for example `CodiceDevice_2factor`). |
| `messaggio_errore`, `DivMostrare` | Error text (can contain HTML) and the alert element id. |
| `return_string`, `return_content` | Older format for errors and messages. |
| `messaggio_successo` | Message after a recovery email. |

Seen: the 2FA code has 6 letters and digits (for example `aB3dE5`). Probably a code works
only for the session that asked for it (not tested). After the code step, `CodiceDevice` stays
empty and no "trusted device" cookie is set. Each new session needs a new code.

Logout: `GET /panelbs4dev/lib/login.php?logout=1`.

## Session API: `/panelbs4dev/api/Session.php`

| Call | Result |
| --- | --- |
| `GET ?Azione=get_remaining_seconds` | `{"success": true, "remainingSeconds": 1400, "passedSeconds": 40, "dt": "...", "lifetime": "1440"}`. Does not reset the idle timer. No session: `success` is not true. |
| `POST Azione=upd_remaining_seconds` | `{"success": true}`. Resets the idle timer to 1440 s. |
| `GET ?Azione=del_remaining_seconds` | **Ends the session. Never call.** |

Every normal page or data request also resets the idle timer.

## Lists (bootstrap-table)

A list page has `<table data-url="..." data-side-pagination="server">`. The data URL
returns `{"total": N, "rows": [...]}`. Send `X-Requested-With: XMLHttpRequest`.

Parameters added to the data URL:

| Parameter | Use |
| --- | --- |
| `offset`, `limit` | Paging. A large `limit` works (tested: some thousand rows in one request, 2 s). |
| `sort`, `order` | Column name and `asc`/`desc`. Without `sort` the order changes between calls. Rows with the same sort value also change order, so pages can overlap and skip rows (tested: revenue of one year sorted by `Anno` lost some rows). An unknown column is ignored. |
| `search` | Text in many columns. **Sticky per session:** the server keeps the last value per table and writes it into the list page (`data-search-text`). Without a `search` parameter, the saved value is used. Other sessions (the user's browser) do not see it (tested). |
| `filter` | JSON `{"Column": "text"}`. Substring match. Not sticky. |

Cell values can be HTML. Amounts use the Italian format (`1.234,56 &euro;`). Dates are
`dd/mm/yyyy`. Some cells show the text `None` or `Array`. The `Azioni` cell has the
record id and the action links.

| List | Data URL (after `?`) | Extra parameters |
| --- | --- | --- |
| Costs | `/gest/movimenti.php?Azione=elenco_movimenti_passivi&get_data_bs_elenco_movimenti_tab=1&IDTableCheck=elenco_movimenti_tab` | `DataDocumentoDa`, `DataDocumentoA`, `DataRipartizioneDa`, `DataRipartizioneA` (`YYYY-MM-DD`), `ImponibileDa`, `ImponibileA` |
| Revenue | `/gest/movimenti.php?Azione=elenco_movimenti_attivi&get_data_bs_vMovimentiAttiviSlow=1&IDTableCheck=vMovimentiAttiviSlow` | |
| Occupancy by month | `/gest/dati_occupazione.php?Azione=elenco_dati_occupazione_periodo&get_data_bs_vDatiOccupazionePeriodi=1&IDTableCheck=vDatiOccupazionePeriodi` | |
| Occupancy metrics | `/gest/dati_occupazione.php?Azione=elenco_dati_occupazione&get_data_bs_dati_occupazione=1&IDTableCheck=dati_occupazione` | |
| Suppliers | `/gest/fornitori.php?Azione=elenco_fornitori&get_data_bs_fornitori=1&IDTableCheck=fornitori` | |
| Payment due dates | `/gest/movimenti.php?Azione=scadenziario&get_data_bs_vScadenziario=1&IDTableCheck=vScadenziario` | `DataDa`, `DataA` (due date), `Pagata` (`-1` all, `1` paid, `0` unpaid) |
| Invoices to review | `/gest/movimenti.php?Azione=elenco_fatture_importare&get_data_bs_vFatture=1&IDTableCheck=vFatture` | |
| Banks | `/gest/anagrafiche.php?Azione=elenco_tipi_banche&get_data_bs_tipi_banche=1&IDTableCheck=tipi_banche` | |
| Users | `/admin/utenti_clienti.php?Azione=elenco_utenti_clienti&get_data_bs_utenti=1&IDTableCheck=utenti` | |
| Revenue splits | `/gest/conti.php?Azione=elenco_scorporo_ricavi&get_data_bs_vContiScorpori=1&IDTableCheck=vContiScorpori` | |

Main columns (GoProfit name → meaning):

- Costs: `RagioneSociale` supplier, `CodiceEconomicoFornitore` VAT id, `TipoCosto`
  ("Altri Costi" or "Costi del Lavoro"), `DataMovimento` document date,
  `NumeroDocumento`, `Prezzo` net, `Totale` with VAT, `Ripartizioni`, `Periodo`,
  `NoteMovimento`, `ImpostatoDa` entered by, `DescrizioneTipoDocumento`. Ids in
  `Azioni`: `id_movimenti`, `id_cassetto_scansionati`.
- Revenue: `MeseText`, `Anno`, `Struttura`, `RepartoIT`, `ContoIT`
  ("Group -> Account<br>n/m"), `Prezzo`.
- Occupancy: `MeseText`, `AnnoOccupazione`, `DatoOccupazione`
  ("Department -> Metric<br>n/m"), `ValoreOccupazione`.
- Payments: `DataMovimento` document date, `DataPagamento` due date, `ImportoPagamento`,
  `ModalitaPagamento`, `IBAN` (`0` = none), `TipoBanca`, `Pagata` (HTML: checkbox
  `data-id_riga`, `checked` when paid, and a date input `DataPagata`). The test account
  does not use `Pagata`, `TipoBanca` and `NotePagamento`.

## Reports

### Filter form: `GET /gest/report.php`

`form#reportfiltra` has:

| Field | Values |
| --- | --- |
| `id_strutture_<id>`, `id_strutture_` | Hidden. The property id. |
| `TipoCalcolo` | `S` sum, `M` average |
| `id_report_pivot` | Report id. Seen: 42 Sommario, 25 Camere, AB Food & Beverage, 32 Spa, 33 Parcheggio, 34 Altri Reparti Operativi, 40 Ricavi Vari, 29 Amministrativo e Generale, 36 IT, 37 Vendite e Marketing, 41 Manutenzione, 38 Utenze, 39 Non Operativi. Read them from the form: they can differ per account. |
| `id_report_pivot2_<id>` | Checkbox per department (for Sommario). |
| `meseda`, `annoda` | First month and year. |
| `mesida`, `annida` | Number of months, number of years. |
| `confrontacon` | `0`, `a-1`..`a-3` (years before), `bdg1`..`bdg3` (budgets), `sto1`..`sto3` (historic data). Budgets and historic data are empty in the test account (2024-2026). |
| `mostradeprezzamenti` | `inc`, `esc`, `solo` |
| `costifissi` | `-1` both, `1` fixed, `0` variable |
| `tipocosto` | `-1` both, `ac` other costs, `l` labour |
| `Azione` | `checkformpivot` |

### Run: `POST /gest/report.php`

Multipart body with the fields above. Reply:
`{"success": true, "url_location": "/gest/report.php?<the same fields>"}`, or
`{"success": false, "fields": {"<field>": "<message>"}}`. The report itself is a plain GET
of `url_location`: the parameters are in the URL, no state on the server.

### Report page

HTML (Sommario: about 12 MB, 5 to 10 s). The data is in JavaScript functions:

| Function | Content |
| --- | --- |
| `getData()` | Main data. One row per leaf: `G1`..`G11` path (`"Label|drill-down link"`, labels can start with a space), `Anno` (year or `delta`), `Mese` (Italian month name), `Valori` (signed: revenue > 0, costs < 0), `Livello`, `Divisor`, `Link`. A node total = sum of the leaves under it. Sum of all leaves = net income. |
| `getDataPerc()` | Same rows as percentages. |
| `getDataCLSommario()` | Labour cost detail (`TipoCosto` LI/LE) by month, department and supplier, with comparison. |
| `GetDataBarFornitori()` | Top suppliers chart (about 8 suppliers) by department. |
| `GetDataBarCosti()` | Costs chart by account and department. |

`delta` = report year minus comparison. With a budget that has no data, `delta` equals the
report year. Checked: the sum of the leaves matches the totals table on the page.

### Report page: KPI dashboard (HTML tables)

Below the scripts, the page has tables under `h4`/`h5` headings:

| Heading | Content |
| --- | --- |
| Totali | Ricavi, Costi, Profitti. Transposed: names in the header row, one row of values. |
| Utilizzo dei Ricavi | Profitti, Altri Costi, Costo del Lavoro (transposed). |
| Andamento Economico | Ricavi, Costi, Profitti by month, plus `Media`. |
| Break Even Point | By month, plus `Media`. |
| Indici | KPIs by month, plus `Media ponderata`. Rows depend on the report (see the KPI catalogue). |
| Dati di Occupazione o Consumo | Occupancy rows (for example `Clienti Presenze`), `Giorni Apertura`. |
| Profitti dei Reparti (inclusi ammortamenti) | Sommario only: profit by department and month. |
| Costi Fissi / Costi Variabili | By month, `Media`, `Totale`. |
| Costo del Lavoro | Internal and external labour cost, in percent of revenue. |
| Top 10 Altri Costi, Top 10 Fornitori | Biggest accounts and suppliers by month. |

Most sections are a pair of tables with the same rows: euro (or numbers), then percent.

- `confrontacon=0`: values, and percent of revenue.
- With a comparison: change in euro (current minus comparison), and change in percent.
  KPI tables have only the change. `Giorni Apertura` stays a plain value. The top 10
  lists can have other rows.

Column headers: the first month has the year (`Marzo 2026`), the next months do not.
Some occupancy tables have no year at all.

Number formats are mixed: `1.234,5 %` (Italian), `123.4 %` and `6.2 %` (dot decimal in
average columns), `3.456` and `2.345 %` (dot as thousands separator). Rule: with a comma,
Italian format; without a comma, groups of exactly 3 digits after dots are thousands.

Checked on the test account: CostPAC = total costs of the outlet / its Clienti Presenze
(equal to the weighted average on the page).

### Outlets of a department report

`POST /gest/funzionitrasversali.php` with `Azione=get_ReportSelectReparti`,
`id_report_pivot`, `id_strutture_concat` (property ids, comma separated). Reply:
`{"success": true, "RepartiPresenti": 4, "IsSommario": 0, "SelectReparti": "<url-encoded
HTML>", "SelectConfrontaCon": "..."}`. The HTML has checkboxes `id_reparti_<id>` with the
outlet name in the parent `li`. Add `id_reparti_<id>=<id>` to the report fields to limit
the report to those outlets. No checkbox = all outlets.

### KPI catalogue: `GET /gest/indici.php?Azione=elenco_indici`

HTML table: Reparto, Acronimo, Descrizione, on/off switch. Shows the active KPIs. The form `filtro` (POST `id_reparti`, `-1` Sommario, `0` all) filters
it. The on/off switch is `POST /gest/indici.php Azione=includi_escludi_realtime` (a
write: do not call).

`GET /gest/report_pivot.php?Azione=reportpivot_json_indici&...` (used by
`caricaindiciperiodo()` in the JS) returned an HTML page or HTTP 500 in tests. Not used.

### Budget report: `/gest/report_budget.php`

Same flow with `id_reparti_<id>` checkboxes and `id_budget`. For this account it returned
no data. Use `confrontacon=bdg1` in the main report instead.

## Cost search (cost lines)

### Form: `GET /gest/ricerca.php?Azione=form_ricerca_movimenti_passivi`

Fields: `MetaDa` (1 start, 15 middle of the month), `MeseDa`, `AnnoDa`, `ValorePeriodo`
(number of months, or years with `TipoPeriodo=1`), `CostiFissiPivot`,
`RipartisciSuChiusuraPivot`, `id_reparti_<id>` checkboxes (department name in the parent
`li`), `id_fornitori_<id>` checkboxes (all suppliers), `NoteMovimento`. Hidden:
`Azione=ricerca_movimenti_passivi`, `ParametroRicerca=1`,
`DataCampoTabella=DataCompetenza`, `CostoRicavo=C`, `id_strutture_concat_work`,
`id_reparti_concat_work`, `NumeroStrutture`. The accounts (`Conti`) load after a
department is selected.

### Results: `GET /gest/ricerca.php?Azione=ricerca_movimenti_passivi&...`

The same fields as GET parameters work (the report drill-down links use them). The page
("Elenco Ricerca Movimenti Passivi Dati Raggruppati") has a bootstrap table with the data
URL: the same parameters plus `get_data_bs_vReportData2Slow=1&IDTableCheck=vReportData2Slow`.
No `id_reparti_*` = all departments.

One row per part of a document in one accrual month, department and account:
`RagioneSociale`, `CodiceEconomico`, `DataMovimento` (document date), `NumeroDocumento`,
`Mese`, `Anno` (accrual), `0` (property), `RepartoIT`, `ContoIT` ("Group -> Account"),
`Valore` (negative for costs), `NoteMovimento`, `Azioni` (`id_movimenti`). Filter
columns: all except `DataMovimento`, `Valore`, `NoteMovimento`. Fast (under 1 s).

Checked: for one outlet and two months, the sum of `Valore` equals "Costi" in the report
dashboard.

`Azione=ricerca_movimenti_attivi` (with `Conto`) is the same for revenue. Not used yet.

## Invoice import (Cassetto Fiscale)

The user flow: review list → "Procedi" → quick form (Inserimento Rapido) or classic form
→ CONFERMA. We use only the classic form. Opening a form changes nothing (the user
checked it): the invoice stays in the list until CONFERMA.

### Pages

| Step | Request | Reply |
| --- | --- | --- |
| Quick form (not used) | `GET /gest/movimenti.php?Azione=verifica_import_ai&id_cassetto_scansionati=N` | HTML. Its link "Procedi a Inserimento Classico" is the next row. |
| Classic form | `GET /gest/movimenti.php?Azione=check_aggiungi_movimenti_passivi_xml_cassetto&id_cassetto_scansionati=N` | 302 to `form_gestisci_movimenti_passivi_ac&id_fatture=F&id_fornitori=S&id_cassetto_scansionati=N`. HTML, about 150 KB. |
| E-invoice view | `GET /gest/movimenti.php?Azione=xml_modal&id_cassetto_scansionati=N` | JSON `{"success", "sRet": <url-encoded HTML>, "sTitle": <file name>}`. Standard FatturaPA style sheet: tables `tbFoglio`. |
| Accounts of a department | `POST /gest/funzionitrasversali.php` (URL-encoded) `Azione=getSelectConti`, `id_reparti`, `CostoRicavo=C`, `bac=A`, `id_strutture`, `name`, `id`, `chiave`, `id_fatture_righe`, `id_conti_filter` (empty = all), `id_fornitori` | JSON `SelectConti` (HTML select), `id_conti_preset`, `CostiFissi`, `RipartisciSuChiusura`. Account ids are per department. |
| Account flags | `GET /gest/funzionitrasversali.php?Azione=getAttConto&id_conti=A&id_fatture_righe=L` | JSON `aConto`: `CostiFissi`, `RipartisciSuChiusura`, names, USALI text. |
| Departments (AI or all) | `POST funzionitrasversali.php Azione=getSelectRepartiMovimenti`, `SceltaAI=ai|man`, ... | Not used: the form has all departments in `id_reparti_ripartizione_0`. |
| Save | `POST /gest/movimenti.php` (multipart), `Azione=salvaform_gestisci_movimenti_passivi_ac` | `{"success": true, "url_location": <review list>}` or `{"success": false, "fields": {...}}`. |

The page also calls `attiva_disattiva_chiusura` (shows the closing period switch) and
`renewsessione`. They are not necessary.

### Form `#formaddmovatt`

Document: `DataDocumento` (`YYYY-MM-DD`), `NumeroDocumento`, `Prezzo` (net),
`ImpostaImportoDocumento` (VAT), `TotaleImportoPagamento`, `NoteMovimento` (often
`Array`, a GoProfit bug; the browser sends it so).

Payments: `TipoPagamentoModalita` (`C` = custom due dates), rows `DataPagamento_i`,
`ImportoPagamento_i`, `NotePagamento_i`, `ModalitaPagamento_i` (`MP05`, `MP12`, ...),
`IBAN_i`. Prefilled from the XML.

Period: `TipoPeriodo` (`M`, `Y`, `D`), `MetaDa` (`1` start, `15` middle), `MeseDa`,
`AnnoDa`, `ValorePeriodo` (number of months, for example `1.0`; **empty** when GoProfit
has no history for the supplier), `CostiFissi=-1` and `RipartisciSuChiusura=-1` (per
line), `DividiPer`, `TipoRipartizione` (`S` per line, `T` totals).

One block per invoice line (`div.fattura_riga_div[data-id_fatture_righe=L]`), key
`K = L_0`:

| Field | Value |
| --- | --- |
| `Totale_L` | Line net amount. |
| `s_AI_K` | `ai` or `man`. Data attributes: `data-id_conti_filter`, `data-id_reparti_filter` (AI suggestions). |
| `s_id_strutture_ripartizione_K` | Property id. |
| `s_id_reparti_ripartizione_K`, `s_id_conti_ripartizione_K` | Department and account. `0` = no choice (the account select then has a disabled selected option and the browser does not send it). |
| `s_UsaPercentuale_ripartizione_K`, `s_Percentuale_ripartizione_K` | `1`, `100.00`. |
| `s_Valore_ripartizione_K` | Empty in the page. The page JS sets it: line total × percent, rounded to cents, as a JS number (`12.5`). |
| `s_TipoPeriodo_K` ... `s_ValorePeriodo_K` | Period of the line. `0` = the document period. |
| `s_CostiFissi_K`, `s_RipartisciSuChiusura_K` | AI lines: from the form. After an account change: from `getAttConto`. |

Hidden at the end: `Azione`, `bAC=A`, `id_movimenti=0` (new document), `id_fornitori`,
`id_buste_pagine`, `id_fatture`, `id_cassetto_scansionati`.

### Edit page of a saved document

`GET /gest/movimenti.php?Azione=form_gestisci_movimenti_passivi_ac&id_movimenti=D` is the
same form with `id_movimenti=D`. We read it for the line history (GET only, never
sent). `TipoRipartizione`:

- `S` (per line): each line block has its department and account.
- `T` (totals): the rows `id_reparti_ripartizione_N`, `id_conti_ripartizione_N`,
  `Percentuale_ripartizione_N` of the totals tab apply to the whole document. The line
  blocks can have old values: do not use them. In the cost list, `Ripartizioni` then is
  "Ripartito su 1 conti: 100.00% 405.74 € Department -> Group -> Account".

After the first real import (agent), the cost search (`vReportData2Slow`) did not show
the new document for more than 5 minutes. The document itself was correct. Browser
imports of the same day were in the search. Cause not known yet: check it again later.

Checked on one real import: the fields that we read from the page (like `new
FormData(form)`) plus the JS values above are equal to the browser POST, in the same
order.

## Manual cost document

Menu "Movimento Passivo - Manuale". Used for monthly payroll: one document per staff supplier (one
for each department) and month, one line, `TipoCosto=L`.

| Step | Request | Reply |
| --- | --- | --- |
| Supplier form | `GET /gest/movimenti.php?Azione=formaggiungi_movimenti_passivi_manuale` | Form: `id_fornitori_text`, `id_fornitori`, `Azione`, `cf=movimenti_passivi_form_forn`, `id_movimenti` (empty). Changes nothing. |
| Supplier | `POST /gest/movimenti.php` (multipart), `Azione=check_aggiungi_movimenti_passivi` | `url_location`: `formscegli_movimenti_passivi&id_fornitori=S`. No draft seen. |
| Choice | `GET formscegli_movimenti_passivi&id_fornitori=S` | Links: CONFERMA = `formrighe_movimenti_passivi&id_fornitori=S`, SALTA = classic form without lines. |
| Lines form | `GET formrighe_movimenti_passivi&id_fornitori=S` | Form `#formadddoc`: `Descrizione_0`, `Totale_0` (`0`), `Azione=righe_movimenti_passivi`, `TipoCosto` (`L` for labour), `id_fornitori`. More lines: `DocumentoAddRiga`. |
| Lines | `POST /gest/movimenti.php` (multipart), `Azione=righe_movimenti_passivi`, `Totale_0` as `1234.56` | `url_location`: `form_gestisci_movimenti_passivi_ac&id_fatture=F&id_fornitori=S`. **GoProfit makes a draft** (`id_fatture`, lines with ids). It is not a cost document yet. |
| Classic form | `GET form_gestisci_movimenti_passivi_ac&id_fatture=F&id_fornitori=S` | Same form `#formaddmovatt` as the invoice import. `DataDocumento=0000-00-00`, `MeseDa=0`, `ValorePeriodo` empty, `bAC=L`, `id_movimenti=0`, `id_cassetto_scansionati=0`. The line part has the supplier's usual department and account (`s_AI=ai`). |
| Departments | `POST /gest/funzionitrasversali.php` (URL-encoded) `Azione=getSelectRepartiMovimenti`, `SceltaAI=man`, `CostoRicavo=C`, `bac`, `id_strutture`, `name`, `id`, `chiave`, `id_fatture_righe`, `id_conti_filter=0`, `id_reparti_filter=0`, `id_strutture_filter=0`, `id_fornitori` | JSON `SelectReparti`, `SelectStrutture`, `SelectConti` (HTML). With an empty `id_strutture`, `SelectStrutture` has the default property. `id_fatture_righe=0` works. |
| New line part | `POST funzionitrasversali.php` `Azione=getHTMLRowRipartizioniSingoliArticoli`, `Chiave`, `id_fatture_righe`, `id_fornitori`, `RipartisciSuChiusura`, `id_conti_filter` | JSON `Html` (fields of the new part `s_..._L_K`), `NuovaChiave`. `Chiave` comes from `data-nuova-chiave` of the add button of the line (`2` on a new draft). |
| Save | `POST /gest/movimenti.php` (multipart), `Azione=salvaform_gestisci_movimenti_passivi_ac` | `{"success": true, "url_location": ...}`. Now the cost document exists. "Inserito da" is the GoProfit user of the session. |

Parts of one line:

- Part with a percent: `s_UsaPercentuale_ripartizione_K=1`, `s_Percentuale_...` (for
  example `50.00`). Its amount is the percent of the rest (line total minus the fixed
  parts). The percents add up to 100.
- Part with a fixed amount: no `s_UsaPercentuale_...`, `s_Percentuale_...=0`,
  `s_Valore_...` = the amount.
- GoProfit numbers the parts again when it saves (`_0`, `_1`).
- `s_RipartisciSuChiusura_K`: the select shows no choice, so the browser sends `1`. The
  saved documents have `0`, like `getAttConto` of the account. We send the
  `getAttConto` values.

## Other endpoints (not used yet)

- `/gest/funzionitrasversali.php` (POST `Azione=...`): form helpers, for example
  `get_ReportSelectReport`, `get_ReportSelectReparti`, `get_AnniCalendario`,
  `get_strutturebytag`, `getSelectConti`, `getSelectReparti`.
- `/gest/indici.php?Azione=elenco_indici_cliente`: KPIs of the customer.
- `/gest/conti.php?Azione=elenco_conti_albero`, `elenco_vConti&CR=C|R`: chart of accounts.
- Exports: add `&IDTableCheck=&export_excel=1` or `&export_pdf=1` to a list page URL.
- Write actions seen (phase 2): `salvabudget`, `SettaPagataSiNoFattura`,
  `form_aggiungi_movimenti_attivi`,
  `form_imposta_dati_occupazione`, `elimina_*`.
