# GoProfit MCP

This tool connects an AI assistant (for example Claude) to your
[GoProfit](https://sito.goprofit.cloud/) account. The assistant can then read your GoProfit
data and answer questions about it.

This tool is **unofficial**. GoProfit does not make it and does not support it. It uses the
same pages as the GoProfit website. If GoProfit changes the website, this tool can stop
working until we update it.

**Status:** early work. Login works. Data tools are not ready yet.

## What you need

- A GoProfit account (username and password).
- Access to the email address of the account. GoProfit sends a login code to it.
- `uv`, a tool that runs Python programs. On CachyOS or Arch Linux: `sudo pacman -S uv`.

## Set up

1. Make the settings file:

   ```sh
   mkdir -p ~/.config/goprofit-mcp
   cp .env.example ~/.config/goprofit-mcp/config.env
   chmod 600 ~/.config/goprofit-mcp/config.env
   ```

2. Open `~/.config/goprofit-mcp/config.env` and write your GoProfit username and password.

3. Log in one time:

   ```sh
   uv run goprofit-mcp login
   ```

   GoProfit sends a code to your email. Type the code when the tool asks for it.

## Connect to Claude

Claude Code:

```sh
claude mcp add goprofit -- uv run --directory /path/to/goprofit-mcp goprofit-mcp serve
```

Claude Desktop: add this to `claude_desktop_config.json`. Use the full path to `uv` (find
it with `which uv`):

```json
{
  "mcpServers": {
    "goprofit": {
      "command": "/usr/bin/uv",
      "args": ["run", "--directory", "/path/to/goprofit-mcp", "goprofit-mcp", "serve"]
    }
  }
}
```

## The login code

GoProfit sends a code by email when you log in. If the login ends, the assistant asks you
for a new code. Copy the code from the email into the chat.

## Read only

By default the assistant can only read data. It cannot change data in GoProfit. To let it
change data, set `GOPROFIT_ALLOW_WRITE=true` in the settings file. Do this only when you
need it.

## Commands

| Command | What it does |
| --- | --- |
| `uv run goprofit-mcp login` | Log in and save the login. |
| `uv run goprofit-mcp status` | Show if you are logged in. |
| `uv run goprofit-mcp logout` | Delete the saved login. |
| `uv run goprofit-mcp serve` | Start the tool for the AI assistant. |

## Your data

- The tool keeps the login (not the password) in `~/.local/state/goprofit-mcp/session.json`.
  Only your user can read it.
- The tool sends your data only to GoProfit and to the AI assistant that you use.
