# Decisions

## D1. Python, uv and the official MCP SDK v2

Python with `uv`, as for other projects. `mcp` 2.x (`MCPServer`) is the current SDK. It
serves both MCP protocol versions (2025 and 2026-07-28) over stdio.

## D2. httpx2 for HTTP

`mcp` 2.x already depends on `httpx2` (the maintained fork of `httpx`). We use it too, so
there is one HTTP library. Tests use `httpx2.MockTransport`, so no `respx`.

## D3. Act like the browser

No public API exists. `/api/` returns 403 and is probably for PMS partners. The client
sends the same requests as the web pages: multipart form bodies (like `FormData`),
`X-Requested-With: XMLHttpRequest` on AJAX calls, and a desktop browser user agent.

## D4. Map the app with a script first

`goprofit-mcp discover` opens the pages after login (GET only, unsafe links skipped),
saves HTML and JS, and lists endpoints and `Azione` values. A browser HAR capture can add
the calls that only run after user actions. We write `docs/API.md` from these, then the
tools.

## D5. Email 2FA through the chat

The server cannot read the email code. When a code is needed, the tool error tells the
model to ask the user and call `goprofit_login_verify`. The CLI has the same flow
(`login`, then `login --code`). Each step is a separate call because the pending login is
in the state file.

Options for later:
- MCP elicitation (`Resolve` in SDK v2) to ask for the code in the host UI, if the host
  supports it.
- Read the code from the mailbox over IMAP (optional settings).
- Keep the session alive with a timer, if GoProfit ends sessions after a short idle time.

## D6. Read only first, writes behind a guard

Phase 1 has read tools only. The client already has a `write=True` flag that is blocked
unless `GOPROFIT_ALLOW_WRITE=true`. Write tools will also need `confirm=True`. See SPECS.

## D7. Session file outside the project

`$XDG_STATE_HOME/goprofit-mcp/session.json`, mode 600. The password is never written to it.
