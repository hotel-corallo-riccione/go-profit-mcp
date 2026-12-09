"""The MCP server: GoProfit tools for an AI assistant."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from typing import Annotated, Literal

import httpx2
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from .client import GoProfitClient, GoProfitError, LoginStatus
from .config import Settings

log = logging.getLogger(__name__)

INSTRUCTIONS = """\
GoProfit (goprofit.cloud) is an Italian cost control platform for hotels and other
hospitality businesses. It uses the USALI model: revenue and costs per department,
budgets, KPIs and payment due dates.

Login: GoProfit uses a code sent by email. If a tool says that a code is needed, ask
the user for the code from the GoProfit email, then call goprofit_login_verify.
Do not call goprofit_login again only to get a new code: the code stays valid for some
minutes and each call can send a new email.

This server is unofficial. It reads the same pages as the web app.
"""


@dataclass
class AppContext:
    client: GoProfitClient


class ConnectionStatus(BaseModel):
    base_url: str
    username: str | None
    credentials_set: bool
    logged_in: bool = Field(description="A login worked before. The server can still end it.")
    logged_in_at: float | None
    waiting_for_email_code: bool
    code_requested_at: float | None
    write_enabled: bool
    session_seconds_left: int | None = Field(
        default=None, description="Seconds until GoProfit ends the idle session (live check)."
    )


class LoginResult(BaseModel):
    status: Literal["logged_in", "code_required"]
    message: str


CODE_SENT = (
    "GoProfit sent a login code by email to the account owner. Ask the user for the "
    "code, then call goprofit_login_verify with it."
)


@contextmanager
def tool_errors() -> Iterator[None]:
    """Show GoProfit and network errors to the model as tool errors."""
    try:
        yield
    except GoProfitError as error:
        raise ToolError(str(error)) from error
    except httpx2.HTTPError as error:
        raise ToolError(f"Cannot reach GoProfit: {error}") from error


async def keep_alive_loop(client: GoProfitClient, interval: float) -> None:
    """Reset the GoProfit idle timer at each interval. Never starts a login."""
    while True:
        await asyncio.sleep(interval)
        try:
            if not await client.keep_alive():
                log.debug("Keepalive: no GoProfit session")
        except Exception as error:  # Network errors must not stop the loop.
            log.warning("Keepalive failed: %s", error)


def create_server(client_factory: Callable[[], GoProfitClient] | None = None) -> MCPServer:
    """Make the server. Tests give a client_factory with a fake GoProfit."""

    @asynccontextmanager
    async def lifespan(server: MCPServer) -> AsyncIterator[AppContext]:
        client = client_factory() if client_factory else GoProfitClient(Settings())
        interval = client.settings.keepalive_interval
        task = asyncio.create_task(keep_alive_loop(client, interval)) if interval > 0 else None
        try:
            yield AppContext(client=client)
        finally:
            if task:
                task.cancel()
            await client.aclose()

    mcp = MCPServer("GoProfit", instructions=INSTRUCTIONS, lifespan=lifespan)

    def client_of(ctx: Context[AppContext]) -> GoProfitClient:
        return ctx.request_context.lifespan_context.client

    @mcp.tool(
        title="GoProfit connection status",
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )
    async def goprofit_status(
        ctx: Context[AppContext],
        check: Annotated[
            bool, Field(description="Ask GoProfit if the session is still valid.")
        ] = True,
    ) -> ConnectionStatus:
        """Show the login state of the GoProfit connection. Never starts a login."""
        client = client_of(ctx)
        seconds_left = None
        if check:
            with tool_errors():
                info = await client.session_info()
            seconds_left = info["remaining_seconds"] if info else None
        return ConnectionStatus(**client.status(), session_seconds_left=seconds_left)

    @mcp.tool(
        title="Log in to GoProfit",
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True
        ),
    )
    async def goprofit_login(
        ctx: Context[AppContext],
        new_code: Annotated[
            bool,
            Field(description="Ask for a new email code, also if a recent code is pending."),
        ] = False,
    ) -> LoginResult:
        """Log in to GoProfit with the configured account.

        GoProfit can send a code by email. Then ask the user for it and call
        goprofit_login_verify. Other tools log in automatically, so use this tool only
        to log in before other work or to get a new code.
        """
        client = client_of(ctx)
        with tool_errors():
            status = await client.start_login(new_code=new_code)
        if status is LoginStatus.CODE_REQUIRED:
            return LoginResult(status="code_required", message=CODE_SENT)
        return LoginResult(status="logged_in", message="Logged in to GoProfit.")

    @mcp.tool(
        title="Send the GoProfit email code",
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False
        ),
    )
    async def goprofit_login_verify(
        ctx: Context[AppContext],
        code: Annotated[
            str,
            Field(min_length=3, max_length=20, description="The code from the GoProfit email."),
        ],
    ) -> LoginResult:
        """Finish the GoProfit login with the code that the user got by email."""
        client = client_of(ctx)
        with tool_errors():
            await client.verify_code(code)
        return LoginResult(status="logged_in", message="Logged in to GoProfit.")

    return mcp


mcp = create_server()
