"""HTTP client for the GoProfit web app (goprofit.cloud).

GoProfit has no public API. This client acts like the browser: it logs in with the
login form, keeps the PHP session cookie, and calls the same URLs as the web pages.
See docs/API.md for the endpoints that we know.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
from collections.abc import Mapping
from enum import StrEnum
from typing import Any
from urllib.parse import unquote_plus, urljoin, urlsplit

import httpx2

from . import html
from .config import Settings
from .state import PendingTwoFactor, SessionState, StateStore, StoredCookie

log = logging.getLogger(__name__)

LOGIN_PAGE = "/login"
LOGIN_ENDPOINT = "/panelbs4dev/lib/login3.php"
# Session API of the web app. Never call Azione=del_remaining_seconds: it ends the session.
SESSION_API = "/panelbs4dev/api/Session.php"
AJAX_HEADERS = {"X-Requested-With": "XMLHttpRequest"}
LOGIN_FORM_ID = "form_login"
TWO_FACTOR_FORM_ID = "form_2factor"
TWO_FACTOR_SECTION = "div_login_codice"
UPDATE_PASSWORD_SECTION = "div_updatepass"

# Defaults copied from the login page, used if the page changes or cannot be parsed.
DEFAULT_LOGIN_FIELDS = {
    "Azione": "login",
    "redirjs": "1",
    "page_redir": "%2Flogin",
    "CodiceDevice": "",
}
DEFAULT_TWO_FACTOR_FIELDS = {
    "Azione": "login_2factor",
    "page_redir": "%2Flogin",
    "CodiceDevice": "",
}
# Retry reads on these: the GoProfit server or its proxy is busy or restarting.
RETRY_STATUS = {502, 503, 504}

DEFAULT_TWO_FACTOR_IDS = {
    "page_redir_2factor": "page_redir",
    "CodiceDevice_2factor": "CodiceDevice",
}


class GoProfitError(Exception):
    """Base error. The message is safe to show to the user and the model."""


class AuthError(GoProfitError):
    """The login failed: wrong data, expired password, missing settings."""


class TwoFactorRequired(AuthError):
    """GoProfit sent a code by email. Call verify_code() with it."""


class SessionExpired(GoProfitError):
    """GoProfit still shows the login page after a new login."""


class WriteNotAllowed(GoProfitError):
    """A write was attempted while GOPROFIT_ALLOW_WRITE is false."""


class LoginStatus(StrEnum):
    LOGGED_IN = "logged_in"
    CODE_REQUIRED = "code_required"


def encode_multipart(fields: Mapping[str, str]) -> tuple[bytes, str]:
    """Encode form fields as multipart/form-data, like the browser FormData object."""
    boundary = f"----goprofit{secrets.token_hex(12)}"
    lines: list[bytes] = []
    for name, value in fields.items():
        lines.append(f"--{boundary}".encode())
        lines.append(f'Content-Disposition: form-data; name="{name}"'.encode())
        lines.append(b"")
        lines.append(str(value).encode("utf-8"))
    lines.append(f"--{boundary}--".encode())
    lines.append(b"")
    return b"\r\n".join(lines), f"multipart/form-data; boundary={boundary}"


def parse_json(response: httpx2.Response) -> dict[str, Any]:
    """Parse a JSON reply. PHP warnings or a BOM before the JSON are ignored."""
    body = response.text.lstrip("\ufeff").strip()
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        start = body.find("{")
        try:
            data = json.loads(body[start:]) if start >= 0 else None
        except json.JSONDecodeError:
            data = None
    if not isinstance(data, dict):
        raise GoProfitError(
            f"GoProfit sent a reply that is not JSON (HTTP {response.status_code}): {body[:200]!r}"
        )
    return data


class GoProfitClient:
    # Seconds to wait before each retry of a read request.
    retry_delays: tuple[float, ...] = (1.0, 3.0)

    def __init__(
        self,
        settings: Settings,
        store: StateStore | None = None,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self._store = store or StateStore(settings.state_dir / "session.json")
        self._state = self._store.load()
        self._lock = asyncio.Lock()
        # GoProfit is a small PHP server. Do not send many requests at the same time.
        self._limit = asyncio.Semaphore(max(settings.max_concurrency, 1))
        self._host = urlsplit(settings.base_url).hostname
        self._http = httpx2.AsyncClient(
            base_url=settings.base_url,
            timeout=settings.timeout,
            follow_redirects=True,
            transport=transport,
            headers={
                "User-Agent": settings.user_agent,
                "Accept-Language": "it-IT,it;q=0.9,en;q=0.8",
            },
        )
        if self._state.username and self._state.username != settings.username:
            # Another account was used before. Do not mix sessions.
            self._state = SessionState()
        self._restore_cookies()

    async def __aenter__(self) -> GoProfitClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------------ state

    @property
    def logged_in(self) -> bool:
        """True if a login worked before. The server can still end the session."""
        return self._state.logged_in_at is not None

    @property
    def pending_two_factor(self) -> bool:
        return self._state.pending_2fa is not None

    def status(self) -> dict[str, Any]:
        pending = self._state.pending_2fa
        return {
            "base_url": self.settings.base_url,
            "username": self.settings.username,
            "credentials_set": bool(self.settings.username and self.settings.password),
            "logged_in": self.logged_in,
            "logged_in_at": self._state.logged_in_at,
            "waiting_for_email_code": pending is not None,
            "code_requested_at": pending.requested_at if pending else None,
            "write_enabled": self.settings.allow_write,
        }

    def forget_session(self) -> None:
        """Delete the saved session. The next request logs in again."""
        self._http.cookies.clear()
        self._state = SessionState(username=self.settings.username)
        self._store.clear()

    def _sync_from_disk(self) -> None:
        """Use the state file if another process (CLI, keepalive) changed it."""
        disk = self._store.load()
        if disk.username != self.settings.username or disk.updated_at <= self._state.updated_at:
            return
        self._state = disk
        self._http.cookies.clear()
        self._restore_cookies()

    def _mark_logged_out(self) -> None:
        self._state.logged_in_at = None
        self._save()

    def _restore_cookies(self) -> None:
        now = time.time()
        for cookie in self._state.cookies:
            if cookie.expires is not None and cookie.expires < now:
                continue
            self._http.cookies.set(
                cookie.name, cookie.value, domain=cookie.domain, path=cookie.path
            )

    def _cookie_list(self) -> list[StoredCookie]:
        return [
            StoredCookie(
                name=c.name,
                value=c.value or "",
                domain=c.domain,
                path=c.path,
                expires=c.expires,
                secure=bool(c.secure),
            )
            for c in self._http.cookies.jar
        ]

    def _save(self) -> None:
        self._state.username = self.settings.username
        self._state.cookies = self._cookie_list()
        self._state.updated_at = time.time()
        self._store.save(self._state)

    def _save_if_cookies_changed(self) -> None:
        if self._cookie_list() != self._state.cookies:
            self._save()

    # ------------------------------------------------------------------ login

    def _credentials(self) -> tuple[str, str]:
        username = self.settings.username
        password = self.settings.password.get_secret_value() if self.settings.password else ""
        if not username or not password:
            raise AuthError(
                "GoProfit username or password is not set. "
                "Set GOPROFIT_USERNAME and GOPROFIT_PASSWORD."
            )
        return username, password

    async def _post_login(self, fields: Mapping[str, str]) -> dict[str, Any]:
        body, content_type = encode_multipart(fields)
        response = await self._http.post(
            LOGIN_ENDPOINT,
            content=body,
            headers={
                "Content-Type": content_type,
                "X-Requested-With": "XMLHttpRequest",
                "Accept": "application/json, text/javascript, */*; q=0.01",
                "Origin": self.settings.base_url,
                "Referer": f"{self.settings.base_url}{LOGIN_PAGE}",
            },
        )
        response.raise_for_status()
        return parse_json(response)

    async def start_login(self, *, new_code: bool = False) -> LoginStatus:
        """Login step 1: send username and password.

        Returns CODE_REQUIRED if GoProfit sent a code by email. To prevent many emails,
        a recent pending code is used again unless new_code is True.
        """
        username, password = self._credentials()
        self._sync_from_disk()
        pending = self._state.pending_2fa
        if (
            pending
            and not new_code
            and time.time() - pending.requested_at < self.settings.code_resend_after
        ):
            return LoginStatus.CODE_REQUIRED

        page = await self._http.get(LOGIN_PAGE)
        page.raise_for_status()
        login_fields = {**DEFAULT_LOGIN_FIELDS, **html.hidden_fields(page.text, LOGIN_FORM_ID)}
        two_factor_fields = {
            **DEFAULT_TWO_FACTOR_FIELDS,
            **html.hidden_fields(page.text, TWO_FACTOR_FORM_ID),
        }
        two_factor_ids = {
            **DEFAULT_TWO_FACTOR_IDS,
            **html.id_to_name(page.text, TWO_FACTOR_FORM_ID),
        }

        data = await self._post_login({**login_fields, "username": username, "password": password})
        self._raise_if_failed(data)

        if data.get("dest_url"):
            await self._finish_login(data["dest_url"])
            return LoginStatus.LOGGED_IN

        shown = data.get("div_mostrare") or []
        if TWO_FACTOR_SECTION in shown:
            # The server sets values in the 2FA form by element id (parametri_settare).
            for element_id, value in (data.get("parametri_settare") or {}).items():
                name = two_factor_ids.get(element_id)
                if name:
                    two_factor_fields[name] = str(value)
            self._state.pending_2fa = PendingTwoFactor(
                fields=two_factor_fields, requested_at=time.time()
            )
            self._state.logged_in_at = None
            self._save()
            log.info("GoProfit sent a login code by email")
            return LoginStatus.CODE_REQUIRED

        if UPDATE_PASSWORD_SECTION in shown:
            raise AuthError(
                "The GoProfit password has expired. Change it in the web app "
                "(https://goprofit.cloud/login), then update GOPROFIT_PASSWORD."
            )
        raise GoProfitError(f"Unknown login reply from GoProfit. Keys: {sorted(data)}")

    async def verify_code(self, code: str) -> LoginStatus:
        """Login step 2: send the code from the GoProfit email."""
        self._sync_from_disk()
        pending = self._state.pending_2fa
        if pending is None:
            if self.logged_in:
                raise AuthError("No code is needed: GoProfit is already logged in.")
            raise AuthError("No login is waiting for a code. Start the login first.")
        code = code.strip().replace(" ", "")
        if not code:
            raise AuthError("The code is empty.")

        data = await self._post_login({**pending.fields, "2factcode": code})
        self._raise_if_failed(data)
        if not data.get("dest_url"):
            raise GoProfitError(f"Unknown code reply from GoProfit. Keys: {sorted(data)}")
        await self._finish_login(data["dest_url"])
        return LoginStatus.LOGGED_IN

    def _raise_if_failed(self, data: dict[str, Any]) -> None:
        if data.get("success"):
            return
        message = data.get("messaggio_errore") or data.get("return_string") or ""
        raise AuthError(
            f"GoProfit refused the login: {html.text(str(message)) or 'no reason given'}"
        )

    async def _finish_login(self, dest_url: str) -> None:
        self._state.home_url = urljoin(self.settings.base_url + "/", unquote_plus(dest_url))
        self._state.logged_in_at = time.time()
        self._state.pending_2fa = None
        # The browser opens dest_url after the login. Without it, GoProfit sends a wrong
        # page for the first request of the new session (no report form, HTML instead of
        # JSON). A GET, so it is safe.
        try:
            await self._http.get(self._state.home_url)
        except httpx2.HTTPError as error:
            log.warning("Could not open the GoProfit start page after login: %s", error)
        self._save()
        log.info("Logged in to GoProfit")

    async def ensure_logged_in(self) -> None:
        """Log in if there is no session. Raise TwoFactorRequired if a code is needed."""
        self._sync_from_disk()
        if self.logged_in:
            return
        async with self._lock:
            self._sync_from_disk()
            if self.logged_in:
                return
            if await self.start_login() is LoginStatus.CODE_REQUIRED:
                raise TwoFactorRequired(
                    "GoProfit needs the login code that it sent by email. "
                    "Ask the user for the code, then call goprofit_login_verify."
                )

    # --------------------------------------------------------------- requests

    def _is_login_page(self, response: httpx2.Response) -> bool:
        url = response.url
        if url.host and self._host and url.host != self._host:
            return True  # Redirect to the public website: no session.
        if url.path.rstrip("/").endswith(LOGIN_PAGE):
            return True
        content_type = response.headers.get("content-type", "")
        return "html" in content_type and f'id="{LOGIN_FORM_ID}"' in response.text

    async def request(
        self,
        method: str,
        url: str,
        *,
        write: bool = False,
        ajax: bool = False,
        **kwargs: Any,
    ) -> httpx2.Response:
        """Send a request with the session. Log in again one time if the session ended.

        Set write=True for every request that can change data in GoProfit.
        """
        if write and not self.settings.allow_write:
            raise WriteNotAllowed(
                "This action changes data in GoProfit. Writes are off. "
                "Set GOPROFIT_ALLOW_WRITE=true to allow them."
            )
        if ajax:
            headers = dict(kwargs.pop("headers", None) or {})
            headers.setdefault("X-Requested-With", "XMLHttpRequest")
            kwargs["headers"] = headers
        params = kwargs.pop("params", None)
        if params:
            # httpx2 replaces the query of the URL with params. GoProfit URLs already have
            # a query (Azione=...), so merge instead.
            url = str(httpx2.URL(url).copy_merge_params(params))

        await self.ensure_logged_in()
        response = await self._send(method, url, write=write, **kwargs)
        if self._is_login_page(response):
            log.info("GoProfit session ended, logging in again")
            self._mark_logged_out()
            await self.ensure_logged_in()
            response = await self._send(method, url, write=write, **kwargs)
            if self._is_login_page(response):
                raise SessionExpired("GoProfit shows the login page after a new login.")
        response.raise_for_status()
        self._save_if_cookies_changed()
        return response

    async def _send(self, method: str, url: str, *, write: bool, **kwargs: Any) -> httpx2.Response:
        """Send with the concurrency limit. Retry reads on network errors and 502-504.

        Writes are never retried: GoProfit may have saved them before the error.
        """
        attempt = 0
        while True:
            retries_left = not write and attempt < len(self.retry_delays)
            try:
                async with self._limit:
                    response = await self._http.request(method, url, **kwargs)
            except httpx2.TransportError as error:
                if not retries_left:
                    raise
                log.warning("GoProfit request failed (%s), trying again", error)
            else:
                if response.status_code not in RETRY_STATUS or not retries_left:
                    return response
                log.warning("GoProfit answered %s, trying again", response.status_code)
            await asyncio.sleep(self.retry_delays[attempt])
            attempt += 1

    async def get(self, url: str, **kwargs: Any) -> httpx2.Response:
        return await self.request("GET", url, **kwargs)

    async def post_form(
        self, url: str, fields: Mapping[str, str], *, write: bool = False, **kwargs: Any
    ) -> httpx2.Response:
        body, content_type = encode_multipart(fields)
        headers = {"Content-Type": content_type, **(kwargs.pop("headers", None) or {})}
        return await self.request(
            "POST", url, write=write, ajax=True, content=body, headers=headers, **kwargs
        )

    async def home(self) -> httpx2.Response:
        """Get the page that GoProfit opens after login."""
        await self.ensure_logged_in()
        return await self.get(self._state.home_url or "/")

    # ---------------------------------------------------------------- session

    async def session_info(self) -> dict[str, int] | None:
        """Ask GoProfit for the time left in the session. None if there is no session.

        This call does not reset the idle timer and never starts a login.
        """
        self._sync_from_disk()
        if not self.logged_in:
            return None
        response = await self._http.get(
            SESSION_API, params={"Azione": "get_remaining_seconds"}, headers=AJAX_HEADERS
        )
        data = None if self._is_login_page(response) else parse_json(response)
        if not data or not data.get("success") or data.get("remainingSeconds") is None:
            self._mark_logged_out()
            return None
        return {
            "remaining_seconds": int(data["remainingSeconds"]),
            "idle_seconds": int(data.get("passedSeconds") or 0),
            "lifetime_seconds": int(data.get("lifetime") or 0),
        }

    async def keep_alive(self) -> bool:
        """Reset the idle timer, like the web app does. Never starts a login.

        Returns False if there is no session.
        """
        self._sync_from_disk()
        if not self.logged_in:
            return False
        response = await self._http.post(
            SESSION_API, data={"Azione": "upd_remaining_seconds"}, headers=AJAX_HEADERS
        )
        data = None if self._is_login_page(response) else parse_json(response)
        if not data or not data.get("success"):
            self._mark_logged_out()
            return False
        self._save_if_cookies_changed()
        return True
