"""Convert GoProfit values (Italian formats, HTML fragments) to clean Python values."""

from __future__ import annotations

import json
import re
from html import unescape
from typing import Any

MONTHS_IT = [
    "gennaio",
    "febbraio",
    "marzo",
    "aprile",
    "maggio",
    "giugno",
    "luglio",
    "agosto",
    "settembre",
    "ottobre",
    "novembre",
    "dicembre",
]

_TAG = re.compile(r"<[^>]+>")
_BR = re.compile(r"<br\s*/?>", re.IGNORECASE)
_DATE_IT = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
_DATE_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def text(value: Any) -> str | None:
    """Plain text without HTML tags and entities. Empty and 'None' become None."""
    if value is None:
        return None
    result = str(value)
    if "<" in result or "&" in result:
        result = unescape(_TAG.sub(" ", _BR.sub(" ", result)))
    result = " ".join(result.split())
    return None if result in ("", "None", "null") else result


def first_line(value: Any) -> str | None:
    """Text before the first <br>. GoProfit adds a counter (for example '2/5') after it."""
    if value is None:
        return None
    return text(_BR.split(str(value), maxsplit=1)[0])


def amount(value: Any) -> float | None:
    """'12.345,00 &euro;' -> 12345.0, '12.50' -> 12.5, 1234 -> 1234.0."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    cleaned = text(value)
    if cleaned is None:
        return None
    cleaned = cleaned.replace("€", "").replace("\xa0", "").replace(" ", "")
    if "," in cleaned:  # Italian format: 1.234,56
        cleaned = cleaned.replace(".", "").replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return None


def integer(value: Any) -> int | None:
    number = amount(value)
    return int(number) if number is not None else None


def date_iso(value: Any) -> str | None:
    """'15/03/2026' -> '2026-03-15'. ISO dates stay the same."""
    cleaned = text(value)
    if cleaned is None:
        return None
    match = _DATE_IT.match(cleaned)
    if match:
        day, month, year = match.groups()
        return f"{year}-{int(month):02d}-{int(day):02d}"
    return cleaned if _DATE_ISO.match(cleaned) else None


def month_number(name: Any) -> int | None:
    cleaned = (text(name) or "").lower()
    return MONTHS_IT.index(cleaned) + 1 if cleaned in MONTHS_IT else None


_PERIOD = re.compile(
    r"da (?:inizio|metà|meta|fine) (\w+) (\d{4}) per ([\d.,]+) (mesi|mese|anni|anno)", re.IGNORECASE
)
_RANGE = re.compile(
    r"dal (\d{1,2})/(\d{1,2})/(\d{4}) al (\d{1,2})/(\d{1,2})/(\d{4})", re.IGNORECASE
)


def parse_period(value: Any) -> tuple[str | None, int | None]:
    """Cost allocation period -> (first month 'YYYY-MM', number of months).

    'da Inizio Ottobre 2026 per 1.0 Mesi' -> ('2026-10', 1)
    'da Inizio Novembre 2026 per 12 Anni' -> ('2026-11', 144)
    'Dal 01/03/2026 al 31/05/2026' -> ('2026-03', 3)
    'Impostata per Singoli Articoli' (each line has its own period) -> (None, None)
    """
    cleaned = text(value) or ""
    match = _PERIOD.search(cleaned)
    if match:
        month = month_number(match.group(1))
        count = amount(match.group(3))
        if month and count:
            months = round(count * (12 if match.group(4).lower().startswith("ann") else 1))
            return f"{match.group(2)}-{month:02d}", max(months, 1)
    match = _RANGE.search(cleaned)
    if match:
        _, m1, y1, _, m2, y2 = (int(g) for g in match.groups())
        return f"{y1}-{m1:02d}", max((y2 - y1) * 12 + m2 - m1 + 1, 1)
    return None, None


def add_months(month: str, count: int) -> str:
    """'2026-11' + 3 -> '2027-02'."""
    year, number = (int(part) for part in month.split("-"))
    index = year * 12 + number - 1 + count
    return f"{index // 12}-{index % 12 + 1:02d}"


def find_id(fragment: Any, name: str) -> int | None:
    """Find 'name=123' (URL) or 'data-name="123"' in an HTML fragment."""
    if not fragment:
        return None
    match = re.search(rf"(?:[?&]|\b){re.escape(name)}=[\"']?(\d+)", str(fragment))
    return int(match.group(1)) if match else None


def js_array(page: str, function_name: str) -> list[Any] | None:
    """Read `function NAME() { return [...] }` from a page. None if it is not there."""
    start = page.find(f"function {function_name}()")
    if start < 0:
        return None
    bracket = page.find("[", page.find("return", start))
    if bracket < 0:
        return None
    try:
        value, _ = json.JSONDecoder().raw_decode(page, bracket)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, list) else None
