from __future__ import annotations

import asyncio

import pytest
from mcp import Client

from goprofit_mcp.server import create_server, keep_alive_loop

pytestmark = pytest.mark.anyio


@pytest.fixture
async def mcp_client(make_client):
    server = create_server(lambda: make_client())
    async with Client(server, raise_exceptions=True) as client:
        yield client


async def test_tools_are_listed(mcp_client):
    result = await mcp_client.list_tools()
    tools = {tool.name: tool for tool in result.tools}
    assert set(tools) == {"goprofit_status", "goprofit_login", "goprofit_login_verify"}
    assert tools["goprofit_status"].annotations.read_only_hint is True


async def test_status(mcp_client):
    result = await mcp_client.call_tool("goprofit_status", {})
    assert not result.is_error
    data = result.structured_content
    assert data["username"] == "mario"
    assert data["logged_in"] is False
    assert data["write_enabled"] is False


async def test_login_with_code(mcp_client):
    result = await mcp_client.call_tool("goprofit_login", {})
    assert result.structured_content["status"] == "code_required"

    wrong = await mcp_client.call_tool("goprofit_login_verify", {"code": "000000"})
    assert wrong.is_error
    assert "Codice errato" in wrong.content[0].text

    right = await mcp_client.call_tool("goprofit_login_verify", {"code": "123456"})
    assert right.structured_content["status"] == "logged_in"

    status = await mcp_client.call_tool("goprofit_status", {})
    assert status.structured_content["logged_in"] is True
    assert status.structured_content["session_seconds_left"] == 1200


async def test_keep_alive_loop(make_client, fake):
    fake.two_factor = False
    client = make_client()
    await client.start_login()
    task = asyncio.create_task(keep_alive_loop(client, 0.01))
    await asyncio.sleep(0.1)
    task.cancel()
    assert fake.keepalive_calls >= 2
