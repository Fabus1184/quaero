"""Paths, user configuration and persisted UI state."""

import contextlib
import json
import os
import re
import sys
import tomllib
from pathlib import Path

from gi.repository import GLib

from .openrouter import DEFAULT_SEARCH_PARAMS

APP_ID = "io.github.Fabus1184.Quaero"
CONFIG_PATH = Path(GLib.get_user_config_dir()) / "quaero.toml"
CACHE_DIR = Path(GLib.get_user_cache_dir()) / "quaero"
STATE_PATH = Path(GLib.get_user_state_dir()) / "quaero" / "state.json"
OLD_NAME = "btw-llm"  # the app's name before 0.2


def migrate_old_dirs():
    """Move config, cache and state from where earlier versions kept them, once.

    The config was <config dir>/quaero/config.toml before it became a single file, and
    in the btw-llm folder before that. The newest one found is used.
    """
    for name in ("quaero", OLD_NAME):
        old = CONFIG_PATH.parent / name / "config.toml"
        if old.is_file() and not CONFIG_PATH.exists():
            try:
                old.rename(CONFIG_PATH)
            except OSError as e:
                print(f"quaero: couldn't move {old} to {CONFIG_PATH}: {e}", file=sys.stderr)
                break  # don't fall back to an even older config
            with contextlib.suppress(OSError):  # the user keeps other files there
                old.parent.rmdir()
    for new in (CACHE_DIR, STATE_PATH.parent):
        old = new.with_name(OLD_NAME)
        if old.is_dir() and not new.exists():
            try:
                old.rename(new)
            except OSError as e:
                print(f"quaero: couldn't move {old} to {new}: {e}", file=sys.stderr)

DEFAULT_CONFIG = {
    "model": "haiku",
    "models": ["haiku", "sonnet", "opus"],
    "effort": "",
    "system_prompt": (
        "You are a quick-answer assistant in a desktop popup. "
        "Give the answer first, concisely, without greetings or restating the question. "
        "Write complete sentences. Use Markdown when it helps and tag fenced code blocks "
        "with a language. Go into depth only when the question needs it."
    ),
    "width": 780,
    "height": 600,
    "claude_path": "claude",
    "extra_args": [],
    "openrouter_api_key": "",
    # Anthropic API (platform.claude.com), billed per token, separate from the subscription.
    "anthropic_api_key": "",
    # Merged into every OpenRouter request body, e.g. {reasoning = {effort = "low"}}
    "openrouter_extra": {},
    # Web search for OpenRouter models: "auto" uses your Tavily or Exa key if set
    # (free monthly quotas), else OpenRouter's paid server-side search.
    "web_search": "auto",
    "tavily_api_key": "",
    "exa_api_key": "",
    # Parameters for OpenRouter's search, see openrouter.ai/docs/features/web-search
    "openrouter_web_search": DEFAULT_SEARCH_PARAMS,
    # Pasted plain text up to this size goes into the prompt; anything bigger,
    # or text copied with formatting (editors, browsers), becomes an attachment.
    "paste_inline_max_chars": 1500,
    "paste_inline_max_lines": 25,
    # WebKit sandboxes the page that draws the UI with bubblewrap. Only if your system
    # blocks that (see README, Troubleshooting) and you accept the trade-off, set this to
    # false to run quaero's web view without the sandbox. It only ever shows its own
    # page and escaped model output, never web pages.
    "webkit_sandbox": True,
    # Window opacity, 0–1. Below 1 the desktop shows through, blurred where the compositor
    # supports it (GNOME 51+, KDE: the ext-background-effect Wayland protocol).
    "opacity": 1.0,
}

KNOWN_MODELS = {
    "haiku": ("Claude Haiku", "Fastest, great for quick questions"),
    "sonnet": ("Claude Sonnet", "Balanced speed and smarts"),
    "opus": ("Claude Opus", "Most capable, a bit slower"),
    "fable": ("Claude Fable", "Newest frontier model"),
}


def normalize_model(m):
    """Config entries are an alias string or a {id, name, desc} table."""
    if isinstance(m, str):
        m = {"id": m}
    name, desc = KNOWN_MODELS.get(m["id"], (m["id"], ""))
    return {"id": m["id"], "name": m.get("name", name), "desc": m.get("desc", desc)}


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, "rb") as f:
                cfg.update(tomllib.load(f))
        except (OSError, tomllib.TOMLDecodeError) as e:  # keep running on defaults
            print(f"quaero: ignoring broken config {CONFIG_PATH}: {e}", file=sys.stderr)
    cfg["models"] = [normalize_model(m) for m in cfg["models"]]
    ids = [m["id"] for m in cfg["models"]]
    if not cfg["model"].startswith(("or:", "api:")) and cfg["model"] not in ids:
        cfg["models"].insert(0, normalize_model(cfg["model"]))
    if not cfg["models"]:
        cfg["models"] = [normalize_model("haiku")]
    for key in KEY_NAMES:
        cfg[key] = cfg[key] or os.environ.get(key.upper(), "")
    return cfg


KEY_NAMES = ("anthropic_api_key", "openrouter_api_key", "tavily_api_key", "exa_api_key")


def write_config_value(name, value):
    """Set `name = "value"` in the config file, keeping everything else in the file as it is.

    Replaces the first top-level line that sets `name`, else adds one before the first
    [table] (or at the end). The file stays readable only by the user, since it holds keys.
    """
    try:
        text = CONFIG_PATH.read_text()
    except OSError:
        text = ""
    line = f"{name} = {json.dumps(value)}"  # a JSON string is a valid TOML basic string
    lines = text.splitlines()
    first_table = next((i for i, ln in enumerate(lines) if re.match(r"\s*\[", ln)), len(lines))
    pattern = re.compile(rf"\s*{re.escape(name)}\s*=")
    at = next((i for i, ln in enumerate(lines[:first_table]) if pattern.match(ln)), None)
    if at is None:
        while first_table and not lines[first_table - 1].strip():  # above blank lines before a table
            first_table -= 1
        lines.insert(first_table, line)
    else:
        comment = re.search(r'\s+#[^"]*$', lines[at])  # keep a trailing comment
        lines[at] = line + (comment.group(0) if comment else "")
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(lines) + "\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, CONFIG_PATH)


def move_state_keys(state):
    """Keys pasted in earlier versions lived in the state file; they belong in the config.

    Returns True if the state changed. A key already set in the config file wins.
    """
    found = {f"{p}_api_key": k for p, k in (state.pop("keys", None) or {}).items()}
    found |= {f"{p}_api_key": k for p, k in ((state.get("web") or {}).pop("keys", None) or {}).items()}
    if not found:
        return False
    try:
        with open(CONFIG_PATH, "rb") as f:
            current = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        current = {}
    for name, key in found.items():
        if name in KEY_NAMES and key and not current.get(name):
            write_config_value(name, key)
    return True


def model_ref(model):
    """Selected models are "claude:<alias>", "api:<anthropic model id>" or "or:<openrouter id>"."""
    return model if model.startswith(("claude:", "api:", "or:")) else f"claude:{model}"


def load_state():
    try:
        return json.loads(STATE_PATH.read_text())
    except (OSError, ValueError):
        return {}


def save_state(state):
    """Write the state file readable only by the user; it may hold API keys."""
    try:
        STATE_PATH.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = STATE_PATH.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(state, indent=1))
        os.chmod(tmp, 0o600)
        os.replace(tmp, STATE_PATH)
    except OSError:
        pass
