"""The page's list of first-screen reads is the server's (S-1188): the limiter lets the server's list go first and
the page asks for the same ones before the rest, so a read on one list and not the other would be held behind or
ahead of the wrong ones."""

from __future__ import annotations

import re
from pathlib import Path

from api.first_screen import FIRST_SCREEN_PATHS

PAGE_LIST = Path(__file__).resolve().parent.parent / "web" / "src" / "lib" / "read-order.ts"


def test_the_page_and_the_server_list_the_same_first_screen_reads() -> None:
    source = PAGE_LIST.read_text(encoding="utf-8")
    block = re.search(r"const FIRST_SCREEN_PATHS[^=]*=\s*new Set\(\[(.*?)\]\)", source, re.S)
    assert block, "the page's list of first-screen reads was not found"
    page = {"/api/" + name for name in re.findall(r'"([^"]+)"', block.group(1))}
    assert page == set(FIRST_SCREEN_PATHS)
