# GoProfit MCP

This tool connects an AI assistant (for example Claude) to your
[GoProfit](https://sito.goprofit.cloud/) account. The assistant can then read your GoProfit
data and answer questions about it.

This tool is **unofficial**. GoProfit does not make it and does not support it. It uses the
same pages as the GoProfit website. If GoProfit changes the website, this tool can stop
working until we update it.

## What you can ask

Some examples:

- "What is the GOP from January to November, compared with last year?"
- "Which departments have higher costs than last year?"
- "Show the Food & Beverage costs by month."
- "Why did the cost per meal of the restaurant go up in October?"
- "What was the RevPAR in August, compared with last year?"
- "Is the data for November complete?"
- "Which invoices make up the fish cost of the restaurant in October?"
- "Where did I book the van insurance last year?"
- "Check the costs of the last three months for mistakes."
- "How much did we spend with our coffee supplier this year?"
- "Which payments are due next week?"
- "How many room nights did we sell in August?"
- "Which invoices from the Cassetto Fiscale wait for a check?"
- "Import the invoices from the Cassetto Fiscale." (only when changes are on, see
  below)
- "Enter the March salaries of the bar: 8,000.00, of which 1,000.00 goes to the restaurant."
  (only when changes are on, see below)

The assistant can read: profit and loss reports (by department or by outlet, with
comparison to other years), the GoProfit indicators (for example cost per
meal, food cost per meal, RevPAR, labour cost), cost documents, revenue, occupancy data,
suppliers, payment due dates and invoices to check.

The assistant uses the indicators that GoProfit calculates. It does not calculate them
itself. Before it explains a month, it checks that the data of that month is complete
(for example that the payroll is entered).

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

## Connect to an AI assistant

pi: add this to `~/.pi/agent/mcp.json`, then run `pi mcp list` to check it. In an open pi
session, type `/reload`.

```json
{
  "mcpServers": {
    "goprofit": {
      "command": "uv",
      "args": ["run", "--directory", "~/projects/goprofit-mcp", "goprofit-mcp", "serve"],
      "cwd": "~/projects/goprofit-mcp",
      "timeout": 120,
      "description": "GoProfit hotel cost control: reports, costs, revenue, occupancy."
    }
  }
}
```

Some answers take more than 60 seconds (pi's default limit), so keep `"timeout": 120`.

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

### One server for several chats

`serve` starts one process for each chat. On a shared machine, run one HTTP server instead
and point every chat at it. All chats then share one process and one GoProfit session:

```sh
uv run --directory /path/to/goprofit-mcp goprofit-mcp serve --port 8802
claude mcp add --scope user --transport http goprofit http://127.0.0.1:8802/mcp
```

The server listens on 127.0.0.1 only and has no login of its own: anyone who can run
programs on the machine can use it, and with it the GoProfit login.

## The login code

GoProfit ends a login after 24 minutes without use. A new login needs a new code from
your email.

- While the assistant is open, the tool keeps the login active.
- To keep the login active all the time, run `uv run goprofit-mcp keepalive` in the
  background (see below).
- If the login ends, the assistant asks you for a new code. Copy the code from the email
  into the chat.

### Keep the login active all the time (optional)

Make the file `~/.config/systemd/user/goprofit-keepalive.service`:

```ini
[Unit]
Description=Keep the GoProfit login active

[Service]
ExecStart=/usr/bin/uv run --directory /path/to/goprofit-mcp goprofit-mcp keepalive
Restart=on-failure

[Install]
WantedBy=default.target
```

Then start it:

```sh
systemctl --user daemon-reload
systemctl --user enable --now goprofit-keepalive
```

This service does not log in by itself. If the login ends, run
`uv run goprofit-mcp login` again.

## Read only

By default the assistant can only read data. It cannot change data in GoProfit. To let it
change data, set `GOPROFIT_ALLOW_WRITE=true` in the settings file, then restart the
assistant. Do this only when you need it.

## Import invoices

When changes are on, the assistant can import the invoices from the Cassetto Fiscale, in
the same way as "Inserimento Classico" in GoProfit:

1. The assistant gets all invoices to check in one step. For each line it gets a
   proposal: the choice of GoProfit, or how you booked similar products before.
2. It checks only the lines without a good proposal. It can read the e-invoice to find
   the delivery place.
3. It shows you a short table. Nothing is saved yet.
4. When you agree, it saves the invoices in GoProfit and shows the new cost documents.

To make good proposals, the tool keeps a copy of your past invoice lines (only on this
computer, in `~/.local/state/goprofit-mcp/history.sqlite`). It finds similar products,
for example new batteries are booked like the batteries before. It fills this copy a
little at each review. To fill it at one time (this can take some minutes), run
`uv run goprofit-mcp history`.

Some rules are exact, for example "the gas bill of meter ...123 goes to account Gas
Sede 1". These go in the file `rules.toml` of the memory (see below). The tool then
applies them by itself, and the assistant does not have to check these invoices. Ask the
assistant to write the rule for you.

Every saved change is written to `~/.local/state/goprofit-mcp/audit.jsonl`.

## Enter salaries and other manual costs

When changes are on, the assistant can enter a manual cost document ("Movimento Passivo
- Manuale"), for example the salaries of one department for one month. Give it the
department and the amount. It looks at the document of the month before and does the
same: same supplier, same text, same department and account, same split. It shows you
the document first, and it tells you if the month already has a document. When you
agree, it saves the document and shows it.

## The assistant's memory

The assistant keeps notes about your hotel and your way of working in the folder
`~/.local/state/goprofit-mcp/memory/`. They are simple text files (Markdown) that you can
read and change:

- `INDEX.md`: the list of the files and when to read them. The assistant reads it first.
- One file for each task, for example `invoices.md` or `payroll.md`.
- `rules.toml`: the exact rules (see "Import invoices").

When you give the assistant a new rule or correct it, it writes the rule in the file of
the task. Then it does not ask again next time. The files stay on this computer: they
contain names of your suppliers.

Example of `INDEX.md`:

```markdown
| File | Read it for |
| --- | --- |
| `invoices.md` | All invoices: how to work, departments, suppliers. |
| `payroll.md` | Monthly salaries. |
| `rules.toml` | Exact rules. The server applies them itself. |

New rule or correction: write it in the file of the task, one line, with the date.
```

## Commands

| Command | What it does |
| --- | --- |
| `uv run goprofit-mcp login` | Log in and save the login. |
| `uv run goprofit-mcp status` | Show if you are logged in and the time left. |
| `uv run goprofit-mcp logout` | Delete the saved login. |
| `uv run goprofit-mcp keepalive` | Keep the login active. Runs until you stop it. |
| `uv run goprofit-mcp history` | Copy your past invoice lines for better proposals (read only). |
| `uv run goprofit-mcp selftest` | Check that the tool still works with GoProfit. Use it after a GoProfit update. |
| `uv run goprofit-mcp serve` | Start the tool for the AI assistant. |

## Your data

- The tool keeps the login (not the password) in `~/.local/state/goprofit-mcp/session.json`.
  Only your user can read it.
- The copy of your invoice lines (`history.sqlite`) and the log of the changes
  (`audit.jsonl`) are in the same folder. Only your user can read them.
- The tool sends your data only to GoProfit and to the AI assistant that you use.

## License

Copyright © 2026 Spado.

This tool is free software under the GNU Affero General Public License, version 3 or
later (see [LICENSE](LICENSE)). You can use it, change it and share it. If you share a
changed version, or let other people use a changed version over a network (for example
as an online service), you must also give them its source code under the same license.
There is no warranty.
