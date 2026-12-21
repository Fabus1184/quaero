"""Local tools the models can call, shared by both backends.

OpenRouter models get them as function tools (the app runs the tool loop);
Claude gets them through a small MCP server (see mcp.py). Web search is not
here: each backend has its own (Claude Code's WebSearch, OpenRouter's
openrouter:web_search server tool).

Kept free of GTK imports so the MCP server starts fast.
"""

import functools
import json
import os
import shutil
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

MAX_OUTPUT = 20_000


class Tool:
    name = ""
    description = ""
    schema = {}
    timeout = 10

    def available(self):
        return True

    def location(self):
        """The program this tool runs, for the Tools menu."""
        return None

    def run(self, args):
        raise NotImplementedError


class Calculator(Tool):
    name = "calculator"
    description = (
        "Evaluate math, unit and currency conversions, dates and percentages exactly with "
        "qalc (libqalculate). Input examples: '17.3 kg to lb', 'sqrt(2)^10', "
        "'5% of 230', '2026-12-24 - today'. Use it instead of doing arithmetic in your head."
    )
    schema = {
        "type": "object",
        "properties": {"expression": {"type": "string", "description": "Expression for qalc"}},
        "required": ["expression"],
    }

    def available(self):
        return shutil.which("qalc") is not None

    def location(self):
        return shutil.which("qalc")

    def run(self, args):
        result = subprocess.run(
            ["qalc", "-t", "--", args["expression"]],
            capture_output=True, text=True, timeout=self.timeout,
        )
        return (result.stdout or result.stderr).strip() or "(no result)"


class Python(Tool):
    name = "python"
    description = (
        "Run a Python 3 script and get its stdout/stderr. It runs in a sandbox: no network, "
        "no access to the user's files, 20 s time limit. The working directory /work keeps its "
        "files for the rest of this conversation. To give the user a file, save it there and "
        "list it in `show`: images (.png, .jpg, .gif, .webp, .svg) appear in the chat, other "
        "files as a link to them. Don't also embed them in your answer with Markdown image "
        "syntax; they're shown already. Keep normal margins around a figure, but no border, "
        "frame or background in a different color around it (matplotlib: "
        "bbox_inches='tight' with the default padding, figure and axes the same color). "
        "Print what you want to see yourself. Use it for computation, "
        "data processing, charts, generating files or checking code, not for anything that "
        "needs the internet or the user's files."
    )
    schema = {
        "type": "object",
        "properties": {
            "code": {"type": "string", "description": "Python 3 source to run"},
            "show": {"type": "array", "items": {"type": "string"},
                     "description": ("Files in /work to show the user after the run, e.g. "
                                     "[\"chart.png\"]. Only these are shown; leave out drafts and "
                                     "intermediate files.")},
        },
        "required": ["code"],
    }
    timeout = 20

    def available(self):
        return shutil.which("python3") is not None and sandbox_works()

    def location(self):
        # What runs inside the sandbox, whose PATH is /usr/bin:/bin.
        path = shutil.which("python3", path="/usr/bin:/bin")
        return path and f"{path} · sandboxed"

    workspace = None  # this conversation's folder, mounted as /work; set by the app

    def run(self, args):
        if self.workspace:  # created on first use, so chats without Python leave nothing behind
            try:
                Path(self.workspace).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                Path(self.workspace).mkdir(mode=0o700, exist_ok=True)
            except OSError:
                self.workspace = None  # then a throwaway /tmp, as without a conversation folder
        cmd = [*sandbox_argv(self.workspace), "python3", "-I", "-c", args["code"]]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=self.timeout,
                                    preexec_fn=_limit_resources)
        except subprocess.TimeoutExpired:
            return f"Timed out after {self.timeout} s."
        out = result.stdout
        if result.stderr:
            out += ("\n" if out else "") + result.stderr
        if result.returncode:
            out += f"\n(exit code {result.returncode})"
        shown, missing = shown_files(self.workspace, args.get("show"))
        if shown:
            out += "\n(Shown to the user: " + ", ".join(p.name for p in shown) + ")"
        if missing:
            out += "\n(Not found in /work, so not shown: " + ", ".join(missing) + ")"
        return out.strip() or "(no output)"


class WebSearch(Tool):
    """Web search through your own Tavily or Exa key (both have free monthly quotas)."""

    name = "web_search"
    description = (
        "Search the web for current or niche information. Returns titles, URLs and text "
        "snippets of the top results. Use specific queries; cite the URLs you rely on."
    )
    schema = {
        "type": "object",
        "properties": {"query": {"type": "string", "description": "Search query"}},
        "required": ["query"],
    }
    timeout = 20

    def __init__(self, provider, key):
        self.provider, self.key = provider, key

    def search(self, query):
        if self.provider == "tavily":
            url, headers = "https://api.tavily.com/search", {"Authorization": f"Bearer {self.key}"}
            body = {"query": query, "max_results": 5, "search_depth": "basic"}
        else:
            url, headers = "https://api.exa.ai/search", {"x-api-key": self.key}
            body = {"query": query, "type": "auto", "numResults": 5,
                    "contents": {"highlights": {"maxCharacters": 600}}}
        req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={
            **headers, "Content-Type": "application/json", "User-Agent": "quaero"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            results = json.load(r).get("results") or []
        return [{"title": x.get("title") or x.get("url", ""), "url": x.get("url", ""),
                 "snippet": x.get("content") or " … ".join(x.get("highlights") or [])}
                for x in results]

    def run(self, args):
        try:
            results = self.search(args["query"])
        except urllib.error.HTTPError as e:
            raise OSError(f"{self.provider} returned HTTP {e.code}") from e
        if not results:
            return "No results."
        return "\n\n".join(f"[{i}] {r['title']}\nURL: {r['url']}\n{r['snippet'].strip()}"
                           for i, r in enumerate(results, 1))


def result_links(text):
    """Sources from a WebSearch.run() result, for the UI."""
    links, title = [], ""
    for line in (text or "").splitlines():
        if line.startswith("[") and "] " in line:
            title = line.split("] ", 1)[1]
        elif line.startswith("URL: "):
            links.append({"url": line[5:].strip(), "title": title})
    return links


@functools.cache
def sandbox_works():
    """Whether bubblewrap can create its namespaces here. Some systems (Ubuntu 23.10+
    by default) block unprivileged user namespaces, which bubblewrap needs."""
    if shutil.which("bwrap") is None:
        return False
    try:
        probe = subprocess.run(["bwrap", "--unshare-user", "--ro-bind", "/", "/", "true"],
                               capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0


IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
               ".webp": "image/webp", ".svg": "image/svg+xml"}
MAX_IMAGE_BYTES = 8 << 20


def shown_files(folder, names):
    """The files the model listed to show, resolved inside the conversation folder.

    Returns (existing paths, names that aren't there). Names may be relative or start with
    /work/; anything outside the folder (../, other absolute paths) counts as not found.
    """
    if not folder or not isinstance(names, list):
        return [], []
    base = Path(folder).resolve()
    found, missing = [], []
    for name in names:
        if not isinstance(name, str) or not name.strip():
            continue
        rel = name.strip().removeprefix("/work/").lstrip("/")
        path = (base / rel).resolve()
        if path in found:
            continue  # listed twice
        if path.is_relative_to(base) and path.is_file():
            found.append(path)
        else:
            missing.append(name)
    return found, missing


def is_inline_image(path):
    """Shown in the chat (else offered as a file to save)."""
    return Path(path).suffix.lower() in IMAGE_TYPES and Path(path).stat().st_size <= MAX_IMAGE_BYTES


def sandbox_argv(workdir=None):
    """bubblewrap: read-only system, private /tmp as home, no network or user files.

    `workdir` (the conversation's folder) is the one writable place that outlives a run,
    mounted at /work.
    """
    argv = ["bwrap", "--ro-bind", "/usr", "/usr", "--ro-bind", "/etc", "/etc"]
    for d in ("bin", "sbin", "lib", "lib64", "lib32"):
        path = "/" + d
        if os.path.islink(path):
            argv += ["--symlink", os.readlink(path), path]
        elif os.path.isdir(path):
            argv += ["--ro-bind", path, path]
    argv += [
        "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
        "--unshare-all", "--die-with-parent", "--new-session",
        "--clearenv", "--setenv", "PATH", "/usr/bin:/bin", "--setenv", "HOME", "/tmp",
        "--setenv", "LANG", "C.UTF-8", "--setenv", "MPLBACKEND", "Agg",
    ]
    if workdir:
        # Caches (matplotlib's font list takes seconds to build) live with the conversation too.
        argv += ["--bind", str(workdir), "/work", "--chdir", "/work",
                 "--setenv", "XDG_CACHE_HOME", "/work/.cache",
                 "--setenv", "MPLCONFIGDIR", "/work/.cache/matplotlib"]
    else:
        argv += ["--chdir", "/tmp"]
    return argv


def _limit_resources():
    import resource

    resource.setrlimit(resource.RLIMIT_AS, (2 << 30, 2 << 30))  # 2 GiB address space
    resource.setrlimit(resource.RLIMIT_FSIZE, (100 << 20, 100 << 20))  # 100 MiB files


LOCAL_TOOLS = {t.name: t for t in (Calculator(), Python())}


def locations():
    """{tool id: the program it runs} for the local tools that are installed."""
    return {name: t.location() for name, t in LOCAL_TOOLS.items() if t.available()}


def available_ids():
    """Tool ids usable on this machine (web search is always offered)."""
    return ["web"] + [name for name, t in LOCAL_TOOLS.items() if t.available()]


def run_tool(name, args, extra=None):
    """Run a local tool; returns (text, is_error). extra: {name: Tool} beyond LOCAL_TOOLS."""
    tool = (extra or {}).get(name) or LOCAL_TOOLS.get(name)
    if not tool or not tool.available():
        return f"Unknown or unavailable tool: {name}", True
    try:
        text = tool.run(args)
    except (KeyError, TypeError):
        return f"Bad arguments for {name}: {args!r}", True
    except (OSError, subprocess.SubprocessError) as e:
        return f"{name} failed: {e}", True
    if len(text) > MAX_OUTPUT:
        text = text[:MAX_OUTPUT] + f"\n… (truncated, {len(text)} characters total)"
    return text, False


def openai_spec(tool):
    return {"type": "function", "function": {"name": tool.name, "description": tool.description,
                                             "parameters": tool.schema}}


def openai_specs(names):
    return [openai_spec(LOCAL_TOOLS[n]) for n in names if n in LOCAL_TOOLS]


def mcp_specs(names):
    return [{"name": n, "description": LOCAL_TOOLS[n].description, "inputSchema": LOCAL_TOOLS[n].schema}
            for n in names if n in LOCAL_TOOLS]


TOOLS_PROMPT = (
    "\n\nYou have tools. Use them only when they clearly help: web search for current or "
    "niche facts you aren't sure about, the calculator for exact math and conversions, "
    "Python for real computation and for charts, images or files the user asked for (save "
    "them in its working directory to attach them). For questions you can answer reliably, "
    "answer directly."
)
