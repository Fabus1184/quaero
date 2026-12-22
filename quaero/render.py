"""Markdown to HTML for answers, with Pygments highlighting and copyable code blocks."""

import html
import re
from html.parser import HTMLParser
from xml.etree import ElementTree

import markdown
from latex2mathml.converter import convert as latex_to_mathml
from markdown.inlinepatterns import InlineProcessor
from markdown.util import AtomicString
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import TextLexer, get_lexer_by_name
from pygments.util import ClassNotFound

_FENCE_RE = re.compile(r"^\s{0,3}(```|~~~)", re.M)
_CODE_RE = re.compile(r'<pre><code(?: class="language-([^"]+)")?>(.*?)</code></pre>', re.S)
_FORMATTER = HtmlFormatter(nowrap=True)


def _new_md():
    # SuperFences: fenced code also inside list items, each fence rendered as our code block.
    fences = {"custom_fences": [{"name": "*", "class": "code", "format": _fenced_code}]}
    md = markdown.Markdown(extensions=["pymdownx.superfences", "tables", "sane_lists"],
                           extension_configs={"pymdownx.superfences": fences})
    # Never pass model-generated raw HTML through to the page.
    md.preprocessors.deregister("html_block")
    md.inlinePatterns.deregister("html")
    # after [text](url) and <url>, before emphasis, so _ and * in an address stay as they are
    md.inlinePatterns.register(_BareLink(_BARE_LINK, md), "bare_link", 115)
    return md


# A web address in plain text: https://…, http://… or www.…; \x02…\x03 is Python-Markdown's
# placeholder for something it has already handled: an escaped character ("\_") or an element.
_BARE_LINK = r"(?<![\w/@.])(?:https?://|www\.)(?=\w|\[)(?:[^\s<>\"“”`\x02\x03]|\x02klzzwxh:\d+\x03)+"


class _BareLink(InlineProcessor):
    ANCESTOR_EXCLUDES = ("a",)  # already the text of a link

    def __init__(self, pattern, md):
        super().__init__(pattern, md)
        self.compiled_re = re.compile(pattern, re.I)

    def handleMatch(self, m, data):
        url = m.group(0)
        for p in re.finditer(r"\x02klzzwxh:(\d+)\x03", url):
            if not isinstance(self.md.treeprocessors["inline"].stashed_nodes.get(p.group(1)), str):
                url = url[:p.start()]  # an element, e.g. code right after the address
                break
        while url:  # punctuation after the address belongs to the sentence, as does an unopened bracket
            last = url[-1]
            if last in ".,:;!?…'’*_~|»" or (last in ")]" and url.count(last) > url.count("(["[last == "]"])):
                url = url[:-1]
            else:
                break
        text = self.unescape(url)
        a = ElementTree.Element("a", href=text if "://" in text else "https://" + text)
        a.text = AtomicString(text)
        return a, m.start(), m.start() + len(url)


def _fenced_code(source, language, class_name, options, md, **kwargs):
    return _code_html(language or "", source)


def _code_block(m):
    """An indented (unfenced) code block from Markdown, as the same code block component."""
    return _code_html(html.unescape(m.group(1) or ""), html.unescape(m.group(2)))


def _code_html(lang, code):
    try:
        lexer = get_lexer_by_name(lang) if lang else TextLexer()
    except ClassNotFound:
        lexer = TextLexer()
    body = highlight(code, lexer, _FORMATTER)
    return block(html.escape(lang or "text"), [_copy_button('data-copy="code"')],
                 f'<pre><code class="hl">{body}</code></pre>')


def block(label, buttons, body="", cls=""):
    """The block component for code and files: a header bar (label left, buttons right) and a body.

    `label` and `body` are HTML; `buttons` come from _button. Code blocks, the Python tool's code
    and the files the model shows all use it, so they look and behave the same.
    """
    classes = f"code {cls}".strip()
    return (f'<div class="{classes}"><div class="code-h"><span class="label">{label}</span>'
            f'<span class="acts">{"".join(buttons)}</span></div>{body}</div>')


def _button(text, attrs):
    """A header-bar text button; it flashes when clicked (see flash() in ui.html)."""
    return f'<button class="copy" {attrs}>{text}</button>'


# Lucide "copy" (ISC license); the page swaps it for a check mark after copying.
COPY_ICON = ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
             'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
             '<rect width="14" height="14" x="8" y="8" rx="2" ry="2"/>'
             '<path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/></svg>')


def _copy_button(attrs):
    """The copy button every block shares: an icon, labelled for screen readers."""
    return f'<button class="copy icon" aria-label="Copy" data-hint="Copy" {attrs}>{COPY_ICON}</button>'


def render_markdown(text):
    # Close a dangling fence while streaming so partial code renders as code.
    if len(_FENCE_RE.findall(text)) % 2:
        text += "\n```"
    text, maths = _take_math(text)
    text = _IMAGE_RE.sub(_image, text)
    text = _LIST_START_RE.sub(_list_start, _blank_after_fences(text))
    out = _CODE_RE.sub(_code_block, _new_md().convert(text))
    return _put_math(out, maths)


# Markdown images from the model: its own files ("chart.png") already appear as a card, so the
# reference is dropped; web images become a plain link, so the page never fetches anything.
_CODE_ALT = r"(```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)|`[^`\n]*`)"  # code: matched first, left alone
_IMAGE_RE = re.compile(_CODE_ALT + r"|!\[([^\]\n]*)\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)", re.S)


# Python-Markdown starts a list only after a blank line, but models write "Sources:" with the
# list right below it; add that blank line (code is matched first and left alone).
_LIST_START_RE = re.compile(
    _CODE_ALT + r"|^([ \t]*(?![-*+]\s|\d+[.)]\s)\S[^\n]*)\n(?=[ \t]*(?:[-*+]|\d+[.)])\s)", re.S | re.M)


def _blank_after_fences(text):
    """A closing code fence directly followed by text (often a list) gets a blank line after it."""
    lines, out, fence = text.split("\n"), [], None
    for i, line in enumerate(lines):
        out.append(line)
        m = re.match(r"\s*(`{3,}|~{3,})", line)
        if not m:
            continue
        if fence is None:
            fence = m.group(1)[0]
        elif m.group(1)[0] == fence and not line.strip().strip(fence):  # the closing fence
            fence = None
            # only top-level fences: inside a list item the text after the code continues the item
            if not line[:1].isspace() and i + 1 < len(lines) and lines[i + 1].strip():
                out.append("")
    return "\n".join(out)


def _list_start(m):
    return m.group(1) if m.group(1) else m.group(2) + "\n\n"


def _image(m):
    if m.group(1):
        return m.group(1)
    alt, url = m.group(2).strip(), m.group(3)
    if url.lower().startswith(("http://", "https://")):
        return f"[{alt or url}]({url})"
    return ""


# ---- math: TeX in $…$, $$…$$, \(…\) and \[…\] becomes MathML, which WebKit draws natively

MATH_PROMPT = (
    "\n\nWrite every mathematical expression, symbol and formula in LaTeX, even short ones: "
    "$...$ inline and $$...$$ on its own line for display. Don't write math with Unicode "
    "symbols or ASCII notation."
)
# Code (fenced or inline) and web addresses are matched first and left alone; then display math,
# then inline math.
# Inline $…$ must hug its content and not be followed by a digit, so "$5 and $10" stays text.
_MATH_RE = re.compile(
    r"(```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)|`[^`\n]*`|https?://[^\s<>\"`]+)"
    r"|\$\$(.+?)\$\$|\\\[(.+?)\\\]"
    r"|\\\((.+?)\\\)|(?<![\\$\w])\$(?=\S)([^$\n]+?)(?<=\S)\$(?![\w$])",
    re.S)
_PLACEHOLDER = "QXMATH{}QX"  # survives Markdown untouched


def _take_math(text):
    """Swap math out for placeholders so Markdown can't mangle it (underscores, asterisks)."""
    maths = []

    def take(m):
        if m.group(1):
            return m.group(1)  # code stays code
        display = m.group(2) is not None or m.group(3) is not None
        tex = next(g for g in m.groups()[1:] if g is not None)
        maths.append((tex.strip(), display))
        token = _PLACEHOLDER.format(len(maths) - 1)
        return f"\n\n{token}\n\n" if display else token
    return _MATH_RE.sub(take, text), maths


def _put_math(out, maths):
    def put(m):
        tex, display = maths[int(m.group(2))]
        return _math_html(tex, display)
    # A display formula is its own paragraph: replace the whole <p> around its placeholder.
    out = re.sub(r"<p>(QXMATH(\d+)QX)</p>", put, out)
    return re.sub(r"(QXMATH(\d+)QX)", put, out)


def _math_html(tex, display):
    try:
        mathml = _clean_mathml(latex_to_mathml(tex, display="block" if display else "inline"))
    except Exception:  # broken or unsupported TeX: show the source rather than nothing
        source = html.escape(f"$${tex}$$" if display else f"${tex}$")
        return f'<code class="math-src">{source}</code>'
    return f'<div class="math-display">{mathml}</div>' if display else mathml


# Only MathML layout elements and attributes reach the page: TeX like \text{<script>} or
# \href{javascript:…} comes out of the converter as raw markup and is dropped here.
_MATH_TAGS = {
    "math", "mrow", "mi", "mn", "mo", "ms", "mtext", "mspace", "msub", "msup", "msubsup", "mfrac",
    "msqrt", "mroot", "mstyle", "merror", "mpadded", "mphantom", "mfenced", "menclose", "munder",
    "mover", "munderover", "mtable", "mtr", "mtd", "mlabeledtr", "semantics", "annotation",
    "mmultiscripts", "mprescripts", "none",
}
_MATH_ATTRS = {
    "xmlns", "display", "mathvariant", "stretchy", "fence", "separator", "lspace", "rspace",
    "form", "accent", "accentunder", "movablelimits", "largeop", "symmetric", "minsize", "maxsize",
    "linethickness", "width", "height", "depth", "columnalign", "rowalign", "columnspacing",
    "rowspacing", "columnlines", "rowlines", "frame", "displaystyle", "scriptlevel", "notation",
    "open", "close", "separators", "align", "encoding",
}


class _MathMLCleaner(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.out = []

    def _open(self, tag, attrs):
        kept = "".join(f' {k}="{html.escape(v or "", quote=True)}"' for k, v in attrs if k in _MATH_ATTRS)
        self.out.append(f"<{tag}{kept}>")

    def handle_starttag(self, tag, attrs):
        if tag in _MATH_TAGS:
            self._open(tag, attrs)

    def handle_startendtag(self, tag, attrs):
        if tag in _MATH_TAGS:
            self._open(tag, attrs)
            self.out.append(f"</{tag}>")

    def handle_endtag(self, tag):
        if tag in _MATH_TAGS:
            self.out.append(f"</{tag}>")

    def handle_data(self, data):
        self.out.append(html.escape(data))

    def handle_charref(self, name):
        if re.fullmatch(r"[xX][0-9a-fA-F]{1,6}|[0-9]{1,7}", name):
            self.out.append(f"&#{name};")

    def handle_entityref(self, name):
        if name.isalnum():
            self.out.append(f"&{name};")


def _clean_mathml(markup):
    cleaner = _MathMLCleaner()
    cleaner.feed(markup)
    cleaner.close()
    out = _FUNC_RE.sub(r'\1<mspace width="0.167em"></mspace>', "".join(cleaner.out))
    return _SIGN_RE.sub(r'\1<mo form="prefix">\2</mo>', out)


# A minus or plus at the start or right after another operator ("= −1", "(−x") is a sign, which
# TeX sets tight; the converter marks it as subtraction, which gets spaces on both sides.
_SIGN_RE = re.compile(
    r"(<mrow>|<math[^>]*>|<mo[^>]*>(?!&#x00029;</mo>|&#x0005D;</mo>|&#x0007D;</mo>)[^<]*</mo>)"
    r"<mo>(&#x02212;|&#x0002B;)</mo>")


# TeX puts a thin space between \sin, \log … and a following variable or number ("cos θ",
# "log₂ n"); the converter leaves it out, so they would touch. With a sub/superscript
# (\log_2, \sin^2) the space goes after the whole scripted name.
_FUNC = (r"<mi>(?:a?r?c?(?:sin|cos|tan|cot|sec|csc)h?|log|ln|lg|exp|lim|max|min|sup|inf|det|dim|"
         r"ker|arg|deg|gcd|hom|Pr)</mi>")
_FUNC_RE = re.compile(
    rf"((?<!<msub>)(?<!<msup>)(?<!<msubsup>){_FUNC}"
    rf"|<(msub|msup|msubsup)>{_FUNC}(?:(?!</?(?:msub|msup|msubsup)>).)*</\2>)"
    r"(?=<m[in][ >])")


def pygments_css():
    dark = HtmlFormatter(style="github-dark").get_style_defs(".dark .code pre")
    light = HtmlFormatter(style="default").get_style_defs(".light .code pre")
    return dark + "\n" + light


# ---- tool calls

TOOL_META = {  # icon, while running, when done
    "web": ("🔍", "Searching the web", "Searched the web"),
    "calculator": ("🧮", "Calculating", "Calculated"),
    "python": ("🐍", "Running Python", "Ran Python"),
}
_PY_FORMATTER = HtmlFormatter(nowrap=True)


def render_answer(parts):
    """An answer is a list of {"type": "text", "md"} and {"type": "tool", ...} parts."""
    return "".join(render_markdown(p["md"]) if p["type"] == "text" else render_tool(p) for p in parts)


def _link(src):
    url = src.get("url", "")
    if not url.startswith(("http://", "https://")):
        return ""
    title = src.get("title") or url
    host = url.split("/")[2].removeprefix("www.")
    return (f'<li><a href="{html.escape(url)}">{html.escape(title)}</a>'
            f' <span class="host">{html.escape(host)}</span></li>')


def render_tool(p):
    tool, status, args = p["tool"], p["status"], p.get("input") or {}
    icon, running, done = TOOL_META.get(p["tool"], ("🛠️", f"Using {p['name']}", f"Used {p['name']}"))
    label = {"running": running + "…", "error": done + " (failed)"}.get(status, done)
    detail, body = "", ""
    result = p.get("result") or ""
    if tool == "web":
        if args.get("query"):
            detail = f'“{html.escape(args["query"])}”'
        sources = [s for s in p.get("sources") or [] if s.get("url", "").startswith(("http://", "https://"))]
        if sources:
            detail += f' <span class="muted">· {len(sources)} source{"s" * (len(sources) != 1)}</span>'
            body = '<ul class="sources">' + "".join(_link(s) for s in sources[:12]) + "</ul>"
        if p.get("note"):
            detail += f' <span class="muted">· {html.escape(p["note"])}</span>'
    elif tool == "calculator":
        expr = html.escape(args.get("expression", ""))
        detail = f"<code>{expr}</code>"
        if result and status == "done":
            detail += f' = <code class="result">{html.escape(result)}</code>'
    elif tool == "python":
        code = args.get("code", "")
        lines = code.count("\n") + 1 if code else 0
        detail = f'<span class="muted">{lines} line{"s" * (lines != 1)}</span>' if code else ""
        if code:
            source = highlight(code, get_lexer_by_name("python"), _PY_FORMATTER)
            body = block("python", [_copy_button('data-copy="code"')],
                         f'<pre><code class="hl">{source}</code></pre>')
    else:
        detail = f"<code>{html.escape(str(args))[:200]}</code>" if args else ""
    if result and (tool not in ("web", "calculator") or status == "error"):
        body += f'<pre class="out">{html.escape(result[:4000])}</pre>'
    spin = '<span class="spin"></span>' if status == "running" else ""
    tag = "details" if body else "div"
    summary = (f'<span class="ti">{icon}</span>{spin}<span class="tl">{label}</span>'
               f'<span class="td">{detail}</span>')
    head = f"<summary>{summary}</summary>" if body else f'<div class="tool-head">{summary}</div>'
    # The files the model chose to show stay visible below the (collapsible) tool block:
    # images in the chat, each file as a chip that reveals it in the file manager.
    files = p.get("files") or []
    shown = "".join(_shown_file(f) for f in files)
    return (f'<{tag} class="tool {status}" data-tid="{html.escape(p["id"])}">{head}'
            f'{f"<div class=tool-body>{body}</div>" if body else ""}</{tag}>'
            f'{f"<div class=tool-files>{shown}</div>" if shown else ""}')


def _shown_file(f):
    """A file the model showed, as a block: name and size in the bar, the image as the body."""
    name = html.escape(f["name"])
    buttons = [_copy_button(f'data-copy-image="{name}"')] if f.get("image") else []
    buttons.append(_button("Show in folder", f'data-reveal-file="{name}"'))
    label = f'<span class="fname">{name} <small>{_size(f["size"])}</small></span>'
    if not f.get("image"):
        return block(label, buttons, cls="file")
    svg = " svg" if name.lower().endswith(".svg") else ""
    return block(label, buttons, cls="file image", body=(
        f'<div class="file-body{svg}">'
        f'<img src="{html.escape(f["url"])}" alt="{name}" data-zoom loading="lazy"></div>'))


def _size(n):
    return f"{n} B" if n < 1024 else f"{n / 1024:.0f} KB" if n < 1 << 20 else f"{n / (1 << 20):.1f} MB"
