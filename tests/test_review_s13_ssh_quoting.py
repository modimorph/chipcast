"""S13 regression: Windows' command-line parser reads a backslash before a double quote as an
escaped quote, so `... C:\\dir\\"` inside `powershell -Command "..."` loses its closing quote
("The string is missing the terminator"). Found on the first real run of `pc4090.sh`."""

from __future__ import annotations

import re
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "runners" / "pc4090.sh"


def test_no_backslash_before_a_closing_quote_in_ssh_powershell_commands():
    bad = [
        line.strip()
        for line in SCRIPT.read_text().splitlines()
        if "ssh pc" in line and re.search(r'\\"', line)
    ]
    assert bad == []


def test_move_item_target_is_a_directory_path_without_trailing_backslash():
    text = SCRIPT.read_text()
    assert (
        r"Move-Item -Force C:\cluster\chipcast\*.py C:\cluster\chipcast\bench" in text
    )
