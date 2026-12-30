"""A document's look comes from its styles as much as from its paragraphs. `read()` resolves
them, says what differs from what this package writes unasked, and reports what the model
cannot hold. The fixture is shared with last-word (PHP) and last-word-js, byte for byte; each
pins its sha256."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

import pytest

import last_word
from tests._files import NS, docx

SF_SHA256 = "3de11b1f84428d6b8caf3b7b496e46985a3244631a72efe1b5329e079c6e61f4"
_RAW = (Path(__file__).parent / "data" / "style-formatting.json").read_bytes().replace(b"\r\n", b"\n")
CASES: list[dict[str, Any]] = json.loads(_RAW)["cases"]
_XML = '<?xml version="1.0" encoding="UTF-8"?>'
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"

each_case = pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])


def bytes_of(case: dict[str, Any]) -> bytes:
    parts: dict[str, Any] = {"word/styles.xml": f"{_XML}<w:styles {NS}>{case['styles']}</w:styles>"}
    rels = f'<Relationship Id="rIdL" Type="{_REL}hyperlink" Target="https://example.com/" TargetMode="External"/>'
    if "numbering" in case:
        parts["word/numbering.xml"] = f"{_XML}<w:numbering {NS}>{case['numbering']}</w:numbering>"
    if "theme" in case:
        parts["word/theme/theme1.xml"] = _XML + case["theme"]
        rels += f'<Relationship Id="rIdT" Type="{_REL}theme" Target="theme/theme1.xml"/>'
    band = ""
    if "header" in case:
        parts["word/header1.xml"] = f"{_XML}<w:hdr {NS}>{case['header']}</w:hdr>"
        rels += f'<Relationship Id="rIdH" Type="{_REL}header" Target="header1.xml"/>'
        band = '<w:headerReference w:type="default" r:id="rIdH"/>'
    parts["word/_rels/document.xml.rels"] = (
        f'{_XML}<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{rels}</Relationships>'
    )
    return docx(f"{case['body']}<w:sectPr>{band}</w:sectPr>", parts)


def _kept(doc: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in doc.items() if key != "unrepresented"}


def test_the_cases_are_the_other_packages() -> None:
    assert hashlib.sha256(_RAW).hexdigest() == SF_SHA256


@each_case
def test_reads_what_a_document_is_set_in(case: dict[str, Any]) -> None:
    read = last_word.read(bytes_of(case))
    assert read == case["read"]
    assert last_word.validate(read) == []


@each_case
def test_writes_it_so_that_it_reads_the_same_again(case: dict[str, Any]) -> None:
    read = _kept(last_word.read(bytes_of(case)))
    raw = last_word.to_bytes(read)
    again = _kept(last_word.read(raw))
    assert again == read
    assert last_word.to_bytes(again) == raw


def test_a_tracked_change_keeps_styled_text() -> None:
    styles = (
        '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:pPr><w:spacing w:before="200"/></w:pPr>'
        '<w:rPr><w:color w:val="AA0000"/><w:sz w:val="50"/></w:rPr></w:style>'
    )
    body = (
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/><w:jc w:val="center"/><w:pPrChange w:id="1" w:author="A"><w:pPr>'
        '<w:pStyle w:val="Heading1"/></w:pPr></w:pPrChange></w:pPr><w:r><w:rPr><w:b/><w:sz w:val="20"/>'
        '<w:rPrChange w:id="2" w:author="A"><w:rPr/></w:rPrChange></w:rPr><w:t>x</w:t></w:r></w:p>'
    )
    read = last_word.read(bytes_of({"styles": styles, "body": body}), preserve_tracked_changes=True)
    block = read["blocks"][0]
    assert block["runs"][0]["revision"]["format"]["from"] == {"bold": False, "color": "#AA0000"}
    assert block["revision"]["format"]["from"] == {"keepNext": False}
    assert read["styles"]["heading1"] == {"size": 25, "spaceBefore": 10, "spaceAfter": 0, "lineHeight": 1}
    assert last_word.validate(read) == []


def test_false_is_honoured_where_the_style_says_true() -> None:
    light = [{"text": "light", "bold": False}]
    doc: dict[str, Any] = {
        "blocks": [
            {"type": "heading", "level": 1, "keepNext": False, "runs": light},
            {"type": "quote", "blocks": [{"type": "paragraph", "runs": [{"text": "upright", "italic": False}]}]},
            {"type": "paragraph", "runs": [{"text": "plain", "underline": False, "link": "https://example.com/"}]},
            {"type": "table", "rows": [{"header": True, "cells": [{"blocks": [{"type": "paragraph", "runs": light}]}]}]},
            {
                "type": "list",
                "items": [
                    {"runs": [{"text": "a"}], "align": "center", "spaceBefore": 6, "keepNext": True, "shading": "#EEEEEE"},
                    {"runs": [{"text": "b"}], "spaceAfter": 0, "indentLeft": 20, "children": [{"runs": [{"text": "c"}], "lineHeight": 1.5}]},
                ],
            },
        ]
    }
    assert last_word.validate(doc) == []
    assert last_word.read(last_word.to_bytes(doc))["blocks"] == doc["blocks"]


def test_a_document_that_states_nothing_stays_terse() -> None:
    runs = [{"text": "x"}]
    code_and_link = [{"text": "a "}, {"text": "b", "code": True}, {"text": "c", "link": "https://example.com/"}]
    doc: dict[str, Any] = {
        "defaultFont": "Georgia",
        "defaultSize": 12,
        "blocks": [
            {"type": "heading", "level": 3, "runs": runs},
            {"type": "paragraph", "runs": code_and_link},
            {"type": "list", "items": [{"runs": runs, "children": [{"runs": runs}]}, {"runs": runs}]},
            {"type": "quote", "blocks": [{"type": "paragraph", "runs": runs}, {"type": "list", "items": [{"runs": runs}]}]},
            {"type": "table", "rows": [{"cells": [{"blocks": [{"type": "paragraph", "runs": runs}]}]}]},
            {"type": "paragraph", "runs": [{"text": "", "footnote": {"blocks": [{"type": "paragraph", "runs": runs}]}}]},
            {"type": "paragraph", "runs": runs},
        ],
    }
    assert last_word.read(last_word.to_bytes(doc)) == doc


def _style(n: int, inner: str) -> str:
    return f'<w:style w:type="paragraph" w:styleId="S{n}">{inner}</w:style>'


@pytest.mark.parametrize(
    "styles",
    [
        "".join(_style(i, f'<w:basedOn w:val="S{i + 1}"/><w:rPr><w:b/></w:rPr>') for i in range(1, 20001)),
        "".join(_style(i, f'<w:basedOn w:val="S{i % 20000 + 1}"/>') for i in range(1, 20001)),
        _style(1, f'<w:rPr><w:rFonts w:ascii="{"f" * 100000}"/></w:rPr>'),
        _style(
            1,
            '<w:pPr><w:spacing w:before="1e300" w:after="-1e300" w:line="1e999" w:lineRule="exact"/><w:ind w:left="nan" w:hanging="1e18"/></w:pPr>'
            '<w:rPr><w:sz w:val="1e300"/><w:spacing w:val="-1e300"/></w:rPr>',
        ),
    ],
    ids=["a chain of 20,000", "a circle of 20,000", "a font name of 100,000 characters", "numbers past every end"],
)
def test_hostile_styles_cost_what_their_length_does(styles: str) -> None:
    body = '<w:p><w:pPr><w:pStyle w:val="S1"/></w:pPr><w:r><w:t>x</w:t></w:r></w:p>' * 2000
    raw = bytes_of({"styles": styles, "body": body})
    start = time.perf_counter()
    read = last_word.read(raw)
    assert time.perf_counter() - start < 10
    assert last_word.validate(read) == []
    assert len(json.dumps(read)) < 2_000_000
