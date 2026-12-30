<div align="center">

# 🍋 LemonTrade

**Chat with ChatGPT / Codex models right in your terminal.**<br>
Web search and MCP tools, on the ChatGPT plan you already have. No API key needed.

![Python](https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white)
![Textual](https://img.shields.io/badge/UI-Textual-f2cc4d)
![LangChain](https://img.shields.io/badge/Agent-LangChain-1C3C3C?logo=langchain&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-stdio%20%7C%20HTTP-9ccc65)

<img src="docs/chat.png" alt="LemonTrade chat screen" width="820">

</div>

## ✨ Features

| Feature | What you get |
|---|---|
| 🔑 **Sign in with ChatGPT** | In your browser, or with a code over SSH |
| 🌐 **Web search** | The model searches when it needs news or prices, and links its sources |
| 🔌 **MCP** | Connect local or remote servers and manage them with `/mcp` |
| 🛡️ **Asks before running tools** | MCP tool calls wait for your approval, unless you always allow that tool |
| ⚡ **Made for the terminal** | Streaming answers with tables and code; type `/` to see all commands |

## 🚀 Installation

You need a ChatGPT plan that includes Codex. LemonTrade runs on Linux. macOS is untested; on Windows, use WSL.

**1. Install [uv](https://docs.astral.sh/uv/)**, then open a new terminal. You don't need to install Python first: `uv` takes
care of it.

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

**2. Install LemonTrade**

```bash
uv tool install git+https://github.com/maidongthuc/lemontrade.git
```

**3. Run it**

```bash
lemontrade
```

| To | Run |
|---|---|
| Update to the latest version | `uv tool upgrade lemontrade` |
| Uninstall | `uv tool uninstall lemontrade` |
| Fix `lemontrade: command not found` | `uv tool update-shell`, then open a new terminal |

## 🔑 Signing in

<div align="center">
<img src="docs/login.png" alt="Sign-in screen" width="640">
</div>

- **Sign in with your browser**: OpenAI's page opens, and LemonTrade continues by itself once you finish. If the browser does
  not open, choose `Copy link` or `Show full link`.
- **Sign in with a code**: for use over SSH. Some accounts must first turn on "device code" in ChatGPT > Settings > Security.

Your sign-in is saved in `~/.config/lemontrade/auth.json`, separate from Codex CLI. The file is not encrypted, so **never share
it**. Type `/logout` to remove it.

## ⌨️ Usage

| Key | Action | | Command | Action |
|---|---|---|---|---|
| `Enter` | Send | | `/model` | Switch model |
| `Ctrl+J` | New line | | `/mcp` | Manage MCP servers |
| `Esc` | Stop the answer | | `/new` | Start a new chat |
| `Ctrl+N` | Start a new chat | | `/copy` | Copy the last answer |
| `Ctrl+C` | Copy the selected text | | `/logout` | Sign out |
| `Ctrl+Q` | Quit | | `/help`, `/exit` | Show help, quit |

Chats are kept only while the app is open.

## 🔌 Connecting MCP servers

Type `/mcp`, choose **Add server**, then enter a name followed by a URL or a command:

```text
docs https://docs.langchain.com/mcp
files npx -y @modelcontextprotocol/server-filesystem /home/me/notes
```

<details>
<summary><b>Servers that need an API key</b></summary>

<br>

Edit `~/.config/lemontrade/mcp.json` (the same `mcpServers` format as Claude Code and Cursor), then choose `/mcp` >
**Reconnect all**:

```json
{
  "mcpServers": {
    "remote": {
      "type": "http",
      "url": "https://example.com/mcp",
      "headers": {"Authorization": "Bearer ${MY_API_KEY}"}
    },
    "local": {
      "command": "uvx",
      "args": ["some-server"],
      "env": {"API_KEY": "${MY_API_KEY}"}
    }
  }
}
```

`${MY_API_KEY}` is read from your environment, for example from `export MY_API_KEY="..."` in `~/.bashrc`. Add
`"disabled": true` to turn a server off for now.

</details>

<div align="center">
<img src="docs/approve.png" alt="Approval dialog for a tool call" width="640">
</div>

> [!WARNING]
> - Don't choose **Always allow** for tools that place orders or move money.
> - A server started with a command has full access to your account on this computer. Only add servers you trust.
> - If you press `Esc` while a tool is running, its action may already have happened.

If a server fails, select it in `/mcp` to see why. Logs of local servers are in `~/.config/lemontrade/mcp-logs/`. Servers that
require a browser sign-in (OAuth) are not supported yet.

## 🛠️ Development

### Set up once

```bash
git clone https://github.com/maidongthuc/lemontrade.git
cd lemontrade
uv tool install --editable .
```

With `--editable`, the `lemontrade` command runs the code in this folder. Edit a file, save it, restart `lemontrade`, and you
see the change. For example, the colors are in `LEMON = Theme(...)` in `src/lemontrade/app.py`.

If you had installed it from GitHub before, add `--force` to the last command.

### Get the latest code

```bash
git pull
```

Then restart `lemontrade`. Some changes need one more step:

| What changed | Also run |
|---|---|
| Only code | Nothing |
| Libraries in `pyproject.toml`, or you see `ModuleNotFoundError` | `uv tool install --editable . --reinstall` |
| You moved or renamed the folder | `uv tool install --editable . --force` in the new place |

### Save and share your changes

```bash
uv run pytest           # uses a fake OpenAI server, no account needed
git add .
git commit -m "Describe your change"
git pull --rebase       # get changes made on other computers first
git push
```

If git reports a `CONFLICT`, the same lines were changed in two places. Edit the file to keep what you want, then run `git add .`,
`git rebase --continue` and `git push`.

To pull while you have unfinished changes, run `git stash`, `git pull`, then `git stash pop`.

Your ChatGPT sign-in and MCP servers are not in git: set them up again on each computer.

### Code layout

| File in `src/lemontrade/` | Contents |
|---|---|
| `app.py` | User interface (Textual) |
| `agent.py` | Model, prompt, web search, `TOOLS` |
| `auth.py` | Sign-in, token renewal, saved session |
| `mcp.py` | MCP server connections |
| `clipboard.py` | Copying to the clipboard |

## ⚠️ Good to know

- LemonTrade is not an OpenAI product. OpenAI does not officially support this way of signing in for other apps, so it may stop
  working at any time. Chats count toward your ChatGPT plan's Codex limits.
- Answers and prices found on the web can be wrong or out of date. Nothing here is financial advice: check the source before
  you trade.
