"""Line history: how past invoice lines were booked, to propose a department and account.

GoProfit AI knows only products that it saw with the same text. We keep a local copy of
past cost document lines (description, department, account) and find similar text, for
example "Batterie AAA brand B" -> earlier "Pile AAA brand A".

The copy is a SQLite file in the state folder. It has real data: it stays on this
computer. It is filled one supplier at a time: the cost list gives the documents and
their period (one request), the edit page of each document gives its lines (one request
per document, read one time).
"""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import time
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from . import invoices, tables
from .client import GoProfitClient
from .parse import add_months, amount

# Read the cost list of a supplier again after this many seconds.
LIST_MAX_AGE = 15 * 60
MAX_DOCUMENTS_PER_SUPPLIER = 400
MIN_SCORE = 0.25
# A proposal from similar lines is confident only with this score and shared words.
CONFIDENT_SCORE = 0.45
CONFIDENT_WORDS = 2
SAME_SUPPLIER_BONUS = 1.25
TOP_MATCHES = 15

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY,
    supplier TEXT NOT NULL,
    date TEXT,
    number TEXT,
    period_start TEXT,
    period_months REAL,
    lines_read INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS documents_supplier ON documents (supplier);
CREATE TABLE IF NOT EXISTS lines (
    document_id INTEGER NOT NULL,
    position INTEGER NOT NULL,
    description TEXT NOT NULL,
    net_amount REAL,
    department_id TEXT NOT NULL,
    department TEXT NOT NULL,
    account_id TEXT NOT NULL,
    account TEXT NOT NULL,
    percent REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS lines_document ON lines (document_id);
CREATE TABLE IF NOT EXISTS suppliers (
    name TEXT PRIMARY KEY,
    listed_at REAL NOT NULL,
    document_ids TEXT NOT NULL
);
"""


def supplier_key(name: str | None) -> str:
    return " ".join((name or "").lower().split())


# ------------------------------------------------------------------------ store


@dataclass
class HistoryLine:
    document_id: int
    supplier: str
    date: str | None
    description: str
    department_id: str
    department: str
    account_id: str
    account: str
    percent: float


class HistoryStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        new = not path.exists()
        self.db = sqlite3.connect(path)
        if new:
            os.chmod(path, 0o600)
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    # documents from the cost list

    def listed(self, supplier: str, max_age: float = LIST_MAX_AGE) -> list[int] | None:
        row = self.db.execute(
            "SELECT listed_at, document_ids FROM suppliers WHERE name = ?",
            (supplier_key(supplier),),
        ).fetchone()
        if row is None or time.time() - row[0] > max_age:
            return None
        return json.loads(row[1])

    def save_listing(self, supplier: str, rows: list[dict[str, Any]]) -> list[int]:
        key = supplier_key(supplier)
        ids = []
        for row in rows:
            if not row.get("id"):
                continue
            ids.append(row["id"])
            self.db.execute(
                """INSERT INTO documents (id, supplier, date, number, period_start, period_months)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT (id) DO UPDATE SET supplier = excluded.supplier,
                     date = excluded.date, number = excluded.number,
                     period_start = excluded.period_start,
                     period_months = excluded.period_months""",
                (
                    row["id"],
                    key,
                    row.get("document_date"),
                    row.get("document_number"),
                    row.get("period_start"),
                    row.get("period_months"),
                ),
            )
        self.db.execute(
            "INSERT OR REPLACE INTO suppliers (name, listed_at, document_ids) VALUES (?, ?, ?)",
            (key, time.time(), json.dumps(ids)),
        )
        self.db.commit()
        return ids

    def unread(self, ids: Iterable[int]) -> list[int]:
        """Documents of `ids` whose lines are not read yet, newest first."""
        wanted = list(ids)
        if not wanted:
            return []
        marks = ",".join("?" * len(wanted))
        rows = self.db.execute(
            f"SELECT id, date FROM documents WHERE id IN ({marks}) AND lines_read = 0",
            wanted,
        ).fetchall()
        return [r[0] for r in sorted(rows, key=lambda r: (r[1] or "", r[0]), reverse=True)]

    def save_lines(self, document_id: int, lines: list[dict[str, Any]]) -> None:
        self.db.execute("DELETE FROM lines WHERE document_id = ?", (document_id,))
        self.db.executemany(
            """INSERT INTO lines (document_id, position, description, net_amount,
                 department_id, department, account_id, account, percent)
               VALUES (:document_id, :position, :description, :net_amount, :department_id,
                 :department, :account_id, :account, :percent)""",
            [{"document_id": document_id, **line} for line in lines],
        )
        self.db.execute("UPDATE documents SET lines_read = 1 WHERE id = ?", (document_id,))
        self.db.commit()

    def add_document(self, row: dict[str, Any], supplier: str) -> None:
        """Add one document (for example after an import) without a new listing."""
        self.db.execute(
            """INSERT OR IGNORE INTO documents
                 (id, supplier, date, number, period_start, period_months)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                row["id"],
                supplier_key(supplier),
                row.get("document_date"),
                row.get("document_number"),
                row.get("period_start"),
                row.get("period_months"),
            ),
        )
        listing = self.db.execute(
            "SELECT document_ids FROM suppliers WHERE name = ?", (supplier_key(supplier),)
        ).fetchone()
        if listing is not None:
            ids = json.loads(listing[0])
            if row["id"] not in ids:
                self.db.execute(
                    "UPDATE suppliers SET document_ids = ? WHERE name = ?",
                    (json.dumps([row["id"], *ids]), supplier_key(supplier)),
                )
        self.db.commit()

    # reading

    def all_lines(self) -> list[HistoryLine]:
        rows = self.db.execute(
            """SELECT l.document_id, d.supplier, d.date, l.description, l.department_id,
                      l.department, l.account_id, l.account, l.percent
               FROM lines l JOIN documents d ON d.id = l.document_id"""
        ).fetchall()
        return [HistoryLine(*row) for row in rows]

    def documents(self, supplier: str) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT id, date, period_start, period_months FROM documents WHERE supplier = ?",
            (supplier_key(supplier),),
        ).fetchall()
        return [
            dict(zip(("id", "date", "period_start", "period_months"), r, strict=True)) for r in rows
        ]

    def counts(self) -> dict[str, int]:
        documents, read = self.db.execute(
            "SELECT COUNT(*), COALESCE(SUM(lines_read), 0) FROM documents"
        ).fetchone()
        lines = self.db.execute("SELECT COUNT(*) FROM lines").fetchone()[0]
        suppliers = self.db.execute("SELECT COUNT(*) FROM suppliers").fetchone()[0]
        return {"suppliers": suppliers, "documents": documents, "read": read, "lines": lines}


# ---------------------------------------------------------------- page reading


def document_lines(form: invoices.InvoiceForm) -> list[dict[str, Any]]:
    """Booked lines of an existing cost document (edit page).

    Per line split ('S'): the department and account of each line part. Totals split
    ('T'): every line gets the rows of the totals tab (the line fields are not used).
    """
    fields, labels = form.fields, form.labels
    totals = []
    if fields.get("TipoRipartizione") == "T":
        index = 0
        while f"id_strutture_ripartizione_{index}" in fields:
            department_id = fields.get(f"id_reparti_ripartizione_{index}", "0")
            account_id = fields.get(f"id_conti_ripartizione_{index}", "0")
            if department_id != "0" and account_id != "0":
                totals.append(
                    {
                        "department_id": department_id,
                        "department": labels.get(f"id_reparti_ripartizione_{index}", {}).get(
                            department_id, department_id
                        ),
                        "account_id": account_id,
                        "account": labels.get(f"id_conti_ripartizione_{index}", {}).get(
                            account_id, account_id
                        ),
                        "percent": amount(fields.get(f"Percentuale_ripartizione_{index}")) or 100.0,
                    }
                )
            index += 1
    result: list[dict[str, Any]] = []
    for line in form.lines:
        parts = totals
        if not totals:
            parts = [
                {
                    "department_id": split.department.id,
                    "department": split.department.name,
                    "account_id": split.account.id,
                    "account": split.account.name,
                    "percent": split.percent or 100.0,
                }
                for split in line.splits
                if split.department and split.account
            ]
        for part in parts:
            result.append(
                {
                    "position": len(result),
                    "description": line.description,
                    "net_amount": line.net_amount,
                    **part,
                }
            )
    return result


async def read_document(client: GoProfitClient, document_id: int) -> list[dict[str, Any]]:
    response = await client.get(invoices.edit_url(document_id))
    form = invoices.parse_form(response.text, document_id, existing=True)
    return document_lines(form)


@dataclass
class SyncResult:
    suppliers: int = 0
    read: int = 0
    unread: int = 0
    errors: list[str] = field(default_factory=list)


async def list_supplier(
    client: GoProfitClient, store: HistoryStore, supplier: str, since: date
) -> list[int]:
    cached = store.listed(supplier)
    if cached is not None:
        return cached
    rows: list[dict[str, Any]] = []
    offset = 0
    while len(rows) < MAX_DOCUMENTS_PER_SUPPLIER:
        page = await tables.fetch(
            client,
            tables.COSTS,
            filters={"RagioneSociale": supplier},
            params={"DataDocumentoDa": since.isoformat()},
            offset=offset,
            limit=tables.MAX_LIMIT,
        )
        rows += page.rows
        offset += len(page.rows)
        if not page.has_more or not page.rows:
            break
    key = supplier_key(supplier)
    return store.save_listing(supplier, [r for r in rows if supplier_key(r.get("supplier")) == key])


async def sync(
    client: GoProfitClient,
    store: HistoryStore,
    suppliers: Iterable[str],
    *,
    since: date,
    budget: int,
) -> SyncResult:
    """Read the lines of up to `budget` unread documents, newest first, a fair share
    for each supplier."""
    import asyncio

    names = list(dict.fromkeys(s for s in suppliers if s))
    result = SyncResult(suppliers=len(names))
    queues: list[list[int]] = []
    for name in names:
        ids = await list_supplier(client, store, name, since)
        queues.append(store.unread(ids))
    chosen: list[int] = []
    while len(chosen) < budget and any(queues):
        for queue in queues:
            if queue and len(chosen) < budget:
                chosen.append(queue.pop(0))
    result.unread = sum(len(q) for q in queues)

    async def one(document_id: int) -> None:
        try:
            lines = await read_document(client, document_id)
        except Exception as error:  # One bad page must not stop the others.
            result.errors.append(f"document {document_id}: {error}")
            return
        store.save_lines(document_id, lines)
        result.read += 1

    await asyncio.gather(*(one(d) for d in chosen))
    return result


# --------------------------------------------------------------------- matching

STOPWORDS = {
    "da", "di", "del", "della", "dei", "delle", "per", "con", "senza", "e", "ed", "il", "lo",
    "la", "le", "gli", "i", "in", "su", "un", "una", "al", "alla", "x", "pz", "kg", "gr",
    "nr", "n", "lt", "ml", "cl", "conf", "confezione", "pacco", "made", "the", "and", "of",
    "for", "with", "to", "a", "from",
}  # fmt: skip
_WORD = re.compile(r"[a-zà-ÿ0-9]+")


def tokens(text: str) -> set[str]:
    """Words for matching: lower case, no stop words, no pure numbers, short stem."""
    result = set()
    for word in _WORD.findall(text.lower()):
        if word in STOPWORDS or word.isdigit() or len(word) < 2:
            continue
        if not any(c.isalpha() for c in word):
            continue
        if len(word) > 3 and word[-1] in "aeiouàèéìòù":
            word = word[:-1]  # pila/pile, batteria/batterie
        result.add(word)
    return result


@dataclass
class Proposal:
    department_id: str
    department: str
    account_id: str
    account: str
    source: str  # "history" (similar lines) or "supplier" (usual account of the supplier)
    share: float  # part of the similar lines that use this account
    matches: int
    example: str | None = None
    example_date: str | None = None
    best_score: float = 1.0
    shared_words: int = 0

    @property
    def confident(self) -> bool:
        if self.source == "supplier":
            return self.share >= 0.8
        return (
            self.share >= 0.75
            and self.best_score >= CONFIDENT_SCORE
            and self.shared_words >= CONFIDENT_WORDS
        )

    def reason(self) -> str:
        if self.source == "supplier":
            share = round(self.share * 100)
            return f"usual account of the supplier ({share}% of {self.matches} lines)"
        example = (self.example or "")[:60]
        when = f", {self.example_date}" if self.example_date else ""
        return f"like '{example}'{when}; {round(self.share * 100)}% of {self.matches} similar lines"


class Matcher:
    """Find similar past lines. Weights: rare words count more (IDF)."""

    def __init__(self, lines: list[HistoryLine]) -> None:
        self.lines = lines
        self.tokens = [tokens(line.description) for line in lines]
        frequency: Counter[str] = Counter()
        for words in self.tokens:
            frequency.update(words)
        total = max(len(lines), 1)
        self.idf = {w: math.log((total + 1) / (n + 0.5)) for w, n in frequency.items()}
        self.default_idf = math.log(total + 1) + 1
        self.by_supplier: dict[str, list[int]] = defaultdict(list)
        for index, line in enumerate(lines):
            self.by_supplier[line.supplier].append(index)

    def _weight(self, words: set[str]) -> float:
        return math.sqrt(sum(self.idf.get(w, self.default_idf) ** 2 for w in words)) or 1.0

    def similar(self, description: str, supplier: str | None) -> list[tuple[float, HistoryLine]]:
        return [(score, line) for score, line, _ in self._similar(description, supplier)]

    def _similar(
        self, description: str, supplier: str | None
    ) -> list[tuple[float, HistoryLine, int]]:
        # Words that no past line has cannot match. They do not change the score, so a
        # long title with brand names still matches a short one with the same key words.
        query = {word for word in tokens(description) if word in self.idf}
        if not query:
            return []
        query_norm = self._weight(query)
        key = supplier_key(supplier)
        result = []
        for words, line in zip(self.tokens, self.lines, strict=True):
            common = query & words
            if not common:
                continue
            score = sum(self.idf.get(w, self.default_idf) ** 2 for w in common) / (
                query_norm * self._weight(words)
            )
            if line.supplier == key:
                score *= SAME_SUPPLIER_BONUS
            if score >= MIN_SCORE:
                result.append((min(score, 1.0), line, len(common)))
        result.sort(key=lambda item: (item[0], item[1].date or ""), reverse=True)
        return result[:TOP_MATCHES]

    def propose(self, description: str, supplier: str | None) -> Proposal | None:
        found = self._similar(description, supplier)
        if found:
            proposal = self._vote([(score, line) for score, line, _ in found], "history")
            if proposal:
                proposal.best_score = round(found[0][0], 2)
                proposal.shared_words = found[0][2]
            return proposal
        indexes = self.by_supplier.get(supplier_key(supplier), [])
        documents = {self.lines[i].document_id for i in indexes}
        if len(documents) >= 3:
            proposal = self._vote([(1.0, self.lines[i]) for i in indexes], "supplier")
            if proposal and proposal.share >= 0.8:
                return proposal
        return None

    @staticmethod
    def _vote(matches: list[tuple[float, HistoryLine]], source: str) -> Proposal | None:
        votes: dict[tuple[str, str], float] = defaultdict(float)
        best: dict[tuple[str, str], tuple[float, HistoryLine]] = {}
        for score, line in matches:
            key = (line.department_id, line.account_id)
            votes[key] += score * line.percent / 100
            if key not in best or (score, line.date or "") > (
                best[key][0],
                best[key][1].date or "",
            ):
                best[key] = (score, line)
        total = sum(votes.values())
        if not total:
            return None
        key = max(votes, key=votes.__getitem__)
        _, example = best[key]
        return Proposal(
            department_id=example.department_id,
            department=example.department,
            account_id=example.account_id,
            account=example.account,
            source=source,
            share=round(votes[key] / total, 2),
            matches=len(matches),
            example=example.description,
            example_date=example.date,
        )


def usual_period(documents: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Most common period length and start offset (months from the document date)."""
    lengths: Counter[float] = Counter()
    offsets: Counter[int] = Counter()
    for document in documents:
        if document.get("period_months"):
            lengths[float(document["period_months"])] += 1
        start, day = document.get("period_start"), document.get("date")
        if start and day:
            offset = (int(start[:4]) - int(day[:4])) * 12 + int(start[5:7]) - int(day[5:7])
            offsets[offset] += 1
    if not lengths:
        return None
    months, count = lengths.most_common(1)[0]
    result: dict[str, Any] = {
        "months": months,
        "share": round(count / sum(lengths.values()), 2),
        "documents": sum(lengths.values()),
    }
    if offsets:
        result["start_offset"] = offsets.most_common(1)[0][0]
    return result


def period_start_for(document_date: str | None, offset: int | None) -> str | None:
    if not document_date or offset is None:
        return None
    return add_months(document_date[:7], offset)


# ----------------------------------------------------------------------- review


@dataclass
class Review:
    summary: dict[str, Any]
    proposals: dict[int, invoices.LineChoice]  # for lines without an account in GoProfit
    default_months: float | None
    rule_choices: dict[int, invoices.LineChoice] = field(default_factory=dict)  # all lines


def review_form(
    form: invoices.InvoiceForm,
    matcher: Matcher,
    store: HistoryStore,
    rule_match: Any = None,
) -> Review:
    """Proposal for each line and for the period, with the reason. Sends nothing.

    `rule_match` (rules.RuleMatch): a rule of rules.toml sets all lines.
    """
    supplier = form.supplier
    lines: list[dict[str, Any]] = []
    proposals: dict[int, invoices.LineChoice] = {}
    rule_choices: dict[int, invoices.LineChoice] = {}
    rule = rule_match.rule if rule_match else None
    status = "ready"
    if rule_match and rule_match.note:
        status = "check"
    for line in form.lines:
        split = line.splits[0] if line.splits else None
        item: dict[str, Any] = {
            "line": line.number,
            "description": line.description[:70],
            "net_amount": line.net_amount,
        }
        if rule is not None:
            item |= {
                "department": rule.department,
                "account": rule.account,
                "source": "rule",
                "why": rule.name,
            }
            rule_choices[line.number] = invoices.LineChoice(
                line.number, rule.department, rule.account
            )
            lines.append(item)
            continue
        proposal = matcher.propose(line.description, supplier)
        if split and split.account and split.department:
            item |= {
                "department": split.department.name,
                "account": split.account.name,
                "source": "GoProfit AI",
            }
            if len(line.splits) > 1:
                item["parts"] = len(line.splits)
            if proposal and proposal.confident and proposal.account_id != split.account.id:
                item["history_says"] = (
                    f"{proposal.department} / {proposal.account}: {proposal.reason()}"
                )
                status = "check" if status == "ready" else status
        elif proposal:
            item |= {
                "department": proposal.department,
                "account": proposal.account,
                "source": proposal.source,
                "confident": proposal.confident,
                "why": proposal.reason(),
            }
            proposals[line.number] = invoices.LineChoice(
                line.number, proposal.department_id, proposal.account_id
            )
            if not proposal.confident:
                status = "check" if status == "ready" else status
        else:
            item["source"] = None
            status = "needs_choice"
        lines.append(item)

    period = form.period()
    usual = usual_period(store.documents(supplier or ""))
    months = period["length"]
    period_source = "GoProfit"
    default_months = None
    if not (months or 0) > 0:
        if usual:
            months = default_months = usual["months"]
            if usual["share"] < 0.75 or usual["documents"] < 3:
                status = "check" if status == "ready" else status
            share = round(usual["share"] * 100)
            period_source = f"supplier history ({share}% of {usual['documents']} documents)"
        else:
            months, period_source = None, None
            status = "needs_choice"
    summary_period: dict[str, Any] = {
        "start": period["start"],
        "months": months,
        "source": period_source,
    }
    if usual and period_source == "GoProfit" and usual["months"] != months:
        summary_period["supplier_usual_months"] = usual["months"]
    document = form.document()
    summary = {
        "invoice_id": form.invoice_id,
        "status": status,
        "supplier": supplier,
        "date": document["date"],
        "number": document["number"],
        "net_amount": document["net_amount"],
        "period": summary_period,
        "lines": group_lines(lines),
    }
    if rule_match and rule_match.note:
        summary["rule_note"] = rule_match.note
    return Review(
        summary=summary,
        proposals=proposals,
        default_months=default_months,
        rule_choices=rule_choices,
    )


GROUP_KEYS = ("department", "account", "source", "confident", "history_says", "why")


def _line_numbers(numbers: list[int]) -> str:
    """[1, 2, 3, 5] -> '1-3, 5'."""
    parts, start, previous = [], numbers[0], numbers[0]
    for number in [*numbers[1:], None]:
        if number is not None and number == previous + 1:
            previous = number
            continue
        parts.append(str(start) if start == previous else f"{start}-{previous}")
        if number is not None:
            start = previous = number
    return ", ".join(parts)


def group_lines(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Lines with the same department, account and source become one entry."""
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for line in lines:
        if line.get("source") is None or line.get("parts"):
            key: tuple[Any, ...] = ("single", line["line"])
        else:
            key = tuple(line.get(k) for k in GROUP_KEYS)
        groups.setdefault(key, []).append(line)
    result = []
    for members in groups.values():
        if len(members) == 1:
            result.append(members[0])
            continue
        first = members[0]
        entry = {
            "lines": _line_numbers([m["line"] for m in members]),
            "description": f"{first['description']} (+{len(members) - 1} more)",
            "net_amount": round(sum(m.get("net_amount") or 0 for m in members), 2),
        }
        entry |= {k: v for k, v in first.items() if k not in ("line", "description", "net_amount")}
        result.append(entry)
    return result
