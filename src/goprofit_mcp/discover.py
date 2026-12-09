"""Map the GoProfit web app, to find the internal endpoints.

This is a development tool. It logs in, opens the menu pages with GET only, saves the
HTML and the JavaScript files, and makes a summary of the endpoints, the form actions
("Azione" values) and the forms. The output holds real data: keep it out of git.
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
from urllib.parse import urldefrag, urljoin, urlsplit

from . import html
from .client import GoProfitClient

log = logging.getLogger(__name__)

# Links with these words can change data or end the session. Never open them.
UNSAFE_LINK = re.compile(
    r"logout|log-out|esci|disconnett|elimina|cancella|rimuovi|delete|remove|azione=",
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
    if parts.path.lower().endswith(SKIP_EXTENSIONS):
        return False
    return not UNSAFE_LINK.search(url)


def _slug(url: str) -> str:
    parts = urlsplit(url)
    name = (parts.path.strip("/") or "index") + (f"_{parts.query}" if parts.query else "")
    return re.sub(r"[^\w.-]+", "_", name)[:150]


@dataclass
class Discovery:
    pages: dict[str, dict] = field(default_factory=dict)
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
            "forms": _forms(doc),
        }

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
