"""A long run of one character, or of small pieces, costs its length. Each file here once took
seconds to minutes, from work repeated for every character; it now takes well under a second.
"""

from __future__ import annotations

import time
from typing import Any

import pytest

import last_word
from tests._files import NS, docx
from tests.legacy_files import cfb, odt, word

N = 400_000
LIMIT = 4.0

ODT = (
    '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"'
    ' xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"><office:body><office:text>'
    "{}</office:text></office:body></office:document-content>"
)


def within(work: Any, *args: Any) -> Any:
    start = time.perf_counter()
    result = work(*args)
    assert time.perf_counter() - start < LIMIT
    return result


@pytest.mark.parametrize(
    ("body", "text"),
    [
        pytest.param("<text:p " + "a" * 40_000 + ">x</text:p>", "x", id="a start tag without an attribute"),
        pytest.param("<text:p>" + "a<!---->" * (2 * N) + "</text:p>", "a" * (2 * N), id="text split by comments"),
        pytest.param("<text:p>" + "a<?x?>" * (2 * N) + "</text:p>", "a" * (2 * N), id="text split by instructions"),
    ],
)
def test_an_odt_is_read_in_the_time_its_length_takes(body: str, text: str) -> None:
    data = odt("", ODT.format(body))
    assert within(last_word.read, data)["blocks"] == [{"type": "paragraph", "runs": [{"text": text}]}]


def test_a_doc_with_fields_in_fields_is_read_in_the_time_its_length_takes() -> None:
    data = cfb(word(b"\x13\x14" * 14_500 + b"a" * 29_000 + b"\r"))
    assert within(last_word.read, data)["blocks"] == [{"type": "paragraph", "runs": [{"text": "a" * 29_000}]}]


def test_a_field_with_many_separators_is_read_in_the_time_its_length_takes() -> None:
    data = cfb(word(b"\x13HYPERLINK " + b"\\l " * 9_000 + b"\x14" * 29_000 + b"a\x15\r"))
    assert within(last_word.read, data)["blocks"] == [{"type": "paragraph", "runs": [{"text": "a"}]}]


@pytest.mark.parametrize("markdown", ["[" * 100_000, "![" * 50_000], ids=["brackets", "images"])
def test_brackets_that_open_no_link_are_read_in_the_time_their_length_takes(markdown: str) -> None:
    assert within(last_word.from_markdown, markdown)["blocks"] == [{"type": "paragraph", "runs": [{"text": markdown}]}]


def test_quotes_in_quotes_end_at_half_the_depth_a_document_may_nest() -> None:
    doc = within(last_word.from_markdown, ">" * 100_000 + " deep")
    assert last_word.validate(doc) == []
    assert "'text': 'deep'" in str(doc)
    assert last_word.read(last_word.to_bytes(doc))["blocks"]


def test_the_text_of_a_field_in_a_link_has_the_link() -> None:
    data = cfb(word(b'\x13HYPERLINK "https://a.example/" \x14one \x13PAGE\x142\x15 three\x15 four\r'))
    assert last_word.read(data)["blocks"] == [
        {"type": "paragraph", "runs": [{"text": "one 2 three", "link": "https://a.example/"}, {"text": " four"}]}
    ]


def _styled(styles: str, body: str) -> bytes:
    return docx(body + "<w:sectPr/>", {"word/styles.xml": f'<?xml version="1.0" encoding="UTF-8"?><w:styles {NS}>{styles}</w:styles>'})


def _tables(n: int, part: str, first: str = "") -> bytes:
    """Table styles, each based on the one before, and a table in each; `part` names what a style sets."""
    styles = "".join(
        f'<w:style w:type="table" w:styleId="S{i}"><w:basedOn w:val="{f"S{i - 1}" if i else first}"/>'
        f'<w:tblStylePr w:type="{part.format(i)}"><w:rPr><w:b/></w:rPr></w:tblStylePr></w:style>'
        for i in range(n)
    )
    cell = "<w:tr><w:tc><w:p><w:r><w:t>x</w:t></w:r></w:p></w:tc></w:tr>"
    return _styled(styles, "".join(f'<w:tbl><w:tblPr><w:tblStyle w:val="S{i}"/></w:tblPr>{cell}</w:tbl>' for i in range(n)))


def _bordered(border: str, n: int) -> bytes:
    """Paragraphs in one style, whose top border is `border`."""
    style = f'<w:style w:type="paragraph" w:styleId="S"><w:pPr><w:pBdr><w:top {border}/></w:pBdr></w:pPr></w:style>'
    return _styled(style, '<w:p><w:pPr><w:pStyle w:val="S"/></w:pPr><w:r><w:t>x</w:t></w:r></w:p>' * n)


@pytest.mark.parametrize(
    "make",
    [
        pytest.param(lambda: _tables(1500, "firstRow"), id="table styles on table styles"),
        pytest.param(lambda: _tables(1500, "part{}"), id="a part of the table each"),
        pytest.param(lambda: _tables(1200, "firstRow", "S1199"), id="table styles in a loop"),
        pytest.param(
            lambda: _bordered(" ".join(f'w:z{i}="1"' for i in range(4000)) + ' w:val="single"', 4000), id="one border of many attributes"
        ),
        pytest.param(lambda: _bordered(f'w:val="single" w:color="{"k" * 4_000_000}"', 5000), id="one long colour"),
    ],
)
def test_a_docx_is_read_in_the_time_its_length_takes_whatever_its_styles_are(make: Any) -> None:
    data = make()
    doc = within(lambda: last_word.read(data, max_attributes=5000))
    assert doc["blocks"]
    assert last_word.validate(doc) == []
