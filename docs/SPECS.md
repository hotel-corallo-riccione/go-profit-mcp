# Specifications

## Goal

A local MCP server (stdio) that gives an AI assistant access to a GoProfit account.
GoProfit has no public API. The server acts like the browser and calls the internal
endpoints of the web app.

Phase 1: read-only tools. Phase 2: write tools, behind a guard.

## Components

| Module | Job |
| --- | --- |
| `config.py` | Settings from env vars and `.env` files (`GOPROFIT_` prefix). |
| `state.py` | Session file: cookies, home URL, pending 2FA fields. Mode 600, folder 700. |
| `client.py` | Login, 2FA, session reuse, new login when the session ends, write guard. |
| `html.py` | HTML helpers (form fields, plain text). |
| `discover.py` | Development tool: maps pages, scripts, endpoints and `Azione` values. |
| `server.py` | MCP server (`MCPServer`, SDK v2). Tools and server instructions. |
| `cli.py` | `serve`, `login`, `status`, `logout`, `discover`. |

## Settings

| Variable | Default | Use |
| --- | --- | --- |
| `GOPROFIT_USERNAME` | none | Login username. |
| `GOPROFIT_PASSWORD` | none | Login password. Never written to the state file. |
| `GOPROFIT_BASE_URL` | `https://goprofit.cloud` | App URL. |
| `GOPROFIT_STATE_DIR` | `$XDG_STATE_HOME/goprofit-mcp` | Session file folder. |
| `GOPROFIT_ALLOW_WRITE` | `false` | Allow requests marked `write=True`. |
| `GOPROFIT_TIMEOUT` | `30` | HTTP timeout in seconds. |
| `GOPROFIT_CODE_RESEND_AFTER` | `600` | Seconds before a new email code can be requested. |

Files read, low to high priority: `$XDG_CONFIG_HOME/goprofit-mcp/config.env`, `./.env`,
then the environment.

## Login flow

See `docs/API.md` for the request fields.

1. `GET /login`. Read the hidden fields of `form_login` and `form_2factor`, and the
   element id to field name map of `form_2factor`.
2. `POST /panelbs4dev/lib/login3.php` with `Azione=login`, username and password.
   - `dest_url` in the reply: logged in.
   - `div_mostrare` has `div_login_codice`: GoProfit sent an email code. Copy
     `parametri_settare` (keyed by element id) into the 2FA fields (keyed by name).
     Save them as `pending_2fa`.
   - `div_mostrare` has `div_updatepass`: password expired. Error.
   - `success: false`: error with `messaggio_errore` as plain text.
3. `POST` the same endpoint with `Azione=login_2factor`, the saved fields and `2factcode`.
   `dest_url` in the reply: logged in.

A pending code is used again for `GOPROFIT_CODE_RESEND_AFTER` seconds. This prevents a
new email for each tool call.

## Session handling

- Cookies are saved after each successful request and loaded at start.
- A response is a "login page" if: the final host is not the app host, the path ends with
  `/login`, or the HTML contains `id="form_login"`.
- On a login page: log in again one time, then send the request again. If a code is
  needed, raise `TwoFactorRequired`. The MCP tool shows it to the model, and the model
  asks the user for the code.
- A different `GOPROFIT_USERNAME` discards the saved session.

## Write guard

- Every client call that can change data must use `write=True`.
- `write=True` with `GOPROFIT_ALLOW_WRITE=false` raises `WriteNotAllowed` before any
  network request.
- Phase 2 plan: register write tools only when writes are on. Each write tool has
  `confirm: bool = False`. Without `confirm`, the tool returns a preview and changes
  nothing.

## MCP tools

| Tool | Read only | Job |
| --- | --- | --- |
| `goprofit_status` | yes | Local login state. No network. |
| `goprofit_login` | no | Login step 1. Can send an email code. |
| `goprofit_login_verify` | no | Login step 2 with the email code. |

Errors: `GoProfitError` and HTTP errors become `ToolError`, so the model reads the message.

## Tests

- `uv run pytest`. A fake GoProfit (`httpx2.MockTransport`) in `tests/conftest.py`.
- Only sample data in tests and fixtures. Real captures stay in `capture/` (git ignores it).
