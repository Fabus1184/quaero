import shutil
import subprocess
from pathlib import Path

import pytest

UI = Path(__file__).resolve().parent.parent / "quaero" / "ui.html"


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_page_script_parses(tmp_path):
    page = UI.read_text()
    script = page[page.index("<script>") + len("<script>"):page.index("</script>")]
    path = tmp_path / "ui.js"
    path.write_text(script)
    result = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_no_global_named_claude():
    # Artifact viewers define a locked window.claude; a page global with that name kills the script.
    import re

    page = UI.read_text()
    script = page[page.index("<script>") + len("<script>"):page.index("</script>")]
    assert not re.search(r"^(?:let|const|var|function)\s+claude\b|^let [^;]*\bclaude\s*=", script, re.M)
