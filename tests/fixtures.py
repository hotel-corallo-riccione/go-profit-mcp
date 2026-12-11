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


# ------------------------------------------------------------------ invoice import


def _invoice_line(
    line_id: int,
    description: str,
    total: str,
    departments: str,
    accounts: str,
    *,
    choice: str = "ai",
    fixed: str = "1",
) -> str:
    key = f"{line_id}_0"
    return f"""
<div id="ContainerRigheRipartizioniSingoliArticoli_{line_id}" class="fattura_riga_div"
     data-id_fatture_righe="{line_id}">
 <div class="ai_fattura_riga_escl qta1" id="rigaripartizione_{key}">
  <div class="row"><div class="col">{description} <a data-toggle="modal"><i></i></a>
    <div class="modal fade"><div class="modal-body">Prima di procedere</div></div>
    <br/><small>1.00 PZ x {total}={total}€</small><br/></div>
   <input type="hidden" name="Totale_{line_id}" id="Totale_{line_id}" value="{total}">
   <select class="form-control" id="s_AI_{key}" name="s_AI_{key}"
     data-id_fatture_righe="{line_id}" data-chiave="{key}" data-costoricavo="C" data-bac="A"
     data-id_conti_filter="1002,2002" data-id_reparti_filter="10,11" data-id_fornitori="77">
     <option value="ai" {"selected" if choice == "ai" else ""}>IA</option>
     <option value="man" {"selected" if choice == "man" else ""}>Manuale</option></select>
   <input type="hidden" name="s_id_strutture_ripartizione_{key}" value="5">
   <select class="form-control" id="s_id_reparti_ripartizione_{key}"
     name="s_id_reparti_ripartizione_{key}" data-costoricavo="C" data-bac="A">
     <option value="0">Scegli</option>{departments}</select>
   <select id="s_id_conti_ripartizione_{key}" name="s_id_conti_ripartizione_{key}"
     data-chiave="{key}">{accounts}</select>
   <input type="checkbox" name="s_UsaPercentuale_ripartizione_{key}" value="1" checked>
   <input type="text" name="s_Percentuale_ripartizione_{key}" value="100.00">
   <input type="text" name="s_Valore_ripartizione_{key}" value="" readonly>
   <button name="" onclick="triggerEvent_ClickButtonPeriodoRif(this, event);">P</button>
   <select name="s_TipoPeriodo_{key}"><option value="0">Scegli</option>
     <option value="M">Mesi</option></select>
   <input type="date" name="s_DataCompetenza_{key}" value="">
   <select name="s_MeseDa_{key}"><option value="0">scegli</option>
     <option value="1">Gennaio</option></select>
   <input type="text" name="s_ValorePeriodo_{key}" value="0">
   <select name="s_CostiFissi_{key}"><option value="1" {"selected" if fixed == "1" else ""}>
     Costi Fissi</option><option value="0" {"selected" if fixed == "0" else ""}>
     Costi Variabili</option></select>
   <select name="s_RipartisciSuChiusura_{key}"><option value="1">Si</option>
     <option value="0">No</option></select>
  </div>
 </div>
</div>"""


INVOICE_FORM = f"""<html><body>
<h4 class="float-left">Gestione Movimento Passivo - Fornitore Prova S.r.l.
  <button class="btn">File cassetto</button></h4>
<form id="formaddmovatt" class="bs4_formvalidate_spinner" method="post"
      action="/gest/movimenti.php" enctype="multipart/form-data">
 <input type="hidden" name="NumeroArticoli" value="2">
 <input type="date" name="DataDocumento" value="2026-12-07" readonly>
 <input type="text" name="NumeroDocumento" value="FT-100" readonly>
 <input type="text" name="Prezzo" value="60.75" readonly>
 <input type="text" name="ImpostaImportoDocumento" value="6.08" readonly>
 <input type="text" name="TotaleImportoPagamento" value="66.83" readonly>
 <input type="text" name="NoteMovimento" value="Array">
 <select name="TipoPagamentoModalita"><option value="0">Non Definito</option>
   <option value="C" selected>Scadenze Personalizzate</option></select>
 <button>add</button>
 <input type="date" name="DataPagamento_0" value="2027-01-31">
 <input type="text" name="ImportoPagamento_0" value="66.83">
 <select name="ModalitaPagamento_0"><option value="0">Scegli</option>
   <option value="MP05" selected>bonifico</option></select>
 <select name="IBAN_0"><option value="0">Scegli</option>
   <option value="IT00X0000000000000000000001" selected>IT00X00000000</option></select>
 <input type="date" name="DataPagamento_1" value="">
 <input type="text" name="ImportoPagamento_1" value="">
 <select name="ModalitaPagamento_1"><option value="0">Scegli</option>
   <option value="MP05">bonifico</option></select>
 <select name="IBAN_1"><option value="0">Scegli</option></select>
 <select name="TipoPeriodo"><option value="M" selected>Mesi</option>
   <option value="Y">Anni</option></select>
 <select name="MetaDa"><option value="1" selected>Inizio</option>
   <option value="15">Metà</option></select>
 <select name="MeseDa"><option value="0">scegli</option><option value="10">Ottobre</option>
   <option value="11" selected>Novembre</option><option value="12">Dicembre</option></select>
 <select name="AnnoDa"><option value="0">scegli</option><option value="2026" selected>2026</option>
   <option value="2027">2027</option></select>
 <input type="text" name="ValorePeriodo" value="1.0">
 <input type="hidden" name="CostiDiretti" value="1">
 <select name="CostiFissi"><option value="-1" selected>Singole Righe</option>
   <option value="1">Costi Fissi</option></select>
 <input type="hidden" name="RipartisciSuChiusura" value="-1">
 <select name="DividiPer"><option value="1" selected>giorni</option>
   <option value="2">mesi</option></select>
 <input type="hidden" name="TipoRipartizione" value="S">
 <input type="hidden" name="id_strutture_ripartizione_0" value="5">
 <select name="id_reparti_ripartizione_0"><option value="0">Scegli</option>
   <option value="10">Ristorante</option><option value="11">Bar</option>
   <option value="12">Utenze</option><option value="13">Colazione</option></select>
 <select name="id_conti_ripartizione_0"><option value="0" selected disabled>scegli</option>
 </select>
 <input type="checkbox" name="UsaPercentuale_ripartizione_0" value="1" checked>
 <input type="hidden" name="NuovaChiaveT" value="1">
 <input type="checkbox" name="checksplitarticoli" value="1">
 {
    _invoice_line(
        501,
        "OLIO EXTRAVERGINE 5L",
        "40.5",
        '<option value="10" selected>Ristorante</option>',
        '<option value="0">scegli</option><option value="1001" selected>Alimenti -&gt; Olio'
        "</option>",
    )
}
 {
    _invoice_line(
        502,
        "SPIGOLA FRESCA",
        "20.25",
        '<option value="11">Bar</option><option value="10">Ristorante</option>',
        '<option value="0" selected disabled>scegli</option>'
        '<option value="1002">Alimenti -&gt; Pesce</option>'
        '<option value="2002">Alimenti -&gt; Pesce</option>',
    )
}
 <input type="hidden" name="Azione" value="salvaform_gestisci_movimenti_passivi_ac">
 <input type="hidden" name="bAC" value="A">
 <input type="hidden" name="id_movimenti" value="0">
 <input type="hidden" name="id_fornitori" value="77">
 <input type="hidden" name="id_buste_pagine" value="">
 <input type="hidden" name="id_fatture" value="9001">
 <input type="hidden" name="id_cassetto_scansionati" value="4242">
 <input type="submit" value="CONFERMA">
</form></body></html>"""

# Accounts of each department (reply of getSelectConti, SceltaAI = man).
DEPARTMENT_ACCOUNTS = {
    "10": [("1001", "Alimenti -> Olio"), ("1002", "Alimenti -> Pesce"), ("1003", "Pulizia")],
    "11": [("2002", "Alimenti -> Pesce"), ("2003", "Bevande -> Vino")],
    "12": [("3001", "Gas -> Gas Sede 1"), ("3002", "Gas -> Gas Sede 2")],
}
# Account flags (reply of getAttConto).
ACCOUNT_FLAGS = {"1002": ("0", "0"), "2002": ("0", "1"), "1003": ("1", "0")}


def select_accounts_reply(department_id: str, name: str) -> dict:
    options = "".join(
        f'<option value="{value}" >{label}</option>'
        for value, label in DEPARTMENT_ACCOUNTS.get(department_id, [])
    )
    select = (
        f'<label for="id_conti">Conto</label><select name="{name}" id="{name}">'
        f'<option value="0"  selected  disabled> scegli</option>{options}</select>'
    )
    return {"success": True, "SelectConti": select, "CostiFissi": 1, "RipartisciSuChiusura": 1}


def account_flags_reply(account_id: str) -> dict:
    fixed, closing = ACCOUNT_FLAGS.get(account_id, ("0", "0"))
    return {
        "success": True,
        "aConto": {"id_conti": account_id, "CostiFissi": fixed, "RipartisciSuChiusura": closing},
    }


_XML_PAGE = """<style>table.tbFoglio { width: 100% }</style><div class="row"><div class="col">
<html><body><div id="fattura-elettronica">
<table class="tbHeader"><tr><td><table class="tableHead"><tr><td>Fornitore Prova</td></tr>
</table></td></tr></table>
<table class="tbFoglio"><tr><th>Tipologia documento</th><th>Numero documento</th>
<th>Data documento</th></tr><tr><td>TD01 fattura</td><td>FT-100</td><td>07-12-2026</td></tr>
</table>
<table class="tbFoglio"><tr><th>Causale</th></tr><tr><td>CONSEGNA RISTORANTE</td></tr></table>
<table class="tbFoglio"><tr><th>Cod. articolo</th><th>Descrizione</th><th>Quantità</th>
<th>Prezzo unitario</th><th>UM</th><th>Sconto o magg.</th><th>%IVA</th><th>Prezzo totale</th>
</tr>
<tr><td></td><td>DDT 55 del 06-12-2026</td><td></td><td></td><td></td><td></td><td></td><td></td>
</tr>
<tr><td></td><td>-----------</td><td></td><td></td><td></td><td></td><td></td><td></td></tr>
<tr><td>A1 (Codice Art. Fornitore)</td><td>OLIO EXTRAVERGINE 5L</td><td>1,00</td><td>40,50</td>
<td>PZ</td><td></td><td>10,00</td><td>40,50</td></tr>
<tr><td>B2 (Codice Art. Fornitore)</td><td>SPIGOLA FRESCA Spedito a: Via Mare 1</td><td>1,50</td>
<td>13,50</td><td>KG</td><td></td><td>10,00</td><td>20,25</td></tr>
</table>
<table class="tbFoglio"><tr><th>Modalità pagamento</th><th>Importo</th></tr>
<tr><td>MP05 bonifico</td><td>66,83</td></tr><tr><th>Totale documento</th></tr>
<tr><td>66,83</td></tr></table>
</div></body></html></div></div>"""


def xml_view_reply() -> dict:
    from urllib.parse import quote_plus

    return {"success": True, "sRet": quote_plus(_XML_PAGE), "sTitle": "IT000_test.xml"}


# ------------------------------------------------------------------ manual cost document

MANUAL_SUPPLIER_ROWS = [
    {
        "RagioneSociale": "Personale Sala",
        "CodiceEconomico": "000",
        "TipoCostoText": "Costo del Lavoro",
        "Azioni": '<a href="/gest/fornitori.php?Azione=form_fornitori_dati&id_fornitori=88">x</a>',
    },
    {
        "RagioneSociale": "Personale Sala Extra",
        "CodiceEconomico": "001",
        "TipoCostoText": "Costo del Lavoro",
        "Azioni": '<a href="/gest/fornitori.php?Azione=form_fornitori_dati&id_fornitori=89">x</a>',
    },
]

MANUAL_LINES_PAGE = """<html><body>
<form id="formadddoc" class="bs4_formvalidate" method="post" action="/gest/movimenti.php">
 <input type="text" id="Descrizione_0" name="Descrizione_0">
 <input type="text" id="Totale_0" name="Totale_0" value="0">
 <button onclick="DeleteThis('rigadocumento_0')">x</button>
 <input type="hidden" name="Azione" value="righe_movimenti_passivi">
 <input type="hidden" name="TipoCosto" value="L">
 <input type="hidden" name="id_fornitori" value="88">
 <input type="submit" value="CONFERMA">
</form></body></html>"""


def _manual_part(key: str, line_id: str) -> str:
    return f"""
 <div id="rigaripartizione_{key}">
   <select id="s_AI_{key}" name="s_AI_{key}" data-chiave="{key}" data-costoricavo="C"
     data-bac="L" data-id_conti_filter="4001" data-id_reparti_filter="20"
     data-id_fatture_righe="{line_id}" data-id_fornitori="88">
     <option value="ai" selected>IA</option><option value="man">Manuale</option></select>
   <input type="hidden" name="s_id_strutture_ripartizione_{key}" value="5">
   <select id="s_id_reparti_ripartizione_{key}" name="s_id_reparti_ripartizione_{key}"
     data-costoricavo="C" data-bac="L">
     <option value="0">Scegli</option><option value="20" selected>Sala</option></select>
   <select id="s_id_conti_ripartizione_{key}" name="s_id_conti_ripartizione_{key}"
     data-chiave="{key}"><option value="4001">Salari</option></select>
   <input type="checkbox" name="s_UsaPercentuale_ripartizione_{key}" value="1" checked>
   <input type="text" name="s_Percentuale_ripartizione_{key}" value="100.00">
   <input type="text" name="s_Valore_ripartizione_{key}" value="" readonly>
   <select name="s_TipoPeriodo_{key}"><option value="0">Scegli</option></select>
   <input type="text" name="s_ValorePeriodo_{key}" value="0">
   <select name="s_CostiFissi_{key}"><option value="1">Costi Fissi</option></select>
   <select name="s_RipartisciSuChiusura_{key}"><option value="1">Si</option>
     <option value="0">No</option></select>
 </div>"""


MANUAL_DRAFT_FORM = f"""<html><body>
<h4>Gestione Movimento Passivo - Personale Sala</h4>
<form id="formaddmovatt" method="post" action="/gest/movimenti.php">
 <input type="hidden" name="NumeroArticoli" value="1">
 <input type="date" name="DataDocumento" value="0000-00-00">
 <input type="text" name="Prezzo" value="5000.00">
 <select name="TipoPeriodo"><option value="M" selected>Mesi</option></select>
 <select name="MetaDa"><option value="1" selected>Inizio</option></select>
 <select name="MeseDa"><option value="0" selected>scegli</option><option value="3">Marzo</option>
   </select>
 <select name="AnnoDa"><option value="0">scegli</option><option value="2026" selected>2026</option>
   </select>
 <input type="text" name="ValorePeriodo" value="">
 <input type="hidden" name="TipoRipartizione" value="S">
 <input type="hidden" name="Totale_601" value="5000.00">
 <div id="ContainerRigheRipartizioniSingoliArticoli_601" class="fattura_riga_div"
      data-id_fatture_righe="601">
  <div class="row"><div class="col">paghe marzo <a data-toggle="modal"><i></i></a>
    <br/><small>5.000,00€</small><br/></div></div>
  {_manual_part("601_0", "601")}
  <button class="btn btn-add" data-nuova-chiave="2" data-id_fatture_righe="601"
    data-id_conti_filter="4001" data-id_fornitori="88"
    onClick="getHTMLRowRipartizioniSingoliArticoli(this, event);"></button>
 </div>
 <button class="btn btn-add" data-id_fornitori="88" data-nuova-chiave="1">pay</button>
 <input type="hidden" name="Azione" value="salvaform_gestisci_movimenti_passivi_ac">
 <input type="hidden" name="bAC" value="L">
 <input type="hidden" name="id_movimenti" value="0">
 <input type="hidden" name="id_fornitori" value="88">
 <input type="hidden" name="id_fatture" value="7001">
 <input type="hidden" name="id_cassetto_scansionati" value="0">
</form></body></html>"""

# Departments (getSelectRepartiMovimenti, SceltaAI = man) and their accounts.
MANUAL_DEPARTMENTS = [("20", "Sala"), ("21", "Ricevimento")]
MANUAL_ACCOUNTS = {"20": [("4001", "Salari")], "21": [("4101", "Salari"), ("4102", "Premi")]}
MANUAL_FLAGS = {"4001": ("1", "0"), "4101": ("1", "1")}


def manual_departments_reply(name: str) -> dict:
    options = "".join(f'<option value="{v}">{n}</option>' for v, n in MANUAL_DEPARTMENTS)
    return {
        "success": "True",
        "SelectReparti": f'<select name="{name}"><option value="0">Scegli</option>{options}'
        "</select>",
        "SelectStrutture": '<select name="s_id_strutture_ripartizione_0_0">'
        '<option value="5" selected>Hotel</option></select>',
        "SelectConti": "",
    }


def manual_accounts_reply(department_id: str, name: str) -> dict:
    options = "".join(
        f'<option value="{v}">{n}</option>' for v, n in MANUAL_ACCOUNTS.get(department_id, [])
    )
    return {"success": True, "SelectConti": f'<select name="{name}">{options}</select>'}


def manual_flags_reply(account_id: str) -> dict:
    fixed, closing = MANUAL_FLAGS.get(account_id, ("0", "0"))
    return {"success": True, "aConto": {"CostiFissi": fixed, "RipartisciSuChiusura": closing}}


def manual_new_part_reply(line_id: str, key_number: str) -> dict:
    return {
        "success": "True",
        "Html": _manual_part(f"{line_id}_{key_number}", line_id),
        "NuovaChiave": str(int(key_number) + 1),
    }
