from quaero import content

IMAGE = {"kind": "image", "name": "shot", "media": "image/png", "data": "QUJD"}
TEXT = {"kind": "text", "name": "log.txt", "text": "line 1\nline 2"}


def test_plain_prompt_stays_a_string():
    assert content.user_content("hi", []) == "hi"


def test_attachments_are_appended_after_the_prompt():
    blocks = content.user_content("explain", [TEXT, IMAGE])
    assert blocks[0] == {"type": "text", "text": "explain"}
    assert blocks[1]["text"] == '<attachment name="log.txt">\nline 1\nline 2\n</attachment>'
    assert blocks[2] == {"type": "image",
                         "source": {"type": "base64", "media_type": "image/png", "data": "QUJD"}}


def test_attachments_without_prompt():
    blocks = content.user_content("", [IMAGE])
    assert [b["type"] for b in blocks] == ["image"]


def test_to_openai_converts_images_to_data_urls():
    out = content.to_openai(content.user_content("what is this", [IMAGE]))
    assert out[0] == {"type": "text", "text": "what is this"}
    assert out[1] == {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}}
    assert content.to_openai("plain") == "plain"


def test_transcript_flattens_images():
    history = [
        {"role": "user", "content": content.user_content("look", [IMAGE])},
        {"role": "assistant", "content": "A cat."},
    ]
    text = content.transcript(history)
    assert "User: look\n\n[image]" in text
    assert "Assistant: A cat." in text


def test_summary_for_text_attachment():
    s = content.summary({**TEXT, "id": "abc"})
    assert s == {"id": "abc", "kind": "text", "name": "log.txt", "lines": 2, "chars": 13,
                 "preview": "line 1\nline 2"}


def test_plain_text_detection():
    assert content.is_plain_text({"text/plain", "text/plain;charset=utf-8", "TARGETS"})
    assert not content.is_plain_text({"text/plain", "text/html"})
    assert not content.is_plain_text({"text/plain", "vscode-editor-data"})


def test_image_attachment_is_downscaled():
    from gi.repository import GdkPixbuf

    big = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 3136, 400)
    big.fill(0x336699FF)
    att = content.image_attachment(big, "big")
    assert att["size"] == "1568×200"
    assert att["media"] == "image/png"
    assert att["thumb"].startswith("data:image/png;base64,")


def test_usd_switches_to_cents_below_ten_cents():
    from quaero.content import usd

    cases = {0: "$0", 4: "$4", 20: "$20", 0.13: "$0.13", 1.5: "$1.5", 0.1: "$0.1",
             0.099: "9.9¢", 0.032: "3.2¢", 0.01: "1¢", 0.0042: "0.42¢", 0.001: "0.1¢", 0.000123: "0.012¢"}
    assert {v: usd(v) for v in cases} == cases
