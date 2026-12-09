"""Map the GoProfit web app, to find the internal endpoints.

This is a development tool. It logs in, opens the menu pages with GET only, saves the
HTML and the JavaScript files, and makes a summary of the endpoints, the form actions
("Azione" values), the forms and the data tables. The output holds real data: keep it
out of git.

GoProfit runs some changes with a plain GET link (for example
`?Azione=elimina_movimenti_passivi&id_movimenti=...`). So a link with an `Azione` is
opened only if the action name looks like a read action (READ_ACTION).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urldefrag, urljoin, urlsplit

from . import html
from .client import GoProfitClient

log = logging.getLogger(__name__)

# Links with these words can change data, end the session or start a big download.
UNSAFE_LINK = re.compile(
    r"logout|log-out|disconnett|elimina|cancella|rimuovi|delete|remove|del_|upd_|salva|"
    r"export|download|scarica|stampa|invia|send|duplica|importa_|esegui|sincronizza|"
    # "New record" forms: some apps make a draft record when the form opens.
    r"aggiungi|nuovo|nuova",
    re.IGNORECASE,
)
# Action names that only show data or an empty form.
READ_ACTION = re.compile(
    r"^(elenco|lista|form|ricerca|visualizza|dettaglio|scheda|report|storia|movimento_storia|"
    r"storico|scadenziario|contenuto|release|collegamenti|gest_dati|get_)",
    re.IGNORECASE,
)
SKIP_EXTENSIONS = (".pdf", ".xls", ".xlsx", ".csv", ".zip", ".doc", ".docx", ".png", ".jpg")

_QUOTED = r"""["'`]([^"'`\s]+)["'`]"""
ENDPOINT_PATTERNS = [
    re.compile(r"""["'`]((?:https?://[^"'`\s]+?)?/?[\w./-]+\.php(?:\?[^"'`\s]*)?)["'`]"""),
    re.compile(r"""\burl\s*:\s*""" + _QUOTED),
    re.compile(r"""\bajax\s*:\s*""" + _QUOTED),
    re.compile(r"""\$\.(?:get|post|getJSON)\(\s*""" + _QUOTED),
    re.compile(r"""\bfetch\(\s*""" + _QUOTED),
    re.compile(r"""data-url=["']([^"']+)["']"""),
    re.compile(r"""open_new_modal\(\s*""" + _QUOTED),
]
ACTION_PATTERNS = [
    re.compile(r"""Azione["']?\s*[:=,]\s*["'`]([\w-]+)["'`]"""),
    re.compile(r"""[?&]Azione=([\w-]+)"""),
    re.compile(r"""name=["']Azione["'][^>]*value=["']([\w-]+)["']"""),
]


def find_endpoints(source: str) -> set[str]:
    found: set[str] = set()
    for pattern in ENDPOINT_PATTERNS:
        found.update(match.group(1) for match in pattern.finditer(source))
    return {item for item in found if not item.startswith(("#", "data:"))}


def find_actions(source: str) -> set[str]:
    found: set[str] = set()
    for pattern in ACTION_PATTERNS:
        found.update(match.group(1) for match in pattern.finditer(source))
    return found


def is_safe_link(url: str, host: str) -> bool:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or parts.hostname != host:
        return False
    if parts.path.lower().endswith(SKIP_EXTENSIONS) or UNSAFE_LINK.search(url):
        return False
    actions = parse_qs(parts.query).get("Azione", [])
    return all(READ_ACTION.match(action) for action in actions)


def _slug(url: str) -> str:
    parts = urlsplit(url)
    name = (parts.path.strip("/") or "index") + (f"_{parts.query}" if parts.query else "")
    return re.sub(r"[^\w.-]+", "_", name)[:150]


@dataclass
class Discovery:
    pages: dict[str, dict] = field(default_factory=dict)
    tables: dict[str, dict] = field(default_factory=dict)  # data-url -> sample info
    scripts: dict[str, str] = field(default_factory=dict)  # url -> saved file
    external_scripts: set[str] = field(default_factory=set)
    endpoints: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    actions: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    skipped: set[str] = field(default_factory=set)

    def note(self, source_name: str, text: str) -> None:
        for endpoint in find_endpoints(text):
            self.endpoints[endpoint].add(source_name)
        for action in find_actions(text):
            self.actions[action].add(source_name)

    def summary(self) -> dict:
        return {
            "pages": self.pages,
            "tables": self.tables,
            "scripts": self.scripts,
            "external_scripts": sorted(self.external_scripts),
            "endpoints": {k: sorted(v) for k, v in sorted(self.endpoints.items())},
            "actions": {k: sorted(v) for k, v in sorted(self.actions.items())},
            "skipped_links": sorted(self.skipped),
        }


async def discover(
    client: GoProfitClient,
    out_dir: Path,
    *,
    depth: int = 1,
    max_pages: int = 150,
    delay: float = 0.5,
) -> Discovery:
    """Open the app from the home page, follow safe links to `depth`, save everything."""
    host = urlsplit(client.settings.base_url).hostname or ""
    (out_dir / "pages").mkdir(parents=True, exist_ok=True)
    (out_dir / "js").mkdir(parents=True, exist_ok=True)
    (out_dir / "tables").mkdir(parents=True, exist_ok=True)
    result = Discovery()

    start = await client.home()
    queue: list[tuple[str, int]] = [(str(start.url), 0)]
    seen: set[str] = set()

    while queue and len(result.pages) < max_pages:
        url, level = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        try:
            response = start if url == str(start.url) else await client.get(url)
        except Exception as error:  # Keep going: one bad page must not stop the map.
            log.warning("Cannot open %s: %s", url, error)
            result.pages[url] = {"error": str(error)}
            continue
        if url != str(start.url):
            await asyncio.sleep(delay)

        page_html = response.text
        file_name = f"{len(result.pages):03d}_{_slug(url)}.html"
        (out_dir / "pages" / file_name).write_text(page_html, "utf-8")
        result.note(file_name, page_html)
        doc = html.soup(page_html)
        result.pages[url] = {
            "file": file_name,
            "title": doc.title.get_text(strip=True) if doc.title else "",
            "heading": _heading(doc),
            "forms": _forms(doc),
            "tables": [],
        }

        for table in doc.find_all("table", attrs={"data-url": True}):
            data_url = urljoin(url, table["data-url"])
            result.pages[url]["tables"].append(data_url)
            if data_url not in result.tables and is_safe_link(data_url, host):
                result.tables[data_url] = await _sample_table(client, data_url, table, out_dir)
                await asyncio.sleep(delay)

        for tag in doc.find_all("script", src=True):
            script_url = urljoin(url, tag["src"])
            if urlsplit(script_url).hostname != host:
                result.external_scripts.add(script_url)
            elif script_url not in result.scripts:
                result.scripts[script_url] = await _save_script(client, script_url, out_dir, result)
                await asyncio.sleep(delay)

        if level >= depth:
            continue
        for tag in doc.find_all(["a", "iframe"]):
            target = tag.get("href") or tag.get("src")
            if not target:
                continue
            link = urldefrag(urljoin(url, target)).url
            if link in seen:
                continue
            if is_safe_link(link, host):
                queue.append((link, level + 1))
            elif urlsplit(link).hostname == host:
                result.skipped.add(link)

    summary = result.summary()
    summary["created_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False))
    return result


def _heading(doc) -> str:
    for name in ("h1", "h2", "h3", "h4"):
        tag = doc.find(name)
        if tag and tag.get_text(strip=True):
            return tag.get_text(" ", strip=True)[:120]
    return ""


async def _sample_table(client: GoProfitClient, data_url: str, table, out_dir: Path) -> dict:
    """Get one row of a bootstrap-table data URL, to learn its fields."""
    columns = [
        {"field": th.get("data-field"), "title": th.get_text(" ", strip=True)}
        for th in table.find_all("th")
    ]
    info: dict = {
        "table_id": table.get("id"),
        "side_pagination": table.get("data-side-pagination"),
        "columns": columns,
    }
    try:
        response = await client.get(data_url, ajax=True, params={"offset": "0", "limit": "1"})
        data = response.json()
    except Exception as error:
        info["error"] = str(error)
        return info
    rows = data.get("rows") if isinstance(data, dict) else data
    info["total"] = data.get("total") if isinstance(data, dict) else None
    info["row_keys"] = list(rows[0].keys()) if rows and isinstance(rows[0], dict) else []
    file_name = f"{table.get('id') or _slug(data_url)}.json"
    (out_dir / "tables" / file_name).write_text(json.dumps(data, indent=2, ensure_ascii=False))
    info["file"] = f"tables/{file_name}"
    return info


def _forms(doc) -> list[dict]:
    forms = []
    for form in doc.find_all("form"):
        inputs = []
        for tag in form.find_all(["input", "select", "textarea"]):
            kind = (tag.get("type") or tag.name).lower()
            value = "" if kind == "password" else (tag.get("value") or "")
            inputs.append(
                {"name": tag.get("name"), "id": tag.get("id"), "type": kind, "value": value}
            )
        forms.append(
            {
                "id": form.get("id"),
                "action": form.get("action"),
                "method": (form.get("method") or "get").lower(),
                "inputs": inputs,
            }
        )
    return forms


async def _save_script(client: GoProfitClient, url: str, out_dir: Path, result: Discovery) -> str:
    try:
        response = await client.get(url)
    except Exception as error:
        log.warning("Cannot get script %s: %s", url, error)
        return f"error: {error}"
    file_name = _slug(url)
    if not file_name.endswith(".js"):
        file_name += ".js"
    (out_dir / "js" / file_name).write_text(response.text, "utf-8")
    result.note(f"js/{file_name}", response.text)
    return f"js/{file_name}"
