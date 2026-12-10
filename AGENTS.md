# Project rules

- GoProfit has no public API. Every endpoint we use goes in `docs/API.md`, with its fields.
- Real GoProfit data stays in `capture/` (git ignores it). Never put real data in tests,
  fixtures, docs or commits. Make fixtures from captures with fake names and numbers.
- Every request that can change GoProfit data uses `write=True`. Write tools also need
  `confirm=True`. See `docs/SPECS.md`.
- Do not send many login requests. Each one can send an email code to the account owner.
- `discover` and manual tests on the real app: GET only, unless the user asks.
- Private notes (handoffs, notes with real data) go in `docs/private/`. Git ignores it.
