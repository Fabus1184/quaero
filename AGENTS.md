# AGENTS.md

Guidance for AI coding agents installing, configuring or working on **quaero**.
People will find the same things, longer, in [README.md](README.md).

## What it is

quaero is a hotkey popup for the Linux desktop: a keyboard shortcut opens a small
window, the user asks a question, an LLM answers in Markdown. It's a Python app (GTK 4,
libadwaita, WebKitGTK 6.0) that starts on the hotkey and exits when closed; nothing runs
in the background. It talks to three kinds of model providers, any of which is enough:

| Provider | Needs |
|---|---|
| Claude subscription | [Claude Code](https://docs.anthropic.com/en/docs/claude-code) installed and logged in (the `claude` command) |
| Claude API | an Anthropic API key, billed per token |
| OpenRouter | an OpenRouter API key |

## Installing it for a user

Work through these steps in order. Ask the user before running anything with `sudo`,
before picking their shortcut, and before entering any API key on their behalf.

### 1. System packages

GTK, libadwaita, WebKitGTK and PyGObject must come from the distribution; pip can't
install them. Python 3.11 or newer is required. The second set is optional but
recommended: the calculator tool (qalc), the sandbox for the Python tool (bubblewrap)
and matplotlib for charts.

| Distro | Required | Optional |
|---|---|---|
| Arch, Manjaro | `python-gobject gtk4 libadwaita webkitgtk-6.0 python-pipx` | `libqalculate bubblewrap python-matplotlib` |
| Fedora | `python3-gobject gtk4 libadwaita webkitgtk6.0 pipx` | `qalculate bubblewrap python3-matplotlib` |
| Debian 13+, Ubuntu 24.04+ | `python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-webkit-6.0 pipx` | `qalc bubblewrap python3-matplotlib` |

Detect the distro from `/etc/os-release`. On other distributions, find the equivalent
packages; `gir1.2-webkit-6.0` / `webkitgtk-6.0` is the one most often missing or misnamed
(it must be WebKitGTK **6.0**, the GTK 4 build, not 4.0 or 4.1).

### 2. quaero itself

```sh
pipx install --system-site-packages git+https://github.com/Fabus1184/quaero
```

`--system-site-packages` is required: it lets the app see the distro's GTK bindings.
This puts the `quaero` command in `~/.local/bin`. Without pipx:

```sh
python3 -m venv --system-site-packages ~/.local/share/quaero/venv
~/.local/share/quaero/venv/bin/pip install git+https://github.com/Fabus1184/quaero
```

Check the install with
`python3 -c "import gi; gi.require_version('WebKit', '6.0'); from gi.repository import WebKit"`
(must not fail) and `quaero` (opens the window; Esc closes it). Don't open it on the
user's screen without telling them first.

### 3. Keyboard shortcut

quaero is meant to be launched by a shortcut: the first press opens it, the next press
closes it. Use the full path from `command -v quaero`, since shortcut daemons often don't
search `~/.local/bin`. Ask which key the user wants; check it isn't taken. `Super+B` is
free on most desktops.

- **GNOME**: custom shortcuts are a list of paths in
  `org.gnome.settings-daemon.plugins.media-keys custom-keybindings`. Read the list,
  append a new path such as
  `/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/quaero/` (keep every
  existing entry; an empty list prints as `@as []`), write it back, then set the entry:
  ```sh
  key=org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/quaero/
  gsettings set "$key" name 'quaero'
  gsettings set "$key" command "$(command -v quaero)"
  gsettings set "$key" binding '<Super>b'
  ```
- **KDE Plasma**: System Settings → Keyboard → Shortcuts → Add New → Command or Script.
  Guide the user through it rather than editing KDE's config files.
- **Xfce**: `xfconf-query -c xfce4-keyboard-shortcuts -p '/commands/custom/<Super>b' -n -t string -s "$(command -v quaero)"`
- **Sway / i3**: `bindsym $mod+b exec /full/path/to/quaero`, plus for Sway
  `for_window [app_id="io.github.Fabus1184.Quaero"] floating enable`. Reload the config.
- **Hyprland**: `bind = SUPER, B, exec, /full/path/to/quaero`, and a float rule for the
  class `io.github.Fabus1184.Quaero`.

On GNOME, `gsettings set org.gnome.mutter center-new-windows true` makes the popup open
centered; offer it.

### 4. Model providers

Tell the user which providers they can use and how to connect them:

- **Claude subscription**: install Claude Code if needed, then run `claude` once in a
  terminal and log in. quaero finds the `claude` command on its own.
- **Claude API** and **OpenRouter**: the user pastes a key in quaero itself (model
  picker → key button), or it goes into `~/.config/quaero/config.toml` as
  `anthropic_api_key` / `openrouter_api_key`. The environment variables
  `ANTHROPIC_API_KEY` and `OPENROUTER_API_KEY` work as a fallback. Keys belong only in
  that config file; keep it `chmod 600`.

All other settings are optional and documented in
[config.example.toml](config.example.toml); copy it to `~/.config/quaero/config.toml`
to change any.

### Troubleshooting

- **"WebKit's sandbox can't start"** or `bwrap: setting up uid map: Permission denied`:
  the system blocks unprivileged user namespaces (Ubuntu 23.10+ does by default). Prefer
  an AppArmor profile granting `userns` to quaero only. The fallback is
  `webkit_sandbox = false` in the config, which turns off WebKit's sandbox for quaero
  only; explain that trade-off to the user. Don't change system-wide settings like
  `kernel.apparmor_restrict_unprivileged_userns` without the user asking for it.
- **`ValueError: Namespace WebKit not available`**: the WebKitGTK 6.0 typelib package is
  missing (step 1).
- **Claude answers with a login error**: run `claude` and log in.
- **Coming from btw-llm** (the old name): `pipx uninstall btw-llm`, install as above,
  point the shortcut at `quaero`. Settings move over on first start.

Update with `pipx upgrade quaero`; remove with `pipx uninstall quaero` (and the shortcut).

## Architecture

```
quaero/
  app.py            the Adw.Application: window, conversation flow, providers, clipboard,
                    the Python tool's per-chat folder and its files
  ui.html           the entire UI (HTML/CSS/JS) in one WebKit view
  render.py         Markdown → HTML: code blocks, TeX → MathML, tool blocks, file cards
  claude.py         a `claude -p` process in stream-json mode; its model list via the
                    initialize control request
  anthropic_api.py  Claude API: model list, streaming chat (anthropic SDK)
  openrouter.py     OpenRouter: catalog, speed stats, streaming chat (urllib)
  tools.py          local tools: calculator (qalc), Python in a bubblewrap sandbox
  mcp.py            MCP server exposing those tools to Claude Code
  content.py        attachments, message formats, money formatting
  config.py         config file, state file, paths, migrations
```

- **UI ↔ Python**: the page posts JSON messages through
  `window.webkit.messageHandlers.ql` (handled in `Quaero.on_js_message`); Python calls the
  page's JS functions (`setStatus`, `setAnswer`, `setMeta`, …) via `Quaero.call`.
- **One conversation, any model**: history is shared; switching models mid-chat replays
  it. A `claude` process is kept warm for subscription models.
- **Tools**: OpenRouter and API models get OpenAI/Anthropic-style tool specs and quaero
  runs the loop; Claude Code gets them through `mcp.py`. The Python tool runs in
  bubblewrap with no network and only the conversation's folder (mounted as `/work`)
  writable. Files the model lists in `show` are served to the page through the
  `quaero-work:` URI scheme, images only, nothing outside that folder.
- **Security**: model output never reaches the page as raw HTML. Markdown's raw HTML is
  off, MathML is filtered to math elements, Markdown images never load, links open in the
  browser. Keep it that way.
- **Files on disk**: `~/.config/quaero/config.toml` (settings, keys),
  `~/.local/state/quaero/state.json` (last model, levels, tools, speeds; no keys),
  `~/.cache/quaero/` (model catalogs), `$XDG_RUNTIME_DIR/quaero/` (per-chat folders,
  deleted with the chat).

## Working on the code

```sh
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest           # tests; one parses ui.html's script with node
.venv/bin/ruff check .     # lint (ruff 0.8.6, line length 110)
```

- Run GUI checks only inside a virtual display, never on the user's screen. On a Wayland
  session GTK ignores `xvfb-run` unless Wayland is hidden:
  `env -u WAYLAND_DISPLAY GDK_BACKEND=x11 dbus-run-session -- xvfb-run -a .venv/bin/quaero`.
- CI (`.github/workflows/ci.yml`) runs lint, tests, builds the wheel and starts the app
  headless; a start that's still running after 10 s counts as success.
- The UI has no build step: edit `quaero/ui.html` directly. Don't name a global JS
  variable `claude` (a test checks); it collides with `window.claude` in some viewers.
