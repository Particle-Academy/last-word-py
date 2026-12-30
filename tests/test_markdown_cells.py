"""Nothing a table cell holds may end its cell or its row.

`tests/data/markdown-cells.json` is shared with the PHP and Node packages, byte for byte; each
pins its sha256.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import pytest

import last_word

RAW = (Path(__file__).parent / "data" / "markdown-cells.json").read_bytes().replace(b"\r\n", b"\n")
CASES = json.loads(RAW)["cases"]


def test_the_cases_are_the_ones_the_other_packages_have() -> None:
    assert hashlib.sha256(RAW).hexdigest() == "fe97527084a708f0b637cc746ed4f298a7d69857fe33484930ff93d9c908b32e"


def _cell(text: str) -> dict[str, Any]:
    return {"blocks": [{"type": "paragraph", "runs": [{"text": text}]}]}


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_a_cell_stays_in_its_column(case: dict[str, Any]) -> None:
    rows = [{"header": True, "cells": [_cell("one"), _cell("two")]}, {"cells": [{"blocks": case["blocks"]}, _cell("next")]}]
    markdown = last_word.to_markdown({"blocks": [{"type": "table", "rows": rows}, {"type": "paragraph", "runs": [{"text": "after"}]}]})
    lines = re.split(r"\r\n|\r|\n", markdown)
    assert len(lines) == 6
    # As GFM splits it: a backslash and the character after it are a pair.
    assert re.sub(r"\\.", "", lines[2]).count("|") == 3

    blocks = last_word.from_markdown(markdown)["blocks"]
    assert [block["type"] for block in blocks] == ["table", "paragraph"]
    cells = blocks[0]["rows"][1]["cells"]
    assert len(cells) == 2 and cells[1] == _cell("next")
    runs = cells[0]["blocks"][0]["runs"]
    assert "".join(run["text"] for run in runs) == case["text"]
    assert [run["link"] for run in runs if "link" in run] == ([case["link"]] if "link" in case else [])
