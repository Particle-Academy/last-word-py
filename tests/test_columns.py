"""Text columns, column breaks and continuous section breaks (PHP 0.22.0)."""

from __future__ import annotations

import re
from typing import Any

import pytest

import last_word
from last_word import Schema
from tests._files import docx, part
from tests._model_parity import assert_files_read_alike, assert_parity


def para(text: str, **extra: Any) -> dict[str, Any]:
    return {"type": "paragraph", "runs": [{"text": text}], **extra}


def brk(**page: Any) -> dict[str, Any]:
    return {"type": "pageBreak", "page": page}


CB = {"type": "columnBreak"}
TABLE = {"type": "table", "rows": [{"cells": [{"blocks": [para("a")]}, {"blocks": [para("b")]}]}]}
CHART = {"type": "chart", "option": {"xAxis": {"type": "category", "data": ["Q1"]}, "yAxis": {"type": "value"}, "series": [{"type": "bar", "data": [1]}]}}


def cols(columns: Any, *blocks: dict[str, Any], **page: Any) -> dict[str, Any]:
    return {"page": {**page, "columns": columns}, "blocks": list(blocks) or [para("x")]}


NEWSLETTER = {
    "blocks": [
        {"type": "heading", "level": 1, "runs": [{"text": "Masthead"}]},
        brk(start="continuous", columns={"count": 3, "space": 12, "separator": True}),
        para("one"),
        CB,
        para("two"),
        TABLE,
        CHART,
        brk(start="continuous", columns={"count": 1}),
        para("foot"),
        brk(start="nextPage", orientation="landscape", columns={"count": 2}),
        TABLE,
    ]
}

DOCS: dict[str, dict[str, Any]] = {
    "newsletter": NEWSLETTER,
    "two equal": cols({"count": 2}, para("a"), CB, TABLE, CHART),
    "no gap, a separator": cols({"count": 4, "space": 0, "separator": True}),
    "a main column and a sidebar": cols({"count": 2, "widths": [312, 138], "space": 18}, TABLE),
    "three widths, two gaps": cols({"count": 3, "widths": [100, 150.5, 120], "spaces": [10, 20.25]}),
    "one column is nothing": cols({"count": 1}),
    "columns and a header": cols({"count": 2}, header={"left": "l", "right": "{page}"}, background="#ffffee", border={"inset": 20}),
    "carried onto a page they fit": cols({"count": 2}, para("a"), brk(size="a4"), CB, para("b")),
    "carried onto a page they do not": {
        "page": {"orientation": "landscape", "columns": {"count": 2, "widths": [300, 300]}},
        "blocks": [para("a"), brk(orientation="portrait"), para("b"), brk(), CB, para("c")],
    },
    "an empty last stretch": cols({"count": 2}, para("a"), brk(start="continuous")),
    "columns that are no object": {"page": {"columns": 2}, "blocks": [brk(columns=[]), brk(columns=[2]), brk(columns=None), brk(columns={})]},
    "unknown keys": cols({"count": 2, "cols": 1, "gap": 2}),
    "one unknown key": cols({"count": 2, "gap": 2}),
    "counts": {"page": {"columns": {"count": 0}}, "blocks": [brk(columns={"count": c}) for c in ("3", 2.0, 2.5, True, 46, 45, -1, None, " 4 ", 10**20)]},
    "one column with other keys": cols({"count": 1, "space": 4}),
    "bad gaps": cols({"count": 2, "space": -4, "separator": "yes"}, brk(columns={"count": 2, "space": "4", "separator": 0}), brk(columns={"count": 2, "spaces": [4]})),
    "space and spaces": cols({"count": 2, "widths": [100, 100], "space": 3, "spaces": [4]}),
    "wrong lists": cols({"count": 3, "widths": [100, 100], "spaces": [1]}, brk(columns={"count": 2, "widths": "x"}), brk(columns={"count": 3, "widths": [100, 9, 8], "spaces": [1, "x"]})),
    "too wide": cols({"count": 2, "widths": [400, 400]}, para("a"), CB, brk(columns={"count": 30, "space": 36}), CB, brk(columns={"count": 45, "separator": True}, margins={"left": 300, "right": 290}), CB),
    "gaps no twip can hold": cols({"count": 2, "space": 1e300}),
    "wider by one twip": cols({"count": 2, "widths": [234, 234.05], "space": 0}),
    "key order is kept by repair": cols({"separator": True, "space": -1, "count": "2"}),
    "a column break out of place": {"blocks": [CB, {"type": "quote", "blocks": [CB]}, {"type": "table", "rows": [{"cells": [{"blocks": [CB]}]}]}]},
    "a column break in a footnote and a header": {
        "page": {"header": {"blocks": [CB, para("h")]}, "columns": {"count": 2}},
        "blocks": [{"type": "paragraph", "runs": [{"text": "", "footnote": {"blocks": [CB, para("n")]}}]}],
    },
    "starts": {"page": {"start": "continuous"}, "blocks": [brk(start="oddPage"), brk(start=3), brk(start="continuous", margins={"left": 10}, background="#ffffff"), brk(start="continuous", other=1)]},
    "near misses": {"blocks": [{"type": "pageBreak", "columns": {"count": 2}, "start": "continuous"}, CB, para("x")]},
    "nested near miss": {"blocks": [{"type": "quote", "blocks": [{"type": "pageBreak", "page": {"columns": {"count": 2}}}]}]},
    "start is never inherited": {"blocks": [para("a"), brk(start="continuous", columns={"count": 2}), para("b"), brk(), para("c")]},
}


@pytest.mark.parity
def test_columns_are_php_s_in_every_function(php_oracle) -> None:
    assert_parity(DOCS)


# ─── Files another producer wrote ────────────────────────────────────────

_P = "<w:p><w:r><w:t>%s</w:t></w:r></w:p>"
_BR = '<w:r><w:br w:type="column"/></w:r>'


def _sect(cols: str = "", more: str = "", size: str = '<w:pgSz w:w="12240" w:h="15840"/>') -> str:
    return f'<w:sectPr>{more}{size}<w:pgMar w:left="1440" w:right="1440"/>{cols}</w:sectPr>'


def _ends(sect: str) -> str:
    return f"<w:p><w:pPr>{sect}</w:pPr></w:p>"


def _cols(cols: str) -> bytes:
    return docx(_P % "a" + _ends(_sect(cols)) + _P % "b" + _sect(cols))


_COL = '<w:col w:w="%s" w:space="%s"/>'
_TWO = '<w:cols w:num="2"/>'
_CONT = '<w:type w:val="continuous"/>'

FILES: dict[str, bytes] = {
    "equal": _cols('<w:cols w:num="3" w:space="240" w:sep="1"/>'),
    "word's unequal, with no num": _cols('<w:cols w:equalWidth="0">' + _COL % (6000, 360) + '<w:col w:w="3000"/></w:cols>'),
    "unequal gaps": _cols('<w:cols w:num="3" w:equalWidth="false">' + _COL % (2000, 100) + _COL % (3000, 205) + _COL % (2000, 0) + "</w:cols>"),
    "equalWidth is on": _cols('<w:cols w:num="2" w:equalWidth="1">' + _COL % (6000, 360) * 2 + "</w:cols>"),
    "fewer col than num": _cols('<w:cols w:num="3">' + _COL % (2000, 100) + "</w:cols>"),
    "a col too narrow": _cols('<w:cols w:num="2">' + _COL % (100, 100) + _COL % (2000, 0) + "</w:cols>"),
    "a col with no width": _cols('<w:cols w:num="2"><w:col/>' + _COL % (2000, 0) + "</w:cols>"),
    "too many": _cols('<w:cols w:num="100"/>'),
    "num is hostile": _cols('<w:cols w:num="99999999999999999999" w:space="-5"/>'),
    "num is negative": _cols('<w:cols w:num="-4"/>'),
    "num is text": _cols('<w:cols w:num="two"/>'),
    "num has leading zeros": _cols('<w:cols w:num="0002" w:space="x"/>'),
    "a flood of col": _cols('<w:cols w:equalWidth="0">' + _COL % (400, 1) * 200 + "</w:cols>"),
    "wider than the page": _cols('<w:cols w:equalWidth="0">' + _COL % (9000, 700) + _COL % (9000, 0) + "</w:cols>"),
    "one column with a gap": _cols('<w:cols w:num="1" w:space="720"/>'),
    "a break in one column stays a newline": docx(f"<w:p><w:r><w:t>a</w:t></w:r>{_BR}<w:r><w:t>b</w:t></w:r></w:p>" + _sect()),
    "a break splits a paragraph": docx(
        f'<w:p><w:pPr><w:pStyle w:val="Heading2"/><w:jc w:val="center"/><w:keepNext/></w:pPr>{_BR}<w:r><w:t>a</w:t><w:br w:type="column"/><w:t>b</w:t></w:r>{_BR}{_BR}</w:p>'
        + _sect(_TWO)
    ),
    "a break in a list, a table and a quote": docx(
        f'<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr><w:r><w:t>i</w:t></w:r>{_BR}<w:r><w:t>j</w:t></w:r></w:p>'
        f"<w:tbl><w:tr><w:tc><w:p>{_BR}<w:r><w:t>c</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
        f'<w:p><w:pPr><w:pStyle w:val="Quote"/></w:pPr><w:r><w:t>q</w:t></w:r>{_BR}</w:p>'
        f'<w:p><w:pPr><w:pStyle w:val="CodeBlock"/></w:pPr><w:r><w:t>x</w:t></w:r>{_BR}<w:r><w:t>y</w:t></w:r></w:p>' + _sect(_TWO)
    ),
    "a column and a page break together": docx(f'<w:p><w:r><w:t>a</w:t></w:r>{_BR}<w:r><w:br w:type="page"/></w:r></w:p>' + _P % "b" + _sect(_TWO)),
    "continuous sections": docx(
        _P % "head" + _ends(_sect()) + _P % "a" + _ends(_sect(_TWO, _CONT)) + _P % "b" + _ends(_sect("", _CONT)) + _P % "c" + _sect("", _CONT)
    ),
    "a continuous section that changes more": docx(
        _P % "a" + _ends(_sect(_TWO)) + _P % "b" + '<w:sectPr><w:type w:val="continuous"/><w:pgSz w:w="12240" w:h="15840"/><w:pgMar w:left="720" w:right="1440"/></w:sectPr>'
    ),
    "continuous onto other paper": docx(_P % "a" + _ends(_sect(_TWO)) + _P % "b" + _sect(_TWO, _CONT, '<w:pgSz w:w="15840" w:h="12240" w:orient="landscape"/>')),
    "an odd page in columns": docx(_P % "a" + _ends(_sect(_TWO)) + _P % "b" + _sect(_TWO, '<w:type w:val="oddPage"/>')),
    "a table takes the narrowest column": docx(
        '<w:tbl><w:tblGrid><w:gridCol w:w="1500"/><w:gridCol w:w="1500"/></w:tblGrid><w:tr><w:tc><w:p/></w:tc><w:tc><w:p/></w:tc></w:tr></w:tbl>'
        + _sect('<w:cols w:equalWidth="0">' + _COL % (6000, 360) + '<w:col w:w="3000"/></w:cols>')
    ),
}


@pytest.mark.parity
def test_other_producers_columns_read_as_php_reads_them(php_oracle) -> None:
    assert_files_read_alike(FILES)


def test_columns_round_trip_and_the_second_write_is_the_first() -> None:
    raw = last_word.to_bytes(NEWSLETTER)
    read = last_word.read(raw)
    assert read["blocks"][1] == NEWSLETTER["blocks"][1] and read["blocks"][3] == CB
    assert "unrepresented" not in read
    assert last_word.to_bytes(read) == raw


def test_each_section_carries_its_columns_and_a_continuous_type() -> None:
    sections = re.findall(r"<w:sectPr>.*?</w:sectPr>", part(last_word.to_bytes(NEWSLETTER), "word/document.xml"))
    assert '<w:cols w:num="3" w:sep="1" w:space="240"/>' in sections[1]
    assert ['<w:type w:val="continuous"/>' in s for s in sections] == [False, True, True, False]


def test_refusals_carry_their_codes() -> None:
    def codes(doc: dict[str, Any]) -> list[str]:
        return [e["code"] for e in last_word.validate(doc) if "code" in e]

    assert codes(cols({"count": 46})) == ["columns_count_exceeded"]
    assert codes(cols({"count": 2, "widths": [400, 400]})) == ["columns_too_wide"]
    assert codes({"blocks": [CB]}) == ["column_break_outside_columns"]
    assert codes({"blocks": [{"type": "quote", "blocks": [CB]}]}) == ["column_break_nested"]
    assert codes({"blocks": [brk(start="continuous", margins={"left": 9})]}) == ["section_continuous_invalid"]


def test_column_helpers_measure_as_the_writer_does() -> None:
    assert Schema.column_geometry({"count": 2}, 468.0) == {"widths": [216.0, 216.0], "spaces": [36.0]}
    assert Schema.column_text_twips({"count": 2, "widths": [312, 138], "space": 18}, 9360) == 2760
    assert Schema.fit_columns({"count": 45, "separator": True}, 700) == {"count": 1}
