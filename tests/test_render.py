from quaero.render import pygments_css, render_markdown


def test_basic_markdown():
    html = render_markdown("**bold** and `code`\n\n- one\n- two")
    assert "<strong>bold</strong>" in html
    assert "<code>code</code>" in html
    assert html.count("<li>") == 2


def test_code_block_gets_header_copy_button_and_highlighting():
    html = render_markdown("```python\nprint('hi')\n```")
    assert '<div class="code">' in html
    assert '<span class="label">python</span>' in html
    assert 'data-copy="code"' in html
    assert '<span class="nb">print</span>' in html  # Pygments token classes


def test_unknown_language_falls_back_to_plain_text():
    html = render_markdown("```notalanguage\nx = 1\n```")
    assert '<span class="label">notalanguage</span>' in html
    assert "x = 1" in html


def test_dangling_fence_renders_as_code_while_streaming():
    html = render_markdown("Run this:\n\n```text\nls -la")
    assert '<div class="code">' in html
    assert "ls -la" in html


def test_raw_html_from_the_model_is_escaped():
    html = render_markdown('<img src=x onerror="alert(1)">\n\nhi <script>alert(1)</script>')
    assert "<img" not in html
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_tables():
    html = render_markdown("| a | b |\n|---|---|\n| 1 | 2 |")
    assert "<table>" in html and "<td>2</td>" in html


def test_pygments_css_covers_both_themes():
    css = pygments_css()
    assert ".dark .code pre" in css and ".light .code pre" in css


def test_tex_becomes_mathml_but_money_and_code_stay():
    html = render_markdown("Euler: $e^{i\\pi}+1=0$, costs $5 and $10, code `$x$`.")
    assert html.count("<math ") == 1 and "$5 and $10" in html and "<code>$x$</code>" in html
    display = render_markdown("$$\\int_0^1 x^2\\,dx$$")
    assert display.startswith('<div class="math-display"><math') and 'display="block"' in display
    assert "<math " in render_markdown("\\(a_1\\) and \\[b^2\\]")


def test_mathml_is_sanitized():
    html = render_markdown("$\\text{<script>alert(1)</script>}$ and $\\href{javascript:alert(1)}{x}$")
    assert "<script" not in html and "javascript:" not in html and "href" not in html
    assert "<mtext>alert(1)</mtext>" in html  # the text survives, harmless


def test_broken_tex_shows_its_source():
    assert '<code class="math-src">$\\frac{1}{$</code>' in render_markdown("broken $\\frac{1}{$ end")


def test_markdown_images_never_load():
    html = render_markdown("A ![plot](plot.png) B ![logo](https://x.org/a.png) C `![a](b.png)`")
    assert "<img" not in html  # own files show as cards; web images would be fetched
    assert '<a href="https://x.org/a.png">logo</a>' in html and "<code>![a](b.png)</code>" in html


def test_signs_are_tight_subtraction_is_not():
    html = render_markdown("$c = -1$ and $(a) - b$")
    assert '<mo>&#x0003D;</mo><mo form="prefix">&#x02212;</mo><mn>1</mn>' in html  # sign
    assert '&#x00029;</mo><mo>&#x02212;</mo><mi>b</mi>' in html  # subtraction after ")"


def test_fenced_code_inside_a_list_item_is_a_code_block():
    html = render_markdown("- Using du:\n  ```bash\n  du -ah .\n  ```\n  It lists directories too.")
    assert '<li>Using du:\n  <div class="code">' in html and '<span class="label">bash</span>' in html
    assert "It lists directories too.</li>" in html


def test_lists_right_after_a_line_or_a_code_block():
    html = render_markdown("**New:**\n- one\n- two\n\nSources:\n1. a\n2. b")
    assert "<p><strong>New:</strong></p>\n<ul>\n<li>one</li>" in html and "<ol>\n<li>a</li>" in html
    html = render_markdown("```text\nheader:\n- not a list\n```\n- a\n- b")
    assert "- not a list" in html and "<ul>\n<li>a</li>" in html
