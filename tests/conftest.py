"""A fake GoProfit server for the tests. All data here is sample data."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qs

import httpx2
import pytest

from goprofit_mcp.client import LOGIN_ENDPOINT, SESSION_API, GoProfitClient
from goprofit_mcp.config import Settings
from goprofit_mcp.state import StateStore

BASE_URL = "https://goprofit.test"
HOME_PATH = "/panelbs4dev/home.php"

# Same structure as the real login page (forms, ids and hidden fields).
LOGIN_HTML = """<!doctype html><html><head><title>Login</title></head><body>
<div id="div_login" class="lg-section">
  <form id="form_login" class="form_login3">
    <input type="hidden" name="Azione" value="login">
    <input type="hidden" name="redirjs" value="1">
    <input type="hidden" name="page_redir" value="%2Flogin">
    <input type="hidden" name="CodiceDevice" id="CodiceDevice" value="">
    <input type="text" id="login_user" name="username">
    <input type="password" id="login_pass" name="password">
  </form>
</div>
<div id="div_login_codice" class="lg-section d-none">
  <form id="form_2factor" class="form_login3">
    <input type="hidden" name="Azione" value="login_2factor">
    <input type="hidden" name="page_redir" id="page_redir_2factor" value="%2Flogin">
    <input type="hidden" name="CodiceDevice" id="CodiceDevice_2factor" value="">
    <input type="text" id="otp_code" name="2factcode">
  </form>
</div>
</body></html>"""


def parse_multipart(request: httpx2.Request) -> dict[str, str]:
    body = request.content.decode()
    return dict(re.findall(r'name="([^"]+)"\r\n\r\n(.*?)\r\n--', body, re.S))


class FakeGoProfit:
    def __init__(
        self,
        *,
        two_factor: bool = True,
        password: str = "secret",
        code: str = "123456",
        expired_password: bool = False,
        pages: dict[str, str] | None = None,
    ) -> None:
        self.two_factor = two_factor
        self.password = password
        self.code = code
        self.expired_password = expired_password
        self.pages = pages or {HOME_PATH: "<html><title>Home</title><body>ok</body></html>"}
        self.requests: list[httpx2.Request] = []
        self.login_posts: list[dict[str, str]] = []
        self.valid: set[str] = set()
        self.waiting_code: set[str] = set()
        self.keepalive_calls = 0
        # path -> handler, for pages that need logic (lists, reports).
        self.routes: dict[str, Callable[[httpx2.Request], httpx2.Response]] = {}
        self._next_id = 0
        self.transport = httpx2.MockTransport(self.handle)

    def _session(self, request: httpx2.Request) -> str | None:
        match = re.search(r"PHPSESSID=([\w-]+)", request.headers.get("cookie", ""))
        return match.group(1) if match else None

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        sid = self._session(request)
        path = request.url.path

        if path == "/login":
            headers = {}
            if not sid:
                self._next_id += 1
                headers["set-cookie"] = f"PHPSESSID=sess{self._next_id}; path=/"
            return httpx2.Response(200, html=LOGIN_HTML, headers=headers)

        if path == LOGIN_ENDPOINT and request.method == "POST":
            return self._login(sid, parse_multipart(request))

        if path == SESSION_API:
            return self._session_api(sid, request)

        if sid in self.valid and path in self.routes:
            return self.routes[path](request)
        if sid in self.valid and path in self.pages:
            return httpx2.Response(200, html=self.pages[path])
        if sid in self.valid:
            return httpx2.Response(404, html="<html>not found</html>")
        return httpx2.Response(302, headers={"location": f"{BASE_URL}/login"})

    def _session_api(self, sid: str | None, request: httpx2.Request) -> httpx2.Response:
        if request.method == "POST":
            action = parse_qs(request.content.decode()).get("Azione", [""])[0]
        else:
            action = request.url.params.get("Azione", "")
        if sid not in self.valid:
            return httpx2.Response(200, json={"success": False})
        if action == "get_remaining_seconds":
            reply = {"success": True, "remainingSeconds": 1200, "passedSeconds": 240}
            return httpx2.Response(200, json={**reply, "lifetime": "1440"})
        if action == "upd_remaining_seconds":
            self.keepalive_calls += 1
            return httpx2.Response(200, json={"success": True})
        raise AssertionError(f"unexpected session action {action!r}")

    def _login(self, sid: str | None, fields: dict[str, str]) -> httpx2.Response:
        self.login_posts.append(fields)
        reply: dict
        if fields.get("Azione") == "login":
            if fields.get("username") != "mario" or fields.get("password") != self.password:
                reply = {"success": False, "messaggio_errore": "<b>Credenziali</b> errate"}
            elif self.expired_password:
                reply = {"success": True, "div_mostrare": ["div_updatepass"]}
            elif self.two_factor:
                self.waiting_code.add(sid or "")
                reply = {
                    "success": True,
                    "div_nascondere": ["div_login"],
                    "div_mostrare": ["div_login_codice"],
                    "parametri_settare": {
                        "CodiceDevice_2factor": "DEV-1",
                        "page_redir_2factor": "%2Fdashboard",
                    },
                }
            else:
                self.valid.add(sid or "")
                reply = {"success": True, "dest_url": "%2Fpanelbs4dev%2Fhome.php"}
        elif fields.get("Azione") == "login_2factor":
            if sid not in self.waiting_code or fields.get("2factcode") != self.code:
                reply = {"success": False, "messaggio_errore": "Codice errato"}
            else:
                self.waiting_code.discard(sid)
                self.valid.add(sid or "")
                reply = {"success": True, "dest_url": "%2Fpanelbs4dev%2Fhome.php"}
        else:
            reply = {"success": False, "return_string": "Azione sconosciuta"}
        return httpx2.Response(200, text=json.dumps(reply))


LIST_PATHS = (
    "/gest/movimenti.php",
    "/gest/dati_occupazione.php",
    "/gest/fornitori.php",
    "/gest/ricerca.php",
)


def serve_lists(fake: FakeGoProfit, rows_by_action: dict[str, list[dict]]) -> list[httpx2.Request]:
    """Serve list rows by `Azione` (with paging). Unknown actions get no rows.

    The cost search form (`form_ricerca_movimenti_passivi`) gets the sample form page.
    """
    from .fixtures import SEARCH_FORM

    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.params.get("Azione") == "form_ricerca_movimenti_passivi":
            return httpx2.Response(200, html=SEARCH_FORM)
        seen.append(request)
        rows = rows_by_action.get(request.url.params.get("Azione", ""), [])
        offset = int(request.url.params.get("offset", 0))
        limit = int(request.url.params.get("limit", 10))
        return httpx2.Response(
            200, json={"total": len(rows), "rows": rows[offset : offset + limit]}
        )

    for path in LIST_PATHS:
        fake.routes[path] = handler
    return seen


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        username="mario",
        password="secret",
        base_url=BASE_URL,
        state_dir=tmp_path / "state",
        allow_write=False,
    )


@pytest.fixture
def fake() -> FakeGoProfit:
    return FakeGoProfit()


@pytest.fixture
def make_client(settings: Settings, fake: FakeGoProfit):
    clients: list[GoProfitClient] = []

    def factory(**overrides) -> GoProfitClient:
        config = settings.model_copy(update=overrides) if overrides else settings
        client = GoProfitClient(
            config,
            store=StateStore(config.state_dir / "session.json"),
            transport=fake.transport,
        )
        clients.append(client)
        return client

    return factory
