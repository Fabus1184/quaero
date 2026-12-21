"""Message content: attachments, and conversion between the two API formats.

Turns are stored in Anthropic's content-block format (a string, or a list of
text/image blocks) and converted for OpenRouter's OpenAI-style API on send.
"""

import base64
import json
import re

from gi.repository import GdkPixbuf

MAX_IMAGE_EDGE = 1568  # larger images get downscaled by the APIs anyway
MAX_PNG_BYTES = 3_500_000
MAX_TEXT_FILE_BYTES = 512_000
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
# Clipboard formats that carry nothing but the plain text itself.
PLAIN_TEXT_MIMES = {"text/plain", "UTF8_STRING", "STRING", "TEXT", "COMPOUND_TEXT",
                    "TARGETS", "TIMESTAMP", "MULTIPLE", "SAVE_TARGETS"}


def is_plain_text(mimes):
    return all(m in PLAIN_TEXT_MIMES or m.startswith("text/plain") for m in mimes)


def image_attachment(pixbuf, name):
    """Downscale and encode an image for the API, with a small thumbnail for the UI."""
    w, h = pixbuf.get_width(), pixbuf.get_height()
    scale = min(1.0, MAX_IMAGE_EDGE / max(w, h))
    if scale < 1:
        pixbuf = pixbuf.scale_simple(int(w * scale), int(h * scale), GdkPixbuf.InterpType.BILINEAR)
    _, data = pixbuf.save_to_bufferv("png", [], [])
    media = "image/png"
    if len(data) > MAX_PNG_BYTES:  # photos: PNG gets huge, JPEG stays well under API limits
        if pixbuf.get_has_alpha():
            pixbuf = pixbuf.composite_color_simple(pixbuf.get_width(), pixbuf.get_height(),
                                                   GdkPixbuf.InterpType.BILINEAR, 255, 1,
                                                   0xFFFFFF, 0xFFFFFF)
        _, data = pixbuf.save_to_bufferv("jpeg", ["quality"], ["85"])
        media = "image/jpeg"
    th = 120 / pixbuf.get_height()
    thumb = pixbuf.scale_simple(max(1, int(pixbuf.get_width() * th)), 120,
                                GdkPixbuf.InterpType.BILINEAR)
    _, tdata = thumb.save_to_bufferv("png", [], [])
    return {
        "kind": "image",
        "name": name,
        "media": media,
        "data": base64.b64encode(data).decode(),
        "thumb": "data:image/png;base64," + base64.b64encode(tdata).decode(),
        "size": f"{pixbuf.get_width()}×{pixbuf.get_height()}",
    }


def text_attachment(text, name):
    return {"kind": "text", "name": name, "text": text}


def summary(att):
    """What the page needs to draw an attachment chip."""
    if att["kind"] == "image":
        keys = ("id", "kind", "name", "thumb", "size")
        return {k: att[k] for k in keys}
    text = att["text"]
    return {"id": att["id"], "kind": "text", "name": att["name"],
            "lines": text.count("\n") + 1, "chars": len(text), "preview": text.strip()[:400]}


def user_content(prompt, atts):
    """The user's message: prompt first, attachments appended as separate blocks."""
    if not atts:
        return prompt
    blocks = [{"type": "text", "text": prompt}] if prompt else []
    for a in atts:
        if a["kind"] == "image":
            blocks.append({"type": "image", "source": {
                "type": "base64", "media_type": a["media"], "data": a["data"]}})
        else:
            blocks.append({"type": "text",
                           "text": f'<attachment name="{a["name"]}">\n{a["text"]}\n</attachment>'})
    return blocks


def to_openai(content):
    """Anthropic-style content -> OpenAI/OpenRouter chat content."""
    if isinstance(content, str):
        return content
    out = []
    for b in content:
        if b["type"] == "image":
            src = b["source"]
            out.append({"type": "image_url",
                        "image_url": {"url": f"data:{src['media_type']};base64,{src['data']}"}})
        else:
            out.append({"type": "text", "text": b["text"]})
    return out


def flatten(content):
    if isinstance(content, str):
        return content
    return "\n\n".join(b["text"] if b["type"] == "text" else "[image]" for b in content)


def transcript(history):
    """Earlier turns as text, to bring a fresh Claude process up to speed."""
    lines = ["(Earlier in this conversation, answered by another model:)\n"]
    for m in history:
        who = "User" if m["role"] == "user" else "Assistant"
        lines.append(f"{who}: {flatten(m['content'])}\n")
    lines.append("---\n\n")
    return "\n".join(lines)


_LINKS_RE = re.compile(r"Links:\s*(\[.*?\])\s*(?:\n|$)", re.S)


def search_links(text):
    """Source links from a Claude Code WebSearch result ("Links: [{title, url}, ...]")."""
    links = []
    for m in _LINKS_RE.finditer(text or ""):
        try:
            links += [{"url": x.get("url", ""), "title": x.get("title", "")}
                      for x in json.loads(m.group(1)) if isinstance(x, dict)]
        except ValueError:
            continue
    seen, unique = set(), []
    for link in links:
        if link["url"] and link["url"] not in seen:
            seen.add(link["url"])
            unique.append(link)
    return unique


def usd(v):
    """Dollars, switching to cents below 10¢: $4, $0.13, 3.2¢, 0.42¢ (the page's usd() matches)."""
    if v == 0:
        return "$0"
    if v < 0.1:
        return f"{float(f'{v * 100:.2g}'):g}¢"
    return f"${round(v, 2):g}"
