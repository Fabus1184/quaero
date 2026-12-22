"""The window and conversation logic.

The UI is a single HTML page in a WebKit view. The page talks to Python with
`postMessage` (see on_js_message); Python drives the page by calling its JS
functions (see call).
"""

import json
import os
import shutil
import sys
import threading
import urllib.parse
import uuid
from pathlib import Path

from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, Gtk, WebKit

from . import anthropic_api, claude, content, openrouter, tools
from .config import (
    APP_ID,
    CACHE_DIR,
    load_config,
    load_state,
    migrate_old_dirs,
    model_ref,
    move_state_keys,
    save_state,
    write_config_value,
)
from .render import MATH_PROMPT, pygments_css, render_answer

UI_PAGE = Path(__file__).resolve().parent / "ui.html"
# Each conversation's folder for the Python tool; in the user's runtime dir (RAM, cleared at logout).
WORK_ROOT = Path(GLib.get_user_runtime_dir()) / "quaero"
WORK_SCHEME = "quaero-work"  # serves that folder's images to the page
DEBUG = bool(os.environ.get("QUAERO_DEBUG"))


def _now():
    return GLib.get_monotonic_time() / 1e6


class Quaero(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.state = load_state()
        if move_state_keys(self.state):
            save_state(self.state)
        self.cfg = load_config()
        # The subscription's models as Claude Code last listed them; the config's list until then.
        self.sub_models = self.state.get("sub_models") or [
            {**m, "resolved": m["id"], "efforts": claude.EFFORTS,
             "default_effort": claude.default_effort(m["id"])} for m in self.cfg["models"]]
        self.claude_ids = [m["id"] for m in self.sub_models]
        # Claude needs the Claude Code CLI; OpenRouter-only setups work without it.
        self.has_claude = shutil.which(self.cfg["claude_path"]) is not None
        self.model = model_ref(self.state.get("model") or self.cfg["model"])
        if self.model.startswith("claude:") and self.model[7:] not in self.claude_ids:
            self.model = model_ref(self.cfg["model"])
        # A claude process is kept warm even while an OpenRouter model is selected.
        self.claude_model = self.model[7:] if self.model.startswith("claude:") else self.claude_ids[0]
        self.win = None
        self.webview = None
        self.shown = False
        self.session = None  # claude.ClaudeSession
        self.stream = None  # openrouter.ChatStream of the running turn
        self.catalog = None  # openrouter.Catalog
        self.api_catalog = None  # anthropic_api.Catalog
        self.history = []  # finished turns [{"role", "content"}], shared by all models
        self.attachments = []
        self.page_ready = False
        self.pending_js = []
        self.reset_turn()

    def reset_turn(self):
        self.busy = False
        self.answer_id = None
        self.parts = []  # the answer: {"type": "text", "md"} and {"type": "tool", ...}
        self.blocks = {}  # streaming claude tool_use blocks by index
        self.round_text = ""
        self.used_tools = False
        self.turn_cost = 0
        self.turn_priced = False
        self.turn_estimate = False  # the cost was worked out here from list prices, not reported
        self.turn_fallback = None  # model that answered after a refusal fallback
        self.turn_tokens = [0, 0]  # input, output, summed over tool rounds
        self.render_source = 0
        self.turn_content = ""
        self.turn_model = None
        self.thinking = False
        self.t_send = self.t_first = 0

    # ---- lifecycle

    def do_startup(self):
        Adw.Application.do_startup(self)
        if self.cfg["webkit_sandbox"] and shutil.which("bwrap") and not tools.sandbox_works():
            # WebKit would abort while starting its sandboxed web process; explain instead.
            self.build_sandbox_error_window()
            return
        self.build_window()
        shutil.rmtree(WORK_ROOT, ignore_errors=True)  # left over if quaero ever crashed
        self.new_workspace()
        self.new_session()
        self.catalog = openrouter.Catalog(CACHE_DIR, self.provider_key("openrouter"), self.push_catalog)
        self.api_catalog = anthropic_api.Catalog(CACHE_DIR, self.push_catalog)
        self.api_catalog.set_key(self.provider_key("anthropic"))
        self.push_catalog()

    def build_sandbox_error_window(self):
        self.webview = None
        self.win = Adw.ApplicationWindow(application=self, title="quaero")
        self.win.set_default_size(560, 460)
        page = Adw.StatusPage(
            icon_name="dialog-warning-symbolic", title="WebKit's sandbox can't start",
            description=(
                "This system blocks unprivileged user namespaces, which the sandbox of "
                "WebKit (the part that draws quaero) needs. Ubuntu 23.10 and newer do this "
                "by default.\n\nSee “Troubleshooting” in the README for ways to fix this, "
                "from a per-app permission to turning the sandbox off for quaero only."))
        button = Gtk.LinkButton(uri="https://github.com/Fabus1184/quaero#-troubleshooting",
                                label="Open the README")
        button.set_halign(Gtk.Align.CENTER)
        page.set_child(button)
        self.win.set_content(page)

    def do_activate(self):
        # The first launch opens the window; launching again while focused closes it.
        if self.shown and self.win.is_active():
            self.close()
        else:
            if self.shown:
                # Behind other windows. GNOME's shortcuts pass no activation token, so
                # present() alone only triggers a "quaero is ready" notification there,
                # but a freshly mapped window gets raised: hide it and show it again.
                self.win.set_visible(False)
            self.shown = True
            self.win.present()
            if self.webview:
                self.webview.grab_focus()
                self.js("focusInput()")

    def close(self):
        """Closing ends the conversation and the app; nothing stays in the background."""
        self.win.set_visible(False)
        self.stop_stream()
        if self.session:
            self.session.close()
        self.drop_workspace()
        self.quit()

    # ---- window and page

    def build_window(self):
        self.win = Adw.ApplicationWindow(application=self, title="quaero")
        self.win.set_default_size(self.cfg["width"], self.cfg["height"])
        self.win.connect("close-request", lambda w: (self.close(), True)[1])
        self.win.add_css_class("quaero")

        css = Gtk.CssProvider()
        # See-through: GTK asks the compositor to blur what's behind the window (the
        # ext-background-effect Wayland protocol; GNOME 51+, KDE), following its rounded corners.
        see_through = ("window.quaero { background: transparent; backdrop-filter: blur(24px); }"
                       if self.see_through() else "")
        css.load_from_string("window.quaero { border-radius: 16px; }" + see_through)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        ucm = WebKit.UserContentManager()
        ucm.register_script_message_handler("ql", None)
        ucm.connect("script-message-received::ql", self.on_js_message)

        self.webview = WebKit.WebView(user_content_manager=ucm)
        context = self.webview.get_context()
        context.register_uri_scheme(WORK_SCHEME, self.on_work_request)
        context.get_security_manager().register_uri_scheme_as_secure(WORK_SCHEME)
        self.webview.set_background_color(Gdk.RGBA(0, 0, 0, 0))
        settings = self.webview.get_settings()
        settings.set_enable_developer_extras(DEBUG)
        settings.set_enable_back_forward_navigation_gestures(False)
        self.webview.connect("decide-policy", self.on_decide_policy)
        self.webview.connect("context-menu", lambda *a: not DEBUG)
        self.webview.connect("load-changed", self.on_load_changed)
        page = UI_PAGE.read_text().replace("/*PYGMENTS*/", pygments_css())
        self.webview.load_html(page, "quaero://app/")
        self.win.set_content(self.webview)

        Adw.StyleManager.get_default().connect("notify::dark", lambda *a: self.push_theme())

    def on_load_changed(self, _view, event):
        if event == WebKit.LoadEvent.FINISHED:
            self.page_ready = True
            self.push_theme()
            self.push_status()
            for script in self.pending_js:
                self.js(script)
            self.pending_js.clear()
            self.js("focusInput()")

    def on_decide_policy(self, _view, decision, kind):
        if kind in (WebKit.PolicyDecisionType.NAVIGATION_ACTION,
                    WebKit.PolicyDecisionType.NEW_WINDOW_ACTION):
            uri = decision.get_navigation_action().get_request().get_uri()
            if uri.startswith("quaero://app/") or uri == "about:blank":
                return False
            decision.ignore()
            self.open_uri(uri)
            return True
        return False

    def open_uri(self, uri):
        if not uri.startswith(("http://", "https://", "mailto:")):
            return

        def done(_source, result):
            try:
                Gio.AppInfo.launch_default_for_uri_finish(result)
            except GLib.Error as e:
                self.call("flashError", f"Couldn't open the link: {e.message}")
        # Not Gtk.UriLauncher: it goes through the desktop portal, and a portal that started before
        # the display was ready passes browsers no DISPLAY, so they exit without any error here.
        Gio.AppInfo.launch_default_for_uri_async(uri, self.win.get_display().get_app_launch_context(),
                                                 None, done)

    def js(self, script):
        if not self.page_ready:
            self.pending_js.append(script)
            return
        self.webview.evaluate_javascript(script, -1, None, None, None, None, None)

    def call(self, fn, *args):
        """Call a JS function on the page with JSON-encoded arguments."""
        self.js(f"{fn}({', '.join(json.dumps(a) for a in args)})")

    def push_theme(self):
        self.call("setTheme", Adw.StyleManager.get_default().get_dark(),
                  self.opacity() if self.see_through() else 1)

    def opacity(self):
        try:
            return min(1.0, max(0.3, float(self.cfg["opacity"])))
        except (TypeError, ValueError):
            return 1.0

    def see_through(self):
        return self.opacity() < 1

    def push_status(self):
        self.call("setStatus", self.model, self.busy, {
            "claude": self.sub_models,
            "claudeEfforts": claude.EFFORTS,
            "hasClaude": self.has_claude,
            "providers": self.provider_status(),
            "recent": self.state.get("recent_or", []),
            "speed": self.state.get("speed", {}),
            "effort": self.state.get("effort", {}),
            "tools": {"available": tools.available_ids(), "enabled": self.enabled_tools(),
                      "paths": tools.locations(),
                      "webCost": self.web_search_cost(), "web": self.web_options(),
                      "supported": not self.model.startswith("or:") or bool(
                          (self.catalog and self.catalog.by_id.get(self.model[3:]) or {}).get("tools"))},
        })

    def push_catalog(self):
        if self.catalog:
            self.call("setCatalog", self.catalog.models)
            self.call("setStats", self.catalog.known_stats())
        if self.api_catalog:
            if self.catalog:
                anthropic_api.LIVE_PRICES = self.catalog.anthropic_prices
            # The API serves the same models; borrow Claude Code's short descriptions.
            descs = {m["resolved"]: m["desc"] for m in self.sub_models if m.get("desc")}
            def priced(m):
                inp, out = anthropic_api.price_of(m["id"]) or (None, None)
                return {**m, "desc": descs.get(m["id"], ""), "in": inp, "out": out}
            self.call("setApiCatalog", [priced(m) for m in self.api_catalog.models])
        self.push_status()  # tool support of the current model may be known now

    # ---- providers and their keys: config.toml, or an environment variable as fallback

    KEY_PROVIDERS = ("anthropic", "openrouter")

    def provider_key(self, provider):
        return self.cfg[f"{provider}_api_key"]

    def key_source(self, provider):
        if not self.cfg[f"{provider}_api_key"]:
            return ""
        return "env" if os.environ.get(f"{provider.upper()}_API_KEY") == self.cfg[f"{provider}_api_key"] \
            else "config"

    def provider_status(self):
        api, cat = self.api_catalog, self.catalog
        return {
            "sub": {"connected": self.has_claude, "path": self.cfg["claude_path"],
                    "plan": self.state.get("sub_plan") or ""},
            "api": {"connected": bool(self.provider_key("anthropic")),
                    "source": self.key_source("anthropic"),
                    "error": api.error if api else "", "count": len(api.models) if api else 0},
            "or": {"connected": bool(self.provider_key("openrouter")),
                   "source": self.key_source("openrouter"),
                   "count": len(cat.models) if cat else 0},
        }

    def save_key(self, provider, key):
        """Write a pasted key to config.toml ("" removes it; an env variable then applies again)."""
        name = f"{provider}_api_key"
        key = (key or "").strip()
        try:
            write_config_value(name, key)
        except OSError as e:
            return self.call("flashError", f"Couldn't write the config file: {e}")
        self.cfg[name] = key or os.environ.get(name.upper(), "")

    def set_provider_key(self, provider, key):
        if provider not in self.KEY_PROVIDERS:
            return
        self.save_key(provider, key)
        if provider == "anthropic" and self.api_catalog:
            self.api_catalog.set_key(self.provider_key("anthropic"))
        if provider == "openrouter" and self.catalog:
            self.catalog.key = self.provider_key("openrouter")
        self.push_status()

    def on_js_message(self, ucm, value):
        try:
            msg = json.loads(value.to_string())
        except (json.JSONDecodeError, TypeError):
            return
        kind = msg.get("type")
        if kind == "send":
            self.send(msg.get("text", ""))
        elif kind == "stop":
            self.stop()
        elif kind == "new":
            self.new_chat()
        elif kind == "hide":
            self.close()
        elif kind == "copy":
            Gdk.Display.get_default().get_clipboard().set(msg.get("text", ""))
        elif kind == "open":
            self.open_uri(msg.get("url", ""))
        elif kind == "reveal-file":
            self.reveal_work_file(msg.get("path", ""))
        elif kind == "copy-image":
            self.copy_work_image(msg.get("path", ""))
        elif kind == "paste":
            self.paste()
        elif kind == "remove-att":
            self.attachments = [a for a in self.attachments if a["id"] != msg.get("id")]
        elif kind == "set-model":
            self.set_model(msg.get("model", ""))
        elif kind == "set-web":
            self.set_web(msg)
        elif kind == "toggle-tool":
            self.toggle_tool(msg.get("tool", ""))
        elif kind == "set-key":
            self.set_provider_key(msg.get("provider", ""), msg.get("key", ""))
        elif kind == "set-effort":
            self.set_effort(msg.get("model", ""), msg.get("effort", ""))
        elif kind == "refresh-models":
            self.refresh_models()
        elif kind == "stats" and self.catalog:
            self.catalog.fetch_stats(msg.get("ids", [])[:40], lambda st: self.call("setStats", st))

    # ---- clipboard and attachments

    def paste(self):
        cb = Gdk.Display.get_default().get_clipboard()
        formats = cb.get_formats()
        mimes = set(formats.get_mime_types() or [])
        gtypes = formats.get_gtypes() or []
        # Image data wins (browsers also offer a URL); then copied files (file manager).
        if (any(g.is_a(Gdk.Texture.__gtype__) for g in gtypes)
                or any(m.startswith("image/") for m in mimes)):
            cb.read_texture_async(None, self.on_paste_image)
        elif formats.contain_gtype(Gdk.FileList.__gtype__) or "text/uri-list" in mimes:
            cb.read_value_async(Gdk.FileList.__gtype__, GLib.PRIORITY_DEFAULT, None,
                                self.on_paste_files)
        else:
            cb.read_text_async(None, self.on_paste_text, content.is_plain_text(mimes))

    def on_paste_text(self, cb, res, plain):
        try:
            text = cb.read_text_finish(res)
        except GLib.Error:
            return
        if not text:
            return
        short = (len(text) <= self.cfg["paste_inline_max_chars"]
                 and text.count("\n") < self.cfg["paste_inline_max_lines"])
        if plain and short:
            self.call("insertText", text)
        else:
            self.add_attachment(content.text_attachment(text, "pasted text"))

    def on_paste_image(self, cb, res):
        try:
            texture = cb.read_texture_finish(res)
        except GLib.Error as e:
            return self.call("flashError", f"Couldn't read the image: {e.message}")
        loader = GdkPixbuf.PixbufLoader.new_with_type("png")
        loader.write(texture.save_to_png_bytes().get_data())
        loader.close()
        self.add_attachment(content.image_attachment(loader.get_pixbuf(), "pasted image"))

    def on_paste_files(self, cb, res):
        try:
            files = cb.read_value_finish(res).get_files()
        except (GLib.Error, AttributeError):
            return
        for f in files:
            path = Path(f.get_path() or "")
            if not path.is_file():
                continue
            try:
                if path.suffix.lower() in content.IMAGE_EXTS:
                    pb = GdkPixbuf.Pixbuf.new_from_file(str(path))
                    pb = pb.apply_embedded_orientation() or pb
                    self.add_attachment(content.image_attachment(pb, path.name))
                elif path.stat().st_size <= content.MAX_TEXT_FILE_BYTES:
                    self.add_attachment(content.text_attachment(path.read_text(encoding="utf-8"),
                                                                path.name))
                else:
                    self.call("flashError", f"{path.name} is too large to attach.")
            except (UnicodeDecodeError, GLib.Error, OSError):
                self.call("flashError", f"Can't attach {path.name}: only images and text files work.")

    def add_attachment(self, att):
        att["id"] = uuid.uuid4().hex[:8]
        self.attachments.append(att)
        self.call("addAttachment", content.summary(att))

    # ---- models and reasoning levels

    def effort_for(self, ref):
        default = self.cfg["effort"] if ref.startswith("claude:") else ""
        return self.state.get("effort", {}).get(ref, default)

    def claude_effort(self):
        info = next((m for m in self.sub_models if m["id"] == self.claude_model), None)
        if info is not None and not info.get("efforts"):
            return ""  # e.g. Haiku 4.5 takes no effort level
        return self.effort_for("claude:" + self.claude_model)

    # ---- web search settings (Tools menu; override the config file)

    SEARCH_PROVIDERS = ("openrouter", "tavily", "exa")

    def web_settings(self):
        return self.state.setdefault("web", {})

    def search_key(self, provider):
        return self.cfg[f"{provider}_api_key"]

    def web_provider(self):
        """Where OpenRouter models search: "openrouter", "tavily" or "exa"."""
        choice = self.web_settings().get("provider") or self.cfg["web_search"]
        if choice == "auto":
            return next((p for p in ("tavily", "exa") if self.search_key(p)), "openrouter")
        return choice if choice in self.SEARCH_PROVIDERS else "openrouter"

    def openrouter_search_params(self):
        return self.web_settings().get("engine") or self.cfg["openrouter_web_search"]

    @property
    def search_tool(self):
        """Local Tavily/Exa search for OpenRouter models, or None."""
        provider = self.web_provider()
        key = provider != "openrouter" and self.search_key(provider)
        return tools.WebSearch(provider, key) if key else None

    def web_search_spec(self):
        """The web search tool to offer OpenRouter models, or None."""
        provider = self.web_provider()
        if provider == "openrouter":
            return openrouter.web_search_tool(self.openrouter_search_params())
        tool = self.search_tool
        return tools.openai_spec(tool) if tool else None  # chosen but no key yet: no search

    def web_search_cost(self):
        """(short label, explanation) of what web search costs with the current model."""
        if self.model.startswith("claude:"):
            return "", "Claude searches with Claude Code, included in your subscription."
        if self.model.startswith("api:"):
            price = content.usd(anthropic_api.SEARCH_PRICE)
            return price, f"≈ {price} per search, billed to your Anthropic API key."
        provider = self.web_provider()
        if provider != "openrouter":
            name = provider.title()
            if self.search_key(provider):
                return "free", f"Free via your {name} key."
            return "off", f"Add a {name} API key below to search."
        price = openrouter.search_price(self.openrouter_search_params())
        each = f"≈ {content.usd(price)} per search" if price else "Paid per search"
        return (content.usd(price) if price else "$"), f"{each}, billed to your OpenRouter credits."

    def web_options(self):
        params = self.openrouter_search_params()
        return {
            "provider": self.web_provider(),
            "keys": {p: bool(self.search_key(p)) for p in ("tavily", "exa")},
            "engine": f"{params.get('engine')}:{params.get('mode', '')}",
            "engines": [{"id": f"{e}:{m}", "label": label,
                         "price": openrouter.search_price({"engine": e, "mode": m})}
                        for e, m, label in openrouter.SEARCH_ENGINES],
        }

    def set_web(self, msg):
        web = self.web_settings()
        if msg.get("provider") in self.SEARCH_PROVIDERS:
            web["provider"] = msg["provider"]
        if msg.get("engine"):
            engine, _, mode = msg["engine"].partition(":")
            if (engine, mode) in {(e, m) for e, m, _ in openrouter.SEARCH_ENGINES}:
                web["engine"] = {"engine": engine, "mode": mode}
        if msg.get("keyProvider") in ("tavily", "exa"):
            self.save_key(msg["keyProvider"], msg.get("key"))
        save_state(self.state)
        self.push_status()

    def enabled_tools(self):
        """Tool ids the user has switched on (all available ones by default)."""
        available = tools.available_ids()
        chosen = self.state.get("tools")
        return [t for t in available if chosen is None or t in chosen]

    def toggle_tool(self, tool_id):
        enabled = self.enabled_tools()
        enabled = [t for t in enabled if t != tool_id] if tool_id in enabled else [*enabled, tool_id]
        self.state["tools"] = enabled
        save_state(self.state)
        self.refresh_session()
        self.push_status()

    def refresh_models(self):
        """The picker's refresh button: fetch every provider's model list again."""
        if self.catalog:
            self.catalog.refresh()
        if self.api_catalog:
            self.api_catalog.refresh()
        if not self.busy:
            self.new_session()  # a fresh claude process reports the subscription's models again

    def refresh_session(self):
        """Restart the warm claude process if its launch flags no longer match.

        The CLI takes effort and tools at launch; the new process gets the
        conversation so far replayed with the next question.
        """
        s = self.session
        if s and not self.busy and (s.effort != self.claude_effort() or s.tool_ids != self.enabled_tools()):
            self.new_session()

    def set_model(self, ref):
        provider, _, mid = ref.partition(":")
        if ref == self.model:
            return
        if provider == "claude":
            if mid not in self.claude_ids:
                return
        elif provider == "or":
            if self.catalog and self.catalog.by_id and mid not in self.catalog.by_id:
                return
        elif provider == "api":
            if self.api_catalog and self.api_catalog.by_id and mid not in self.api_catalog.by_id:
                return
        else:
            return
        self.model = ref
        self.state["model"] = ref
        if provider == "or":
            recent = [r for r in self.state.get("recent_or", []) if r != mid]
            self.state["recent_or"] = [mid, *recent][:8]
        elif provider == "claude":
            self.claude_model = mid
            # Switch in place so the conversation keeps its context.
            if self.session and self.session.alive and self.session.effort == self.claude_effort():
                try:
                    self.session.set_model(mid)
                except GLib.Error:
                    self.new_session()
            else:
                self.refresh_session()
        save_state(self.state)
        self.push_status()

    def set_effort(self, ref, level):
        efforts = self.state.setdefault("effort", {})
        if level:
            efforts[ref] = level
        else:
            efforts.pop(ref, None)
        save_state(self.state)
        if ref == "claude:" + self.claude_model:
            self.refresh_session()
        self.push_status()

    # ---- conversation

    def new_session(self):
        if self.session:
            self.session.close()
            self.session = None
        if not self.has_claude:
            return
        try:
            self.session = claude.ClaudeSession(self.cfg, self.claude_model, self.claude_effort(),
                                                self.enabled_tools(), self.on_claude_event,
                                                self.on_claude_exit, self.workspace)
        except GLib.Error as e:
            self.call("showError", f"Could not start `{self.cfg['claude_path']}`: {e.message}")

    def new_chat(self):
        self.stop_stream()
        self.history = []
        self.attachments = []
        self.reset_turn()
        self.call("clearChat")
        self.new_workspace()
        self.new_session()
        self.push_status()

    # ---- the conversation's folder (Python tool's /work), gone with the conversation

    workspace = None

    def new_workspace(self):
        """Reserve this conversation's folder; the Python tool creates it on its first run."""
        self.drop_workspace()
        self.workspace = WORK_ROOT / f"chat-{uuid.uuid4().hex[:12]}"
        tools.LOCAL_TOOLS["python"].workspace = self.workspace

    def drop_workspace(self):
        if self.workspace:
            shutil.rmtree(self.workspace, ignore_errors=True)
            self.workspace = None

    def work_file(self, rel):
        """A file in the conversation's folder by its relative path, or None if it isn't there."""
        base = self.workspace.resolve() if self.workspace and self.workspace.is_dir() else None
        path = (base / rel).resolve() if base and rel else None
        return path if path and path.is_relative_to(base) and path.is_file() else None

    def copy_work_image(self, rel):
        """Put an image the model showed on the clipboard, as an image (SVG also as its source)."""
        path = self.work_file(rel)
        if not path:
            return self.call("flashError", "That file is gone; it only lasts as long as the chat.")
        clipboard = Gdk.Display.get_default().get_clipboard()
        try:
            texture = Gdk.Texture.new_from_filename(str(path))
        except GLib.Error:
            texture = None
        providers = [Gdk.ContentProvider.new_for_value(texture)] if texture else []
        if path.suffix.lower() == ".svg":
            source = GLib.Bytes.new(path.read_bytes())
            providers.append(Gdk.ContentProvider.new_for_bytes("image/svg+xml", source))
        if not providers:
            return self.call("flashError", f"Couldn't copy {path.name}.")
        clipboard.set_content(Gdk.ContentProvider.new_union(providers))

    def reveal_work_file(self, rel):
        """Open the file manager on a file the model showed, with it selected. Never runs it."""
        path = self.work_file(rel)
        if not path:
            return self.call("flashError", "That file is gone; it only lasts as long as the chat.")
        Gtk.FileLauncher.new(Gio.File.new_for_path(str(path))).open_containing_folder(self.win, None, None)

    def on_work_request(self, request):
        """quaero-work:///<path>: an image from the conversation's folder, nothing else."""
        rel = urllib.parse.unquote(request.get_path() or "").lstrip("/")
        base = self.workspace.resolve() if self.workspace else None
        path = (base / rel).resolve() if base and rel else None
        ok = (path and path.is_relative_to(base) and path.suffix.lower() in tools.IMAGE_TYPES
              and path.is_file() and path.stat().st_size <= tools.MAX_IMAGE_BYTES)
        if not ok:
            return request.finish_error(GLib.Error.new_literal(
                Gio.io_error_quark(), "not found", int(Gio.IOErrorEnum.NOT_FOUND)))
        data = GLib.Bytes.new(path.read_bytes())
        request.finish(Gio.MemoryInputStream.new_from_bytes(data), data.get_size(),
                       tools.IMAGE_TYPES[path.suffix.lower()])

    def stop_stream(self):
        if self.stream:
            self.stream.stop()
            self.stream = None

    def stop(self):
        if not self.busy:
            return
        if self.turn_model.startswith(("or:", "api:")):
            self.stop_stream()
            self.finish_turn(interrupted=True)
        elif self.session and self.session.alive:
            self.session.interrupt()

    def send(self, text):
        text = text.strip()
        atts = self.attachments
        if self.busy or not (text or atts):
            return
        if any(a["kind"] == "image" for a in atts) and self.model.startswith(("or:", "api:")):
            prefix, _, mid = self.model.partition(":")
            cat = self.catalog if prefix == "or" else self.api_catalog
            info = cat.by_id.get(mid) if cat else None
            if info and not info["img"]:
                # Keep the prompt and attachments so another model can be picked.
                name = info["name"].split(": ", 1)[-1]
                return self.call("flashError", f"{name} can't read images — pick a model with image input.")
        self.attachments = []
        self.reset_turn()
        self.busy = True
        self.answer_id = uuid.uuid4().hex[:8]
        self.turn_content = content.user_content(text, atts)
        self.turn_model = self.model
        self.t_send = _now()
        self.call("addTurn", self.answer_id, text, [content.summary(a) for a in atts])
        self.push_status()
        if self.model.startswith("or:"):
            self.send_openrouter(self.turn_content)
        elif self.model.startswith("api:"):
            self.send_api(self.turn_content)
        else:
            self.send_claude(self.turn_content)

    def send_claude(self, message):
        s = self.session
        # A fresh process if it died, runs with other flags, or missed turns that
        # other models answered after it had started talking.
        if (not s or not s.alive or s.effort != self.claude_effort()
                or s.tool_ids != self.enabled_tools() or 0 < s.synced < len(self.history)):
            self.new_session()
            s = self.session
            if not s:
                return self.finish_turn(error=(
                    "Claude models need Claude Code (the `claude` command), logged in with your "
                    "Claude subscription. Install it, or pick an OpenRouter model."
                    if not self.has_claude else "claude is not available"))
        try:
            if s.model != self.claude_model:
                s.set_model(self.claude_model)
            if s.synced < len(self.history):
                replay = content.transcript(self.history)
                if isinstance(message, str):
                    message = replay + message
                else:
                    message = [{"type": "text", "text": replay}, *message]
            s.send(message)
        except GLib.Error as e:
            self.finish_turn(error=f"Failed to talk to claude: {e.message}")

    # ---- OpenRouter: streaming with a local tool loop

    MAX_TOOL_ROUNDS = 8

    def send_openrouter(self, message):
        key = self.provider_key("openrouter")
        if not key:
            return self.finish_turn(error=(
                "No OpenRouter key. Paste one in the model picker → OpenRouter, or set "
                "openrouter_api_key in ~/.config/quaero/config.toml (or OPENROUTER_API_KEY)."))
        mid = self.model[3:]
        info = self.catalog.by_id.get(mid) if self.catalog else None
        enabled = self.enabled_tools() if (info or {}).get("tools") else []
        specs = tools.openai_specs(enabled)
        if "web" in enabled and self.web_search_spec():
            specs.append(self.web_search_spec())
        system = self.cfg["system_prompt"] + MATH_PROMPT + (tools.TOOLS_PROMPT if specs else "")
        messages = [
            {"role": "system", "content": system},
            *({"role": m["role"], "content": content.to_openai(m["content"])} for m in self.history),
            {"role": "user", "content": content.to_openai(message)},
        ]
        extra = {**self.cfg["openrouter_extra"],
                 **openrouter.reasoning_params(info, self.effort_for(self.model))}
        if specs:
            extra["tools"] = specs
        self.or_round(key, mid, messages, extra, 0)

    def or_round(self, key, mid, messages, extra, round_no):
        turn = self.answer_id
        self.round_text = ""
        stream = None

        def done(err, usage, calls):
            if stream is not self.stream:  # stopped or replaced
                return
            self.stream = None
            self.turn_cost += (usage or {}).get("cost") or 0
            self.count_tokens(usage)
            self.turn_priced = self.turn_priced or (usage or {}).get("cost") is not None
            self.note_server_searches(usage)
            self.push_live_meta()
            if err or not calls or round_no >= self.MAX_TOOL_ROUNDS:
                return self.finish_turn(error=err, usage=usage)
            messages.append({"role": "assistant", "content": self.round_text or None, "tool_calls": [
                {"id": c["id"], "type": "function",
                 "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}} for c in calls]})
            self.run_local_tools(turn, calls, lambda results: (
                messages.extend({"role": "tool", "tool_call_id": cid, "content": text}
                                for cid, text in results),
                self.or_round(key, mid, messages, extra, round_no + 1)))

        stream = self.stream = openrouter.ChatStream(
            key, mid, messages, self.on_delta, self.on_reasoning, self.on_web_sources, done, extra)

    # ---- Anthropic API: streaming with server web search and a local tool loop

    def send_api(self, message):
        key = self.provider_key("anthropic")
        if not key:
            return self.finish_turn(error=(
                "No Anthropic API key. Paste one in the model picker → Anthropic API, or set "
                "anthropic_api_key in ~/.config/quaero/config.toml (or ANTHROPIC_API_KEY)."))
        mid = self.model[4:]
        info = (self.api_catalog.by_id.get(mid) if self.api_catalog else None) or {}
        enabled = self.enabled_tools()
        specs = [anthropic_api.tool_spec(tools.LOCAL_TOOLS[t]) for t in enabled if t in tools.LOCAL_TOOLS]
        if "web" in enabled:
            specs.append(anthropic_api.web_search_tool(mid))
        params = {
            "model": mid,
            "max_tokens": min(32000, info.get("max_out") or 32000),
            "system": self.cfg["system_prompt"] + MATH_PROMPT + (tools.TOOLS_PROMPT if specs else ""),
            "messages": [*({"role": m["role"], "content": m["content"]} for m in self.history),
                         {"role": "user", "content": message}],
            "cache_control": {"type": "ephemeral"},
        }
        if specs:
            params["tools"] = specs
        if info.get("adaptive"):
            params["thinking"] = {"type": "adaptive"}
        effort = self.effort_for(self.model)
        if effort and effort in info.get("efforts", []):
            params["output_config"] = {"effort": effort}
        self.api_round(key, params, 0)

    def api_round(self, key, params, round_no):
        turn = self.answer_id
        self.round_text = ""
        stream = None

        def done(err, usage, msg):
            if stream is not self.stream:  # stopped or replaced
                return
            self.stream = None
            price = anthropic_api.cost((msg or {}).get("fallback") or params["model"], usage)
            self.count_tokens(usage)
            if price is not None:
                self.turn_cost += price
                self.turn_priced = self.turn_estimate = True
            self.push_live_meta()
            if err or not msg:
                return self.finish_turn(error=err, usage=usage)
            if msg.get("fallback"):
                self.turn_fallback = msg["fallback"]
            if msg.get("refusal"):
                return self.finish_turn(error=msg["refusal"], usage=usage)
            blocks = msg.get("content") or []
            for b in blocks:  # search queries stream in after the block starts
                part = b.get("type") == "server_tool_use" and self.find_tool(b.get("id"))
                if part:
                    part["input"] = b.get("input") or {}
            calls = [b for b in blocks if b.get("type") == "tool_use"]
            more = round_no < self.MAX_TOOL_ROUNDS
            if msg.get("stop_reason") == "pause_turn" and more:
                params["messages"].append({"role": "assistant", "content": blocks})
                return self.api_round(key, params, round_no + 1)
            if msg.get("stop_reason") != "tool_use" or not calls or not more:
                return self.finish_turn(usage=usage)
            params["messages"].append({"role": "assistant", "content": blocks})
            calls = [{"id": b["id"], "name": b["name"], "arguments": json.dumps(b.get("input") or {})}
                     for b in calls]
            self.run_local_tools(turn, calls, lambda results: (
                params["messages"].append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": cid, "content": text} for cid, text in results]}),
                self.api_round(key, params, round_no + 1)))

        stream = self.stream = anthropic_api.ChatStream(
            key, params, self.on_delta, self.on_reasoning,
            lambda tid, query: self.tool_started(tid, "web_search", {"query": query} if query else {}),
            self.on_api_sources, done)

    def on_api_sources(self, tid, sources):
        part = self.find_tool(tid)
        if not part:
            return
        part["status"] = "done"
        part["sources"] = sources
        part["note"] = f"≈ {content.usd(anthropic_api.SEARCH_PRICE)} · Anthropic"
        self.queue_render()

    def run_local_tools(self, turn, calls, then):
        """Run the model's tool calls off the main thread, then continue with the results."""
        for c in calls:
            try:
                args = json.loads(c["arguments"] or "{}")
            except ValueError:
                args = {}
            c["args"] = args
            self.tool_started(c["id"], c["name"], args)

        search = self.search_tool
        extra = {"web_search": search} if search else None

        def work():
            results = [(c, *tools.run_tool(c["name"], c["args"], extra)) for c in calls]
            GLib.idle_add(lambda: (finish(results), False)[1])

        def finish(results):
            if not self.busy or self.answer_id != turn:
                return  # stopped meanwhile
            for c, text, is_error in results:
                self.tool_finished(c["id"], text, is_error)
            then([(c["id"], text) for c, text, _ in results])

        threading.Thread(target=work, daemon=True).start()

    def on_web_sources(self, sources):
        """OpenRouter's server-side web search only shows up as citations."""
        if not self.busy:
            return
        self.used_tools = True
        web = next((p for p in self.parts if p.get("server_search")), None)
        if not web:
            web = {"type": "tool", "id": uuid.uuid4().hex[:8], "tool": "web", "name": "web_search",
                   "status": "done", "input": {}, "sources": [], "server_search": True}
            # Put it before the text it informs.
            at = len(self.parts) - 1 if self.parts and self.parts[-1]["type"] == "text" else len(self.parts)
            self.parts.insert(at, web)
        known = {s["url"] for s in web["sources"]}
        web["sources"] += [s for s in sources if s["url"] not in known]
        self.queue_render()

    def note_server_searches(self, usage):
        """Show the number and estimated cost of OpenRouter's server-side searches."""
        n = ((usage or {}).get("server_tool_use_details") or {}).get("web_search_requests") or 0
        web = next((p for p in self.parts if p.get("server_search")), None)
        if not n or not web:
            return
        web["searches"] = web.get("searches", 0) + n
        price = openrouter.search_price(self.openrouter_search_params())
        count = f'{web["searches"]} search{"es" * (web["searches"] != 1)}'
        cost = f"≈ {content.usd(web['searches'] * price)}" if price else "billed by OpenRouter"
        web["note"] = f"{count} · {cost}"
        self.queue_render()

    # ---- Claude events

    def set_sub_models(self, response):
        """Claude Code's answer to initialize: the subscription's models and plan."""
        models = claude.model_list(response.get("models"))
        plan = (response.get("account") or {}).get("subscriptionType")
        if not models or (models, plan) == (self.sub_models, self.state.get("sub_plan")):
            return
        self.sub_models = models
        self.claude_ids = [m["id"] for m in models]
        self.state["sub_models"], self.state["sub_plan"] = models, plan
        save_state(self.state)
        self.push_catalog()

    def on_claude_event(self, ev):
        kind = ev.get("type")
        if kind == "control_response":
            response = (ev.get("response") or {}).get("response") or {}
            if "models" in response:
                self.set_sub_models(response)
        elif kind == "stream_event":
            self.on_claude_stream(ev.get("event", {}))
        elif kind == "user" and self.busy:
            # Tool results come back as a user message.
            for block in ev.get("message", {}).get("content", []):
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    self.tool_finished(block.get("tool_use_id"), _result_text(block.get("content")),
                                       bool(block.get("is_error")))
        elif kind == "assistant" and self.busy and not self.parts:
            # Non-streamed text, e.g. CLI-side errors like auth problems.
            blocks = ev.get("message", {}).get("content", [])
            text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
            if text:
                self.on_delta(text)
        elif kind == "result" and self.busy and self.turn_model.startswith("claude:"):
            err = None
            if ev.get("is_error"):
                err = ev.get("result") or ", ".join(ev.get("errors") or []) or ev.get("subtype")
                if err == self.answer_text():
                    err = None
            self.finish_turn(error=err, interrupted=ev.get("subtype") == "error_during_execution",
                             usage=ev.get("usage"))
            if self.session:
                self.session.synced = len(self.history)

    def on_claude_stream(self, e):
        kind, index = e.get("type"), e.get("index")
        if kind == "message_start":
            self.blocks = {}
        elif kind == "content_block_start":
            block = e.get("content_block", {})
            if block.get("type") == "tool_use":
                self.blocks[index] = {"id": block.get("id"), "json": ""}
                self.tool_started(block.get("id"), block.get("name", ""), {})
            elif block.get("type") == "text" and self.parts and self.parts[-1]["type"] == "text":
                self.parts[-1]["md"] += "\n\n"
        elif kind == "content_block_delta":
            delta = e.get("delta", {})
            if delta.get("type") == "text_delta":
                self.on_delta(delta.get("text", ""))
            elif delta.get("type") == "thinking_delta":
                self.on_reasoning()
            elif delta.get("type") == "input_json_delta" and index in self.blocks:
                self.blocks[index]["json"] += delta.get("partial_json", "")
        elif kind == "content_block_stop" and index in self.blocks:
            block = self.blocks.pop(index)
            try:
                args = json.loads(block["json"] or "{}")
            except ValueError:
                args = {}
            part = self.find_tool(block["id"])
            if part:
                part["input"] = args
                self.queue_render()

    def on_claude_exit(self, session, stderr):
        if session is not self.session:
            return
        if self.busy and self.turn_model.startswith("claude:"):
            self.finish_turn(error=f"claude exited unexpectedly.\n\n{stderr}".strip())
        self.session = None
        # Respawn quietly so the next question is fast.
        GLib.timeout_add(500, lambda: (self.session is None and self.new_session(), False)[1])

    # ---- answer parts (text and tool calls), shared by both backends

    def answer_text(self):
        return "\n\n".join(p["md"].strip() for p in self.parts if p["type"] == "text" and p["md"].strip())

    def find_tool(self, tid):
        return next((p for p in self.parts if p["type"] == "tool" and p["id"] == tid), None)

    def tool_started(self, tid, name, args):
        if not self.busy:
            return
        self.used_tools = True
        tool = claude.tool_id(name) if self.turn_model.startswith("claude:") else name
        if tool == "web_search":
            tool = "web"
        part = {"type": "tool", "id": tid or uuid.uuid4().hex[:8], "tool": tool,
                "name": name, "status": "running", "input": args}
        self.parts.append(part)
        self.queue_render()

    def tool_finished(self, tid, text, is_error):
        part = self.find_tool(tid)
        if not part:
            return
        part["status"] = "error" if is_error else "done"
        part["result"] = text
        if part["tool"] == "python" and self.workspace and not is_error:
            # Only the files the model listed in `show`. Images are served by on_work_request
            # (versioned so a redraw reloads); every file gets a chip that reveals it.
            part["files"] = []
            for p in tools.shown_files(self.workspace, (part.get("input") or {}).get("show"))[0]:
                rel = str(p.relative_to(self.workspace.resolve()))
                entry = {"name": rel, "size": p.stat().st_size, "image": tools.is_inline_image(p)}
                if entry["image"]:
                    entry["url"] = f"{WORK_SCHEME}:///{urllib.parse.quote(rel)}?v={p.stat().st_mtime_ns}"
                part["files"].append(entry)
        if part["tool"] == "web" and not is_error:
            if self.turn_model.startswith("claude:"):
                part["sources"] = content.search_links(text)
            else:
                part["sources"] = tools.result_links(text)
                part["note"] = f"free · {self.web_provider().title()}"
            part["result"] = ""
        self.queue_render()

    def on_reasoning(self):
        if self.busy and not self.thinking and not self.parts:
            self.thinking = True
            self.call("setThinking", self.answer_id)

    def on_delta(self, text):
        if not self.busy:
            return
        if not self.t_first:
            self.t_first = _now()
            self.push_live_meta()
        if not self.parts or self.parts[-1]["type"] != "text":
            self.parts.append({"type": "text", "md": ""})
        self.parts[-1]["md"] += text
        self.round_text += text
        self.queue_render()

    def queue_render(self):
        # Re-render at most ~30 times a second while streaming.
        if not self.render_source:
            self.render_source = GLib.timeout_add(33, self.flush_render)

    def flush_render(self, done=False):
        if self.render_source:
            if done:
                GLib.source_remove(self.render_source)
            self.render_source = 0
        if self.answer_id:
            self.call("setAnswer", self.answer_id, render_answer(self.parts), self.answer_text(), done)
        return False

    def push_live_meta(self):
        """While answering: latency once known, and the exact cost of the rounds finished so far.

        Each tool round is its own request that reports its usage and cost when it ends, so a
        turn with tools shows a running total. The final line (speed, total cost) replaces this.
        """
        meta = {"live": True}
        if self.t_first:
            meta["ttft"] = round(self.t_first - self.t_send, 2)
        if self.turn_priced:
            meta["cost"] = self.turn_cost
            meta["estimate"] = self.turn_estimate
        if len(meta) > 1:
            self.call("setMeta", self.answer_id, meta)

    def finish_turn(self, error=None, interrupted=False, usage=None):
        if not self.busy:
            return
        for p in self.parts:  # tools cut off by a stop or error
            if p["type"] == "tool" and p["status"] == "running":
                p["status"] = "error"
        self.flush_render(done=True)
        if error and not interrupted:
            self.call("showError", str(error), self.answer_id)
        answer = self.answer_text()
        if answer:
            self.history += [{"role": "user", "content": self.turn_content},
                             {"role": "assistant", "content": answer}]
        # Tool calls make timings meaningless as a model speed.
        meta = self.record_speed(usage) if not (error or interrupted or self.used_tools) else {}
        if self.turn_priced:
            meta["cost"] = self.turn_cost
            meta["estimate"] = self.turn_estimate
        if self.t_first and "ttft" not in meta:  # tools or an error: speed is meaningless, latency isn't
            meta["ttft"] = round(self.t_first - self.t_send, 2)
        if self.turn_fallback:
            meta["fallback"] = self.turn_fallback
        if not any(self.turn_tokens):  # Claude Code reports one total for the whole turn
            self.count_tokens(usage)
        if any(self.turn_tokens):
            meta["tokens"] = self.turn_tokens
        meta["time"] = round(_now() - self.t_send, 1)
        self.call("setMeta", self.answer_id, meta)
        self.busy = False
        self.push_status()

    def count_tokens(self, usage):
        """Add a request's input and output tokens (OpenAI-style or Anthropic-style usage)."""
        usage = usage or {}
        cached = (usage.get("cache_read_input_tokens") or 0) + (usage.get("cache_creation_input_tokens") or 0)
        self.turn_tokens[0] += (usage.get("prompt_tokens") or usage.get("input_tokens") or 0) + cached
        self.turn_tokens[1] += usage.get("completion_tokens") or usage.get("output_tokens") or 0

    def record_speed(self, usage):
        """Measure time to first token and tokens/s; keep a running average per model."""
        if not self.t_first:
            return {}
        usage = usage or {}
        ttft = self.t_first - self.t_send
        tokens = (usage.get("completion_tokens") or usage.get("output_tokens")
                  or len(self.answer_text()) / 4)
        generating = _now() - self.t_first
        tps = tokens / generating if generating > 0.25 and tokens > 20 else None

        def blend(old, new):
            return round(new if old is None else old * 0.6 + new * 0.4, 2)

        speeds = self.state.setdefault("speed", {})
        old = speeds.get(self.turn_model, {})
        speeds[self.turn_model] = {
            "ttft": blend(old.get("ttft"), ttft),
            "tps": blend(old.get("tps"), tps) if tps else old.get("tps"),
        }
        save_state(self.state)
        return {"ttft": round(ttft, 2), "tps": round(tps) if tps else None}


def _result_text(result):
    """tool_result content is a string or a list of text blocks."""
    if isinstance(result, list):
        return "\n".join(b.get("text", "") for b in result if isinstance(b, dict))
    return str(result or "")


def main():
    migrate_old_dirs()
    if not load_config()["webkit_sandbox"]:
        # Must be set before WebKit starts its web process.
        os.environ["WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS"] = "1"
    return Quaero().run(sys.argv[:1])
