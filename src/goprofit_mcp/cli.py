"""Command line: goprofit-mcp serve | login | status | logout | keepalive | selftest | history |
discover."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import time
from datetime import date
from pathlib import Path

from .client import GoProfitClient, GoProfitError, LoginStatus
from .config import Settings

log = logging.getLogger("goprofit_mcp.cli")


def _client() -> GoProfitClient:
    return GoProfitClient(Settings())


async def _login(code: str | None, new_code: bool) -> int:
    async with _client() as client:
        if code:
            await client.verify_code(code)
            print("Logged in.")
            return 0

        status = await client.start_login(new_code=new_code)
        if status is LoginStatus.LOGGED_IN:
            print("Logged in. GoProfit did not ask for a code.")
            return 0
        print("GoProfit sent a login code by email.")
        if not sys.stdin.isatty():
            print("Run: goprofit-mcp login --code <CODE>")
            return 2
        await client.verify_code(input("Code: "))
        print("Logged in.")
        return 0


async def _status() -> int:
    async with _client() as client:
        session = await client.session_info()
        print(json.dumps({**client.status(), "session": session}, indent=2))
    return 0


async def _keepalive(interval: int, retry: int = 60) -> int:
    """Run until stopped. Keeps the saved session alive. Never starts a login.

    After a network error it tries again every `retry` seconds, so a short outage
    does not let the session (24 idle minutes) expire.
    """
    async with _client() as client:
        alive: bool | None = None
        while True:
            try:
                now_alive = await client.keep_alive()
            except Exception as error:  # Network errors: try again soon.
                log.warning("Keepalive failed: %s", error)
                await asyncio.sleep(min(retry, interval))
                continue
            else:
                if now_alive != alive:
                    log.info(
                        "Session %s", "active" if now_alive else "not active, waiting for login"
                    )
                alive = now_alive
            await asyncio.sleep(interval)


async def _logout() -> int:
    async with _client() as client:
        client.forget_session()
    print("The saved GoProfit session is deleted.")
    return 0


async def _selftest() -> int:
    from .selftest import run_selftest

    async with _client() as client:
        results = await run_selftest(client, date.today())
    for check in results:
        mark = "OK  " if check.ok else "FAIL"
        print(f"{mark} {check.name:32} {check.seconds:5.1f}s  {check.detail}")
    failed = sum(not check.ok for check in results)
    print(f"{len(results) - failed} passed, {failed} failed")
    return 1 if failed else 0


async def _history(suppliers: list[str], months: int, budget: int, every: bool) -> int:
    from datetime import timedelta

    from . import history, invoices, tables
    from .history import HistoryStore

    settings = Settings()
    store = HistoryStore(settings.history_path)
    since = date.today() - timedelta(days=round(months * 30.5))
    async with _client() as client:
        if every:
            page = await tables.fetch_all(
                client, tables.COSTS, max_rows=20000, params={"DataDocumentoDa": since.isoformat()}
            )
            counts: dict[str, int] = {}
            for row in page.rows:
                if row.get("supplier") and "Lavoro" not in (row.get("cost_type") or ""):
                    counts[row["supplier"]] = counts.get(row["supplier"], 0) + 1
            suppliers = sorted(counts, key=lambda name: -counts[name])
            print(f"{len(suppliers)} suppliers, {sum(counts.values())} documents")
        elif not suppliers:
            page = await tables.fetch_all(client, tables.INVOICES_TO_REVIEW, max_rows=5000)
            forms = await asyncio.gather(
                *(invoices.open_form(client, row["id"]) for row in page.rows if row.get("id")),
                return_exceptions=True,
            )
            suppliers = [f.supplier for f in forms if isinstance(f, invoices.InvoiceForm)]
        result = await history.sync(client, store, suppliers, since=since, budget=budget)
    print(f"Suppliers: {result.suppliers}  read now: {result.read}  not read: {result.unread}")
    for error in result.errors[:10]:
        print(f"Error: {error}", file=sys.stderr)
    print(json.dumps(store.counts()))
    print(f"File: {settings.history_path} (real data, stays on this computer)")
    store.close()
    return 1 if result.errors else 0


async def _discover(out: Path | None, depth: int, max_pages: int, delay: float) -> int:
    from .discover import discover

    out_dir = out or Path("capture") / time.strftime("%Y%m%d-%H%M%S")
    async with _client() as client:
        result = await discover(client, out_dir, depth=depth, max_pages=max_pages, delay=delay)
    print(f"Pages: {len(result.pages)}  Scripts: {len(result.scripts)}")
    print(f"Endpoints: {len(result.endpoints)}  Actions: {len(result.actions)}")
    print(f"Output: {out_dir}/summary.json (real data, do not commit)")
    return 0


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="goprofit-mcp", description=__doc__)
    parser.add_argument("-v", "--verbose", action="store_true", help="show debug logs")
    commands = parser.add_subparsers(dest="command", required=True)

    serve = commands.add_parser(
        "serve", help="run the MCP server: stdio by default, or HTTP on localhost with --port"
    )
    serve.add_argument(
        "--port",
        type=int,
        help="serve streamable HTTP on 127.0.0.1:PORT/mcp, one process for all local chats",
    )

    login = commands.add_parser("login", help="log in and save the session")
    login.add_argument("--code", help="the code from the GoProfit email")
    login.add_argument("--new-code", action="store_true", help="ask for a new email code")

    commands.add_parser("status", help="show the saved login state")
    commands.add_parser("logout", help="delete the saved session")

    keep = commands.add_parser(
        "keepalive", help="keep the saved session alive (runs until stopped)"
    )
    keep.add_argument("--interval", type=int, default=300, help="seconds between calls")
    keep.add_argument(
        "--retry", type=int, default=60, help="seconds before a new try after a network error"
    )

    commands.add_parser("selftest", help="check that the GoProfit pages still work (read only)")

    hist = commands.add_parser(
        "history", help="read past invoice lines for the proposals (read only)"
    )
    hist.add_argument(
        "--supplier",
        action="append",
        default=[],
        help="supplier name as in GoProfit (repeat it). Default: suppliers of the invoices "
        "to review",
    )
    hist.add_argument(
        "--all", action="store_true", help="all suppliers with cost documents (not payroll)"
    )
    hist.add_argument("--months", type=int, default=24, help="months back (default 24)")
    hist.add_argument("--budget", type=int, default=2000, help="most documents to read")

    disc = commands.add_parser("discover", help="map the web app (development tool)")
    disc.add_argument("--out", type=Path, help="output folder (default: capture/<time>)")
    disc.add_argument("--depth", type=int, default=1, help="link depth from the home page")
    disc.add_argument("--max-pages", type=int, default=150)
    disc.add_argument("--delay", type=float, default=0.5, help="seconds between requests")

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        stream=sys.stderr,
        format="%(levelname)s %(name)s: %(message)s",
    )
    if not args.verbose:
        # One line per HTTP request is too much in normal use.
        logging.getLogger("httpx2").setLevel(logging.WARNING)

    if args.command == "serve":
        from .server import mcp

        if args.port:
            # Localhost only: the endpoint has no login of its own.
            mcp.run(transport="streamable-http", host="127.0.0.1", port=args.port)
        else:
            mcp.run()
        return

    try:
        if args.command == "login":
            code = asyncio.run(_login(args.code, args.new_code))
        elif args.command == "status":
            code = asyncio.run(_status())
        elif args.command == "logout":
            code = asyncio.run(_logout())
        elif args.command == "keepalive":
            code = asyncio.run(_keepalive(args.interval, args.retry))
        elif args.command == "selftest":
            code = asyncio.run(_selftest())
        elif args.command == "history":
            code = asyncio.run(_history(args.supplier, args.months, args.budget, args.all))
        else:
            code = asyncio.run(_discover(args.out, args.depth, args.max_pages, args.delay))
    except GoProfitError as error:
        print(f"Error: {error}", file=sys.stderr)
        code = 1
    except KeyboardInterrupt:
        code = 130
    sys.exit(code)


if __name__ == "__main__":
    main()
