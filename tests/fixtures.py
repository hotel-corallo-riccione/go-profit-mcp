"""Sample GoProfit pages and rows. Same structure as the real app, fake data only."""

from __future__ import annotations

import json

REPORT_FORM = """<html><body>
<form class="report_formvalidate" id="reportfiltra" method="post" action="/gest/report.php">
  <input type="hidden" id="id_strutture_7" name="id_strutture_7" value="7">
  <input type="hidden" id="id_strutture_" name="id_strutture_" value="7">
  <select name="TipoCalcolo">
    <option value="S">Somma</option><option value="M">Media</option></select>
  <select name="id_report_pivot" id="id_report_pivot">
    <option value="0">Scegli</option><option value="42">Sommario</option>
    <option value="25">Camere</option><option value="AB">Food &amp; Beverage</option>
  </select>
  <ul class="list-group">
    <li class="list-group-item"> Camere
      <label class="checkbox"><input type="checkbox" name="id_report_pivot2_25" checked value="25">
      </label></li>
    <li class="list-group-item"> Bar
      <label class="checkbox"><input type="checkbox" name="id_report_pivot2_26" checked value="26">
      </label></li>
  </ul>
  <select name="annoda"><option value="0">Scegli</option><option value="2025">2025</option>
    <option value="2026">2026</option></select>
  <input type="hidden" name="Azione" id="Azione" value="checkformpivot">
</form></body></html>"""


def _row(path: list[str], year: str, month: str, value: float) -> dict:
    row = {f"G{i}": "" for i in range(1, 12)}
    for i, segment in enumerate(path, start=1):
        row[f"G{i}"] = segment
    return {**row, "Anno": year, "Mese": month, "Valori": str(value), "Livello": "L.1"}


REVENUE_PATH = ["Reddito Netto", " EBITDA", " Ricavi|/gest/ricerca.php?Azione=x", "Camere"]
COST_PATH = ["Reddito Netto", " EBITDA", " Costi", "Bar", "Materiale di Consumo"]
DEPRECIATION_PATH = ["Reddito Netto", " Deprezzamenti", "Bar"]

REPORT_ROWS = [
    _row(REVENUE_PATH, "2026", "Gennaio", 1000),
    _row(REVENUE_PATH, "2026", "Febbraio", 500),
    _row(REVENUE_PATH, "2025", "Gennaio", 800),
    _row(REVENUE_PATH, "delta", "Gennaio", 200),
    _row(REVENUE_PATH, "delta", "Febbraio", 500),
    _row(COST_PATH, "2026", "Gennaio", -300),
    _row(COST_PATH, "2025", "Gennaio", -250),
    _row(COST_PATH, "delta", "Gennaio", -50),
    _row(DEPRECIATION_PATH, "2026", "Febbraio", -100),
    _row(DEPRECIATION_PATH, "delta", "Febbraio", -100),
]


def _table(header: list[str], *rows: list[str]) -> str:
    head = "".join(f"<th>{cell}</th>" for cell in header)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


MONTHS = ["", "Novembre 2026", "Dicembre", "Gennaio"]

# Dashboard without comparison: values and percent of revenue.
DASHBOARD_VALUES = "".join(
    [
        "<h4>Totali</h4>",
        _table(["Ricavi", "Costi", "Profitti"], ["1.000 &euro;", "800 &euro;", "200 &euro;"]),
        _table(["Ricavi", "Costi", "Profitti"], ["100 %", "80 %", "20 %"]),
        "<h4>Indici</h4>",
        _table(
            [*MONTHS, "Media ponderata"],
            ["CostPAC", "31,40 &euro;", "22,10 &euro;", "", "26,80 &euro;"],
            ["FI", "1,10", "1,20", "", "1,15"],
        ),
        "<h4>Dati di Occupazione o Consumo</h4>",
        _table(["", "Novembre", "Dicembre", "Gennaio", "Totale"],
               ["Clienti Presenze", "4.120", "3.980", "1", "8.101"]),
        _table([*MONTHS, "Totale"], ["Giorni Apertura", "30", "31", "31", "92"]),
        "<h4>Costo del Lavoro</h4>",
        _table([*MONTHS, "Media"], ["Costo del lavoro interno", "48 %", "41 %", "", "44.5 %"]),
        "<h4>Top 10 Fornitori</h4>",
        _table([*MONTHS, "Totale"], ["Fornitore Uno", "2.345 &euro;", "", "", "2.345 &euro;"]),
        _table([*MONTHS, "Totale"], ["Fornitore Uno", "6.2 %", "", "", "6.2 %"]),
    ]
)  # fmt: skip

# Dashboard with a comparison: changes in euro and percent.
DASHBOARD_CHANGES = "".join(
    [
        "<h4>Totali</h4>",
        _table(["Ricavi", "Costi", "Profitti"], ["-110 &euro;", "45 &euro;", "-155 &euro;"]),
        _table(["Ricavi", "Costi", "Profitti"], ["-8,3 %", "5,9 %", "-40,2 %"]),
        "<h4>Indici</h4>",
        _table([*MONTHS, "Media ponderata"],
               ["CostPAC", "-0,21 &euro;", "2,95 &euro;", "", "1,48 &euro;"]),
        "<h4>Dati di Occupazione o Consumo</h4>",
        _table([*MONTHS, "Totale"], ["Giorni Apertura", "30", "31", "31", "92"]),
        "<h4>Top 10 Fornitori</h4>",
        _table([*MONTHS, "Totale"],
               ["Fornitore Due", "-1.234,5 &euro;", "", "", "-1.234,5 &euro;"]),
    ]
)  # fmt: skip

KPI_CATALOGUE = """<html><body><table>
<tr><th>Reparto</th><th>Acronimo</th><th>Descrizione</th><th>Disattiva</th></tr>
<tr><td>Ristorante</td><td>CostPAC</td><td>Cost Per Available Customer (Costo per Cliente)</td>
<td><input type="checkbox"></td></tr>
<tr><td>Camere</td><td>FI</td><td>Frequency Index (Media Persone per Camera)</td><td></td></tr>
</table></body></html>"""

OUTLETS_REPLY = {
    "success": True,
    "RepartiPresenti": 2,
    "IsSommario": 0,
    "SelectReparti": (
        "%3Cul%3E%3Cli%3E+Bar+%3Cinput+type%3D%22checkbox%22+name%3D%22id_reparti_901%22"
        "+value%3D%22901%22%3E%3C%2Fli%3E%3Cli%3E+Ristorante+Uno+%3Cinput+type%3D%22checkbox"
        "%22+name%3D%22id_reparti_902%22+value%3D%22902%22%3E%3C%2Fli%3E%3C%2Ful%3E"
    ),
}

REPORT_PAGE = f"""<html><head><script>
function getDataCLSommario() {{ return [] }}
function GetDataBarFornitori() {{ return {
    json.dumps(
        [
            {"Fornitore": "Fornitore Uno", "Reparto": "Bar", "Costo": "10.5"},
            {"Fornitore": "Fornitore Due", "Reparto": "Bar", "Costo": "40"},
            {"Fornitore": "Fornitore Uno", "Reparto": "Colazione", "Costo": "4.5"},
        ]
    )
} }}
function getData() {{ return {json.dumps(REPORT_ROWS)} }}
</script></head><body>{DASHBOARD_CHANGES}</body></html>"""

REPORT_PAGE_VALUES = REPORT_PAGE.replace(DASHBOARD_CHANGES, DASHBOARD_VALUES)


def cost_row(number: int, supplier: str = "Fornitore Uno", day: str = "15/03/2026") -> dict:
    return {
        "RagioneSociale": supplier,
        "CodiceEconomicoFornitore": "01234567890",
        "TipoCosto": "Altri Costi",
        "DataMovimento": day,
        "NumeroDocumento": str(number),
        "Ripartizioni": "Ripartito per Singoli Articoli",
        "Periodo": "da Inizio Marzo 2026<br>per 2.0 Mesi",
        "Prezzo": "1.250,50 &euro;",
        "Totale": "1.525,66 &euro;",
        "NoteMovimento": "Array",
        "ImpostatoDa": "Mario Rossi ",
        "DescrizioneTipoDocumento": "Fattura differita - art.21 (ovvero testo lungo)",
        "Azioni": (
            f'<a href="/gest/movimenti.php?Azione=form_gestisci&id_movimenti={number}">x</a>'
            f'<a href="/gest/movimenti.php?Azione=elimina&id_movimenti={number}'
            '&id_cassetto_scansionati=555">del</a>'
        ),
        "0": "1",
    }


SEARCH_FORM = """<html><body><form method="post" action="/gest/ricerca.php"><ul>
<li class="list-group-item"> Bar <label class="checkbox">
  <input class="checkbox_ricerca_reparti" name="id_reparti_901" type="checkbox" value="901">
</label></li>
<li class="list-group-item"> Ristorante Uno <label class="checkbox">
  <input class="checkbox_ricerca_reparti" name="id_reparti_902" type="checkbox" value="902">
</label></li>
<li class="list-group-item"> Ristorante Due <label class="checkbox">
  <input class="checkbox_ricerca_reparti" name="id_reparti_903" type="checkbox" value="903">
</label></li></ul>
<input type="checkbox" name="id_fornitori_1" value="1">
<input type="hidden" name="Azione" value="ricerca_movimenti_passivi">
</form></body></html>"""


def cost_line(document: int, account: str, value: str, month: str = "3") -> dict:
    return {
        "RagioneSociale": "Fornitore Uno",
        "CodiceEconomico": "01234567890",
        "DataMovimento": "15/03/2026",
        "NumeroDocumento": f"N{document}",
        "Mese": month,
        "Anno": "2026",
        "0": "Hotel Prova",
        "RepartoIT": "Ristorante",
        "ContoIT": account,
        "Valore": value,
        "NoteMovimento": "Array",
        "Azioni": f'<a href="/gest/movimenti.php?Azione=form_x&id_movimenti={document}">x</a>',
    }


def payment_row(row_id: int, paid: bool) -> dict:
    checked = " checked" if paid else ""
    return {
        "RagioneSociale": "Energia SpA",
        "CodiceEconomico": "01234567890",
        "NumeroDocumento": "A-1",
        "DataMovimento": "05/02/2026",
        "DataPagamento": "20/02/2026",
        "ImportoPagamento": "5.432,10",
        "ModalitaPagamento": "domiciliazione bancaria",
        "IBAN": "IT00X0000000000000000000000",
        "DescrizioneTipoDocumento": "Fattura",
        "NoteMovimento": "",
        "TipoBanca": "None",
        "NotePagamento": "",
        "Pagata": (
            f'<input type="checkbox" class="pull-right" name="Pagata_{row_id}" '
            f'data-id_riga="{row_id}" onClick="SettaPagataSiNoFattura(this);"{checked} >'
            f'<input type="date" id="DataPagata_{row_id}" name="DataPagata" value="2026-02-22">'
        ),
        "Azioni": "",
    }
