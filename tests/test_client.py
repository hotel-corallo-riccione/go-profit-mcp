from __future__ import annotations

import asyncio
import os

import httpx2
import pytest
from pydantic import SecretStr

from goprofit_mcp.client import (
    AuthError,
    GoProfitError,
    LoginStatus,
    TwoFactorRequired,
    WriteNotAllowed,
    parse_json,
)

from .conftest import HOME_PATH, FakeGoProfit

pytestmark = pytest.mark.anyio


async def test_login_without_two_factor(make_client, fake: FakeGoProfit, settings):
    fake.two_factor = False
    client = make_client()

    assert await client.start_login() is LoginStatus.LOGGED_IN
    assert client.logged_in
    fields = fake.login_posts[0]
    assert fields["Azione"] == "login"
    assert fields["redirjs"] == "1"
    assert fields["username"] == "mario"

    state_file = settings.state_dir / "session.json"
    assert state_file.stat().st_mode & 0o777 == 0o600
    assert "secret" not in state_file.read_text()  # Never store the password.


async def test_login_with_email_code(make_client, fake: FakeGoProfit):
    client = make_client()

    assert await client.start_login() is LoginStatus.CODE_REQUIRED
    assert client.pending_two_factor and not client.logged_in

    assert await client.verify_code(" 123 456 ") is LoginStatus.LOGGED_IN
    verify = fake.login_posts[-1]
    assert verify["Azione"] == "login_2factor"
    assert verify["2factcode"] == "123456"
    # Values from parametri_settare go to the field names, not the element ids.
    assert verify["CodiceDevice"] == "DEV-1"
    assert verify["page_redir"] == "%2Fdashboard"
    assert not client.pending_two_factor


async def test_login_opens_the_start_page(make_client, fake: FakeGoProfit):
    """Like the browser. Without it, the first request gets a wrong page."""
    fake.two_factor = False
    await make_client().start_login()
    assert fake.requests[-1].method == "GET"
    assert fake.requests[-1].url.path == HOME_PATH


async def test_pending_code_is_used_again(make_client, fake: FakeGoProfit):
    client = make_client()
    await client.start_login()
    await client.start_login()
    assert len(fake.login_posts) == 1  # No second email.

    await client.start_login(new_code=True)
    assert len(fake.login_posts) == 2


async def test_pending_code_survives_restart(make_client, fake: FakeGoProfit):
    await make_client().start_login()
    second = make_client()
    assert second.pending_two_factor
    assert await second.verify_code("123456") is LoginStatus.LOGGED_IN


async def test_wrong_code(make_client):
    client = make_client()
    await client.start_login()
    with pytest.raises(AuthError, match="Codice errato"):
        await client.verify_code("000000")
    assert not client.logged_in


async def test_wrong_password_message_is_plain_text(make_client):
    client = make_client(password=SecretStr("wrong"))
    with pytest.raises(AuthError, match="refused the login: Credenziali errate"):
        await client.start_login()


async def test_expired_password(make_client, fake: FakeGoProfit):
    fake.expired_password = True
    with pytest.raises(AuthError, match="expired"):
        await make_client().start_login()


async def test_missing_credentials(make_client):
    with pytest.raises(AuthError, match="GOPROFIT_USERNAME"):
        await make_client(password=None).start_login()


async def test_verify_without_login(make_client):
    with pytest.raises(AuthError, match="No login is waiting"):
        await make_client().verify_code("123456")


async def test_verify_when_already_logged_in(make_client, fake: FakeGoProfit):
    fake.two_factor = False
    client = make_client()
    await client.start_login()
    with pytest.raises(AuthError, match="already logged in"):
        await client.verify_code("123456")


async def test_session_is_restored(make_client, fake: FakeGoProfit):
    fake.two_factor = False
    await make_client().start_login()
    posts = len(fake.login_posts)

    response = await make_client().get(HOME_PATH)
    assert response.status_code == 200
    assert len(fake.login_posts) == posts  # The saved cookie was enough.


async def test_new_login_when_session_ends(make_client, fake: FakeGoProfit):
    fake.two_factor = False
    client = make_client()
    await client.start_login()
    fake.valid.clear()  # The server ends the session.

    response = await client.get(HOME_PATH)
    assert response.status_code == 200
    assert len(fake.login_posts) == 2


async def test_session_end_needs_code(make_client, fake: FakeGoProfit):
    client = make_client()
    await client.start_login()
    await client.verify_code("123456")
    fake.valid.clear()

    with pytest.raises(TwoFactorRequired, match="goprofit_login_verify"):
        await client.get(HOME_PATH)


async def test_write_is_blocked_by_default(make_client, fake: FakeGoProfit):
    client = make_client()
    with pytest.raises(WriteNotAllowed):
        await client.post_form("/panelbs4dev/lib/x.php", {"Azione": "salva"}, write=True)
    assert fake.requests == []


async def test_write_allowed(make_client, fake: FakeGoProfit):
    fake.two_factor = False
    fake.pages["/panelbs4dev/lib/x.php"] = "{}"
    client = make_client(allow_write=True)
    response = await client.post_form("/panelbs4dev/lib/x.php", {"Azione": "salva"}, write=True)
    assert response.status_code == 200
    assert fake.requests[-1].headers["x-requested-with"] == "XMLHttpRequest"


async def test_params_are_merged_with_url_query(make_client, fake: FakeGoProfit):
    fake.two_factor = False
    fake.pages["/gest/m.php"] = "{}"
    client = make_client()
    await client.get("/gest/m.php?Azione=elenco&get_data=1", params={"limit": "5"})
    params = fake.requests[-1].url.params
    assert (params["Azione"], params["get_data"], params["limit"]) == ("elenco", "1", "5")


async def test_other_account_does_not_reuse_session(make_client, fake: FakeGoProfit):
    fake.two_factor = False
    await make_client().start_login()
    other = make_client(username="luigi")
    assert not other.logged_in


async def test_forget_session(make_client, fake: FakeGoProfit, settings):
    fake.two_factor = False
    client = make_client()
    await client.start_login()
    client.forget_session()
    assert not client.logged_in
    assert not (settings.state_dir / "session.json").exists()


async def test_session_info_and_keep_alive(make_client, fake: FakeGoProfit):
    fake.two_factor = False
    client = make_client()
    assert await client.session_info() is None  # No session: no request, no login.
    assert await client.keep_alive() is False
    assert fake.requests == []

    await client.start_login()
    info = await client.session_info()
    assert info == {"remaining_seconds": 1200, "idle_seconds": 240, "lifetime_seconds": 1440}
    assert await client.keep_alive() is True
    assert fake.keepalive_calls == 1


async def test_keep_alive_never_logs_in(make_client, fake: FakeGoProfit):
    fake.two_factor = False
    client = make_client()
    await client.start_login()
    posts = len(fake.login_posts)
    fake.valid.clear()

    assert await client.keep_alive() is False
    assert not client.logged_in
    assert len(fake.login_posts) == posts


async def test_processes_share_the_session(make_client, fake: FakeGoProfit):
    """The MCP server uses a login made later with the CLI."""
    fake.two_factor = False
    server = make_client()
    cli = make_client()
    await cli.start_login()
    posts = len(fake.login_posts)

    response = await server.get(HOME_PATH)
    assert response.status_code == 200
    assert len(fake.login_posts) == posts


async def test_code_from_other_process(make_client, fake: FakeGoProfit):
    """The MCP server asked for the code, the user types it in the CLI."""
    server = make_client()
    cli = make_client()
    await server.start_login()
    assert await cli.verify_code("123456") is LoginStatus.LOGGED_IN
    assert (await server.get(HOME_PATH)).status_code == 200


async def test_reads_are_retried(make_client, fake: FakeGoProfit):
    fake.two_factor = False
    replies = [httpx2.Response(503), httpx2.Response(200, html="ok")]
    fake.routes["/gest/x.php"] = lambda request: replies.pop(0)
    client = make_client()
    client.retry_delays = (0, 0)
    assert (await client.get("/gest/x.php")).text == "ok"

    calls = []

    def broken(request):
        calls.append(request)
        if len(calls) == 1:
            raise httpx2.ConnectError("down")
        return httpx2.Response(200, html="back")

    fake.routes["/gest/y.php"] = broken
    assert (await client.get("/gest/y.php")).text == "back"


async def test_writes_are_not_retried(make_client, fake: FakeGoProfit):
    fake.two_factor = False
    calls = []
    fake.routes["/gest/x.php"] = lambda request: calls.append(1) or httpx2.Response(503)
    client = make_client(allow_write=True)
    client.retry_delays = (0, 0)
    with pytest.raises(httpx2.HTTPStatusError):
        await client.post_form("/gest/x.php", {"Azione": "salva"}, write=True)
    assert len(calls) == 1


async def test_retries_stop(make_client, fake: FakeGoProfit):
    fake.two_factor = False
    fake.routes["/gest/x.php"] = lambda request: httpx2.Response(502)
    client = make_client()
    client.retry_delays = (0, 0)
    with pytest.raises(httpx2.HTTPStatusError):
        await client.get("/gest/x.php")


async def test_concurrency_limit(make_client, fake: FakeGoProfit):
    fake.two_factor = False
    running = {"now": 0, "max": 0}

    async def slow(request):
        running["now"] += 1
        running["max"] = max(running["max"], running["now"])
        await asyncio.sleep(0.01)
        running["now"] -= 1
        return httpx2.Response(200, html="ok")

    fake.routes["/gest/x.php"] = slow
    client = make_client(max_concurrency=2)
    await client.start_login()
    await asyncio.gather(*(client.get("/gest/x.php") for _ in range(6)))
    assert running["max"] == 2


def test_parse_json_ignores_php_warnings():
    response = httpx2.Response(200, text='\ufeffWarning: x on line 3\n{"success": true}')
    assert parse_json(response) == {"success": True}


def test_parse_json_rejects_html():
    with pytest.raises(GoProfitError, match="not JSON"):
        parse_json(httpx2.Response(200, text="<html>error</html>"))


def test_state_dir_is_private(make_client, settings):
    make_client()._save()
    assert os.stat(settings.state_dir).st_mode & 0o777 == 0o700
