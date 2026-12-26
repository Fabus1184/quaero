<div align="center">

# 💬 quaero

*Latin, "I seek, I ask" · pronounced KWE-ro*

[![CI](https://github.com/Fabus1184/quaero/actions/workflows/ci.yml/badge.svg)](https://github.com/Fabus1184/quaero/actions/workflows/ci.yml)
[![License: GPL-3.0](https://img.shields.io/badge/license-GPL--3.0-blue.svg)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)
![GTK 4](https://img.shields.io/badge/GTK-4-4A86CF?logo=gtk&logoColor=white)
![Linux](https://img.shields.io/badge/platform-Linux-FCC624?logo=linux&logoColor=black)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)

A hotkey popup for the Linux desktop: press a shortcut, ask, get a fast answer.
Use Claude through your **Claude subscription** or the **Claude API**, or any of
the hundreds of models on **OpenRouter**, all from one picker.

<img src="docs/montage-question.png" alt="quaero open over a terminal, answering a question about the latest Linux kernel after searching the web">
<img src="docs/montage-python.png" alt="quaero answering with a double pendulum simulation it ran and plotted in sandboxed Python">

</div>

## 🤖 Install with an AI agent

Paste this into your coding agent (Claude Code, Codex, …):

```text
Install https://github.com/Fabus1184/quaero on this machine by following its AGENTS.md.
```

## ✨ Features

- ⚡ **Fast** — a Claude process warms up while you type; Haiku typically starts
  answering in about a second.
- 🔀 **One picker, three providers** — your Claude subscription (via Claude Code),
  the Claude API and OpenRouter, side by side in one table with price, time to
  first token and speed. Sort by any column, search by name, and set the
  reasoning level right on the model. Switching models mid-chat keeps the
  conversation.
- 🐍 **Charts and files** — models can run Python in a sandbox; the images they
  make show up in the chat (click to enlarge), other files as a link.
- 🧮 **Math typeset as math** — formulas are written in TeX and rendered natively.
- 🛠️ **Tools** — web search, an exact calculator (qalc) and sandboxed Python,
  shown inline as the model uses them.
- 📝 **Markdown answers** with highlighted, copyable code blocks and tables.
- 💸 **Costs in view** — every answer shows how long it took and what it cost. OpenRouter
  reports the exact cost; Anthropic's API reports only tokens, so quaero works it out from
  Anthropic's prices as OpenRouter lists them and marks it ≈.
- 📋 **Paste anything** — short plain text lands in the prompt; images, files,
  long text and formatted text become attachments.
- 🪶 **Nothing in the background** — it starts on the hotkey and exits when
  closed. Closing discards the conversation; only settings and caches stay.

<p align="center"><img src="docs/picker.png" alt="The model picker: provider tabs and a table of models with rank, price, TTFT and speed" width="720"></p>

## 📦 Requirements

- Linux with any Wayland or X11 desktop
- Python 3.11+ with PyGObject, GTK 4, libadwaita and WebKitGTK 6.0 from your
  distribution (these can't come from pip)
- At least one model provider:
  - **Claude subscription**: [Claude Code](https://docs.anthropic.com/en/docs/claude-code)
    (the `claude` command), logged in with your Claude plan
  - **Claude API**: an [Anthropic API key](https://platform.claude.com/settings/keys),
    billed per token, separately from any subscription
  - **OpenRouter**: an [OpenRouter API key](https://openrouter.ai/keys)

| Distro | Packages |
|---|---|
| Arch | `python-gobject gtk4 libadwaita webkitgtk-6.0 python-pipx` |
| Fedora | `python3-gobject gtk4 libadwaita webkitgtk6.0 pipx` |
| Debian / Ubuntu | `python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-webkit-6.0 pipx` |

| Distro | Optional, for the calculator and Python tools |
|---|---|
| Arch | `libqalculate bubblewrap python-matplotlib` |
| Fedora | `qalculate bubblewrap python3-matplotlib` |
| Debian / Ubuntu | `qalc bubblewrap python3-matplotlib` |

## 🚀 Install

```sh
pipx install --system-site-packages git+https://github.com/Fabus1184/quaero
```

`--system-site-packages` lets the app use the GTK bindings from your distro;
everything else is installed into its own environment. This puts a `quaero`
command in `~/.local/bin`. Update with `pipx upgrade quaero`, remove with
`pipx uninstall quaero`.

<details>
<summary>Without pipx</summary>

```sh
python3 -m venv --system-site-packages ~/.local/share/quaero/venv
~/.local/share/quaero/venv/bin/pip install git+https://github.com/Fabus1184/quaero
```

The command is then `~/.local/share/quaero/venv/bin/quaero`.
</details>

<details>
<summary>Coming from btw-llm</summary>

quaero was called btw-llm before. Run `pipx uninstall btw-llm`, install as
above and point your hotkey at `quaero`. Your config, keys and settings move
over from the `btw-llm` folders on first start.
</details>

## ⌨️ Set up the hotkey

quaero is meant to be launched from a keyboard shortcut: the first press opens
it, the next press closes it. Bind any key to the `quaero` command in your
desktop's settings, using the full path (`which quaero` prints it), since
shortcut daemons often don't search `~/.local/bin`.

| Desktop | Where |
|---|---|
| GNOME | Settings → Keyboard → View and Customize Shortcuts → Custom Shortcuts → **+** |
| KDE Plasma | System Settings → Keyboard → Shortcuts → Add New → Command or Script |
| Xfce | Settings → Keyboard → Application Shortcuts → Add |
| Cinnamon | System Settings → Keyboard → Shortcuts → Custom Shortcuts → Add custom shortcut |
| Sway / i3 | `bindsym $mod+b exec ~/.local/bin/quaero` |
| Hyprland | `bind = SUPER, B, exec, ~/.local/bin/quaero` |

On tiling window managers, make the popup float by matching its app ID
`io.github.Fabus1184.Quaero`, e.g. in Sway:
`for_window [app_id="io.github.Fabus1184.Quaero"] floating enable`.

## 🎯 Use

| Key | Action |
|---|---|
| Shortcut | open; press again to close |
| Enter / Shift+Enter | send / new line |
| Esc | close (ends the conversation) |
| Ctrl+N | new chat |
| Ctrl+Shift+C | copy the last answer as Markdown |
| Ctrl+V | paste text, images or files |

Click the model at the top right to open the picker. Tab switches between
providers, typing searches, the arrow keys and Enter pick a model, and the
reasoning level sits right under the selected model. The key button at the top
right of the picker adds or replaces an API key. Your last model and per-model
reasoning levels are remembered.

## 🧰 Tools

Models call tools on their own when a question needs them. Each call shows up
in the answer as a small block that expands for details. Switch tools on or off
in the Tools menu at the bottom left; the choice is remembered.

<p align="center"><img src="docs/tools-menu.png" alt="The Tools menu: web search, calculator and Python" width="420"></p>

| Tool | What it does | Needs |
|---|---|---|
| 🔍 **Web search** | Looks up current or niche facts | See below |
| 🧮 **Calculator** | Exact math, unit and currency conversions via [qalc](https://qalculate.github.io/) | `qalc` |
| 🐍 **Python** | Real computation, charts and files | `bwrap` ([bubblewrap](https://github.com/containers/bubblewrap)) |

**Python** runs in a bubblewrap sandbox: no network, no access to your home or
any user files, a read-only system, a 20 s time limit and memory caps. That
matters because a model that just read a web page shouldn't be able to touch
your machine. Each conversation gets one writable folder in your runtime
directory (in RAM), created when Python first runs and deleted with the
conversation. Files the model chooses to show you appear below its code: images
in the chat (click to enlarge, click again to zoom where you point), anything
else as a link that opens your file manager there. Files are never opened or run.

Tools whose program isn't installed are hidden. OpenRouter models get tools only
if they support tool calling.

### 💸 What web search costs

| Model | Searches with | Cost |
|---|---|---|
| Claude subscription | Claude Code's built-in search | included in your plan (counts toward its usage limits) |
| Claude API | Anthropic's server-side search | **1¢ per search**, billed to your API key |
| OpenRouter, default | OpenRouter's [server-side search](https://openrouter.ai/docs/features/web-search) | **≈ 0.1¢ per search**, billed to your OpenRouter credits |
| OpenRouter + [Tavily](https://tavily.com) key | Tavily, from your machine | **free** up to 1,000 searches/month |
| OpenRouter + [Exa](https://exa.ai) key | Exa, from your machine | **free** up to ~$10 of searches/month |

The Tools menu shows who searches and what it costs for the current model, and
is where OpenRouter models' search provider and engine are chosen. Picking Tavily
or Exa without a key turns search off rather than falling back to paid search.

## ⚙️ Configure

Everything works without a config file. To change settings, copy
[`config.example.toml`](config.example.toml) to `~/.config/quaero.toml`;
it documents every option. A config from an earlier version, in
`~/.config/quaero/config.toml`, is moved there on the next start.

API keys live only in that file. Keys you paste in the app are written into it,
and quaero keeps it readable only by you; if you add keys by hand, run
`chmod 600 ~/.config/quaero.toml`. The environment variables
`ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY`, `TAVILY_API_KEY` and `EXA_API_KEY`
are a fallback when the file has no key.

For a see-through window like a translucent terminal, set `opacity` below 1 (e.g.
`opacity = 0.85`). On GNOME 51+ and KDE the desktop behind it is blurred, and the model
picker and Tools menu, slightly more solid, blur the part of the chat they cover.

## 🔍 How it works

- **Claude subscription**: quaero runs Claude Code as `claude -p` in stream-json
  mode, with its tools, MCP servers, settings and session saving off, so it's a
  plain chat on your plan. The model list, with what each alias currently points
  to, comes from Claude Code itself.
- **Claude API**: called with the official `anthropic` SDK, streaming, with
  prompt caching. Fable 5.1, Opus 5.5, Opus 5 and Sonnet 5.5 use Anthropic's
  [refusal fallback](https://platform.claude.com/docs/en/build-with-claude/refusals-and-fallback):
  if the model declines, another Claude model answers, and the answer says so.
- **OpenRouter**: called over its streaming chat API. The catalog is cached for
  6 hours and ranked by weekly usage; speeds marked `~` are OpenRouter's
  30-minute stats, the others your own measurements.
- **Math**: models are asked to write formulas in TeX, which quaero converts to
  MathML (via [latex2mathml](https://github.com/roniemartinez/latex2mathml)) and
  WebKit draws natively. The result is filtered so no markup but math reaches
  the page.
- Switching models mid-chat replays the conversation to the new one, so context
  carries over in both directions.
- Choices made in the app (last model, reasoning levels, tools), measured speeds
  and the subscription's model list are kept in `~/.local/state/quaero/`. It
  holds no keys.

## 🩺 Troubleshooting

- **Window opens off-center**: Wayland doesn't let apps place their own
  windows. On GNOME, `gsettings set org.gnome.mutter center-new-windows true`.
- **Claude answers with a login error**: run `claude` once in a terminal and log in.
- **"WebKit's sandbox can't start"** (or a crash mentioning `bwrap: setting up
  uid map: Permission denied`): your system blocks unprivileged user namespaces,
  which the bubblewrap sandbox of WebKitGTK (the part that draws the UI) needs.
  Ubuntu 23.10 and newer do this by default via AppArmor. The Python tool uses
  the same sandbox and is hidden in that case. Options, from narrowest to
  broadest:
  1. **Allow it for this app only** with an AppArmor profile that grants
     `userns` to quaero, as Ubuntu's AppArmor maintainers recommend; see
     [Ubuntu's notes on the restriction](https://ubuntu.com/blog/ubuntu-23-10-restricted-unprivileged-user-namespaces).
     Don't add a generic profile for `/usr/bin/bwrap`: it lets any program
     bypass the restriction, and it can clash with Ubuntu's own profiles.
  2. **Turn WebKit's sandbox off for quaero only** with `webkit_sandbox = false`
     in the config. quaero's view only shows its own page and filtered model
     output (links open in your browser), so the exposure is small, but it is a
     real reduction in protection. The Python tool stays off.
  3. **Last resort:** `sudo sysctl kernel.apparmor_restrict_unprivileged_userns=0`
     lifts the restriction for *every* program on the machine until reboot.
     It's how the CI machine runs, but it weakens your whole system, so
     prefer the options above.
- **Debugging the UI**: `QUAERO_DEBUG=1 quaero` enables the WebKit inspector
  (right-click → Inspect).

## 📜 The name

*Quaero* is Latin for "I seek" and also "I ask": the first-person form of
*quaerere*, to look for, to inquire. The same root gives English *query*,
*question*, *quest* and *inquire*, so the name covers both halves of what the
app is for: you ask, and it goes looking.

## 🛠️ Development

The architecture and conventions are in [AGENTS.md](AGENTS.md).

```sh
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/quaero           # run it
.venv/bin/pytest           # tests
.venv/bin/ruff check .     # lint
```

CI runs the tests and lint on every push, builds the package and starts the app
headless.

```
quaero/
  app.py            window, conversation flow, clipboard, files from the Python tool
  claude.py         Claude Code session and its model list
  anthropic_api.py  Claude API model list, streaming chat
  openrouter.py     OpenRouter catalog, stats, streaming chat
  content.py        attachments, message formats, money
  render.py         Markdown, code blocks, math and tool blocks → HTML
  config.py         config, state, paths
  tools.py          local tools (calculator, sandboxed Python)
  mcp.py            MCP server exposing them to Claude Code
  ui.html           the whole UI (HTML/CSS/JS)
tests/              pytest suite
```

## 📄 License

[GPL-3.0-or-later](LICENSE)
