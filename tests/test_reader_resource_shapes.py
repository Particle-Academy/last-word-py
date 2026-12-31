"""All malformed shapes stay linear, including truncated closing names."""

from __future__ import annotations

import json
from pathlib import Path
import time

import pytest

from last_word.archive.xml_budget import XmlBudget
from last_word.exceptions import ArchiveRefused

SHAPES = json.loads(
    (Path(__file__).parent / "fixtures/reader-word-shapes.json").read_text()
)
LIMITS = {
    key: 10000000
    for key in (
        "maxModelElements",
        "maxStructureElements",
        "maxStyles",
        "maxTotalAttributes",
    )
}


def test_all_32_supplied_malformed_shapes_are_present():
    assert len(SHAPES) == 32


@pytest.mark.parametrize("name", list(SHAPES))
@pytest.mark.parametrize(
    "encoding,bom",
    [("utf8", b""), ("utf-16le", b"\xff\xfe"), ("utf-16be", b"\xfe\xff")],
)
def test_resource_shapes_grow_linearly(name, encoding, bom):
    unit, prefix = SHAPES[name]

    def elapsed(size):
        data = bom + ("<w:document>" + prefix + unit * size).encode(encoding)
        samples = []
        for _ in range(2):
            budget = XmlBudget(LIMITS)
            start = time.process_time()
            budget.check(data, "part.xml")
            samples.append(time.process_time() - start)
        return min(samples)

    small = elapsed(5000)
    large = elapsed(20000)
    assert large < max(0.15, small * 8), (name, encoding, small, large)


def test_element_after_broken_closing_tags_is_still_counted():
    budget = XmlBudget({**LIMITS, "maxStructureElements": 1})
    with pytest.raises(ArchiveRefused) as caught:
        budget.check(b"<root>" + b"</a" * 21 + b"<p/>", "part.xml")
    assert (caught.value.limit, caught.value.max, caught.value.actual) == (
        "maxStructureElements",
        1,
        2,
    )


def test_a_style_scope_does_not_end_at_a_matched_name_without_a_delimiter():
    budget = XmlBudget({**LIMITS, "maxStyles": 2})
    with pytest.raises(ArchiveRefused) as caught:
        budget.check(b"<styles></styles<p/><p/>", "part.xml")
    assert (caught.value.limit, caught.value.max, caught.value.actual) == (
        "maxStyles",
        2,
        3,
    )
