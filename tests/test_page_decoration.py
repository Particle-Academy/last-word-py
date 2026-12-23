"""`page.background` and `page.border` (PHP 0.12.0): the page colour and the frame.

The parity half runs every document through both engines; the rest says what the
feature is without PHP on hand.
"""

from __future__ import annotations

import io
import re
import zipfile
from typing import Any

import pytest

import last_word
from tests._model_parity import assert_parity

BODY = [{"type": "paragraph", "runs": [{"text": "Certificate"}]}]


def _page(**page: Any) -> dict[str, Any]:
    return {"page": page, "blocks": BODY}


def _part(doc: dict[str, Any], name: str) -> str:
    with zipfile.ZipFile(io.BytesIO(last_word.to_bytes(doc))) as archive:
        return archive.read(name).decode("utf-8") if name in archive.namelist() else ""


DOCS: dict[str, dict[str, Any]] = {
    "background": _page(background="#fdfaf3"),
    "default frame": _page(border={}),
    "double frame": _page(border={"style": "double", "width": 6, "color": "#B08D57", "inset": 18}),
    "deep frame, from the text": _page(border={"width": 2.5, "inset": 40}, margins={"top": 100, "left": 90}),
    "frame past Word's limits": _page(border={"width": 40, "inset": 0}),
    "no frame": _page(border={"style": "none"}),
    "all of it": _page(size="a4", orientation="landscape", background="#ABCDEF", border={"style": "dotted"}, header={"left": "x"}),
    "a frame changes at a break": {
        "page": {"border": {"style": "dashed"}},
        "blocks": [
            *BODY,
            {"type": "pageBreak", "page": {"border": {"color": "#112233"}}},
            *BODY,
            {"type": "pageBreak", "page": {"border": {"style": "none"}}},
            *BODY,
        ],
    },
    "refusals": _page(background="red", border={"style": "wavy", "width": 0, "color": 7, "inset": -1}),
    "refusals, more": _page(border={"width": "6", "inset": 10001}),
    "frame wider than the page": _page(border={"width": 200, "inset": 150}),
    "frame wider than a landscape page's short side": _page(orientation="landscape", border={"inset": 305.9, "width": 0.5}),
    "border as a list": _page(border=[1]),
    "border as text": _page(border="thin"),
    "background on a break": {"blocks": [*BODY, {"type": "pageBreak", "page": {"background": "#ffffff", "border": {"width": -3}}}]},
    "errors come in PHP's order": {"title": 3, "meta": {"title": "x"}, "defaultFont": 1, "defaultSize": -1, "page": {"border": 3}, "blocks": []},
}


@pytest.mark.parity
def test_page_decoration_is_php_s_in_every_function(php_oracle) -> None:
    assert_parity(DOCS)


def test_the_page_colour_is_written_with_the_setting_that_shows_it() -> None:
    doc = _page(background="#fdfaf3")
    assert '<w:background w:color="FDFAF3"/><w:body>' in _part(doc, "word/document.xml")
    assert "<w:displayBackgroundShape/>" in _part(doc, "word/settings.xml")
    assert last_word.read(last_word.to_bytes(doc))["page"] == {"background": "#FDFAF3"}


def test_a_frame_is_written_after_the_margins_and_reads_back() -> None:
    border = {"style": "double", "width": 6, "color": "#B08D57", "inset": 18}
    xml = _part(_page(border=border), "word/document.xml")
    assert re.search(r'<w:pgMar [^>]*/><w:pgBorders w:offsetFrom="page"><w:top w:val="double" w:sz="16" w:space="18" w:color="B08D57"/>', xml)
    assert last_word.read(last_word.to_bytes(_page(border=border)))["page"]["border"] == border


def test_an_invalid_decoration_is_removed_by_repair_with_a_note() -> None:
    result = last_word.validate_and_repair(_page(background="red", border={"width": -1}))
    assert result["ok"] is True
    assert result["schema"]["page"] == {}
    assert [e["path"] for e in result["errors"]] == ["page.background", "page.border"]


def test_page_frame_fills_the_defaults_in() -> None:
    from last_word import Schema

    assert Schema.page_frame(_page(border={})) == {"style": "single", "width": 0.5, "color": "#000000", "inset": 24.0}
    assert Schema.page_frame(_page(border={"style": "none"})) is None
    assert Schema.page_frame({}) is None
    assert Schema.page_size(_page(size="a4", orientation="landscape")) == (841.89, 595.28)


def test_a_page_size_no_integer_can_hold_does_not_stop_a_read() -> None:
    raw = last_word.to_bytes({"blocks": BODY})
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as source, zipfile.ZipFile(out, "w") as target:
        for name in source.namelist():
            data = source.read(name)
            if name == "word/document.xml":
                data = data.replace(b'w:w="12240"', b'w:w="1e999"')
            target.writestr(name, data)
    assert last_word.read(out.getvalue())["blocks"] == BODY
