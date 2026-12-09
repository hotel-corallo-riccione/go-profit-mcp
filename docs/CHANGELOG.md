# Changelog

## Unreleased

- Project setup: Python package, `uv`, MCP SDK v2.
- Login to GoProfit with the email code (2FA). The session is saved and used again.
- New login when the GoProfit session ends.
- Write guard: changes to GoProfit data are blocked unless `GOPROFIT_ALLOW_WRITE=true`.
- MCP tools: `goprofit_status`, `goprofit_login`, `goprofit_login_verify`.
- Commands: `serve`, `login`, `status`, `logout`, `discover`.
