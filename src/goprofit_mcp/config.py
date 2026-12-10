"""Settings, read from environment variables and .env files."""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _xdg_dir(variable: str, fallback: str) -> Path:
    value = os.environ.get(variable)
    return Path(value) if value else Path.home() / fallback


CONFIG_DIR = _xdg_dir("XDG_CONFIG_HOME", ".config") / "goprofit-mcp"
STATE_DIR = _xdg_dir("XDG_STATE_HOME", ".local/state") / "goprofit-mcp"

# A common desktop browser. Some PHP apps treat unknown clients differently.
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


class Settings(BaseSettings):
    """All settings use the GOPROFIT_ prefix, for example GOPROFIT_USERNAME.

    Priority (high to low): environment, ./.env, ~/.config/goprofit-mcp/config.env.
    """

    model_config = SettingsConfigDict(
        env_prefix="GOPROFIT_",
        env_file=(CONFIG_DIR / "config.env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    username: str | None = None
    password: SecretStr | None = None
    base_url: str = "https://goprofit.cloud"
    state_dir: Path = STATE_DIR
    allow_write: bool = False
    # Rules for the invoice import (departments and accounts), written by the user.
    # Default: <state_dir>/rules.md. It can contain real supplier names: keep it out of git.
    rules_file: Path | None = None
    timeout: float = 30.0
    user_agent: str = DEFAULT_USER_AGENT
    # Do not ask GoProfit for a new email code before this many seconds.
    code_resend_after: int = 600
    # GoProfit ends a session after 24 idle minutes. Reset the idle timer this often
    # while the server runs. 0 turns it off.
    keepalive_interval: int = 600
    # Requests sent to GoProfit at the same time.
    max_concurrency: int = 2

    @field_validator("base_url")
    @classmethod
    def _strip_slash(cls, value: str) -> str:
        return value.rstrip("/")

    @field_validator("state_dir", "rules_file")
    @classmethod
    def _expand_user(cls, value: Path | None) -> Path | None:
        return value.expanduser() if value else None

    @property
    def rules_path(self) -> Path:
        return self.rules_file or self.state_dir / "rules.md"

    @property
    def auto_rules_path(self) -> Path:
        """Exact rules that the server applies (TOML), next to the rules file."""
        return self.rules_path.with_suffix(".toml")

    @property
    def history_path(self) -> Path:
        """SQLite copy of past invoice lines (real data, stays on this computer)."""
        return self.state_dir / "history.sqlite"

    @property
    def audit_path(self) -> Path:
        """JSON lines: one entry for each write sent to GoProfit."""
        return self.state_dir / "audit.jsonl"
