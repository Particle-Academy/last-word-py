"""Bookmarks, internal links, live fields in body text and the table of contents (PHP 0.22.0)."""

from __future__ import annotations

from typing import Any

import pytest

import last_word
from tests._files import docx, part
from tests._model_parity import assert_files_read_alike, assert_parity


def para(*runs: Any) -> dict[str, Any]:
    return {"type": "paragraph", "runs": [{"text": r} if isinstance(r, str) else r for r in runs]}


def head(level: Any, *runs: Any) -> dict[str, Any]:
    return {**para(*runs), "type": "heading", "level": level}


def note(*runs: Any) -> dict[str, Any]:
    return {"text": "", "footnote": {"blocks": [para(*runs)]}}


TOC = {"type": "toc"}
MARK = {"text": "Results", "bookmark": "results", "bold": True}
TO = {"text": "see results", "link": "#results", "color": "#0000FF"}

DOCS: dict[str, dict[str, Any]] = {
    "report": {
        "title": "Annual",
        "meta": {"author": "Ada"},
        "blocks": [
            head(1, "Contents"),
            TOC,
            head(1, MARK),
            para("Page ", {"text": "1", "field": "{page}"}, " of ", {"text": "9", "field": "{pages}", "italic": True}),
            head(2, "Detail\tand\nmore ", note("not in the toc")),
            head(4, "Too deep"),
            head(3, "   "),
            para(TO, note("and ", TO)),
            {"type": "list", "items": [{"runs": [TO, {"text": "", "bookmark": "point"}], "children": [{"runs": [{"text": "x", "link": "#POINT"}]}]}]},
            {"type": "table", "rows": [{"header": True, "cells": [{"blocks": [head(1, "In a cell"), para({"text": "c", "bookmark": "cell"})]}]}]},
            {"type": "quote", "blocks": [head(2, "Quoted")]},
        ],
    },
    "links in bands": {
        "page": {"header": {"blocks": [para(TO), head(1, "Not listed")]}},
        "blocks": [para(MARK), TOC, head(1, "A"), {"type": "pageBreak", "page": {"footer": {"blocks": [para(TO)]}}}],
    },
    "every field": {
        "title": "T <&>",
        "meta": {"author": " spaced "},
        "blocks": [
            para({"text": "", "field": token})
            for token in ("{page}", "{pages}", "{section}", "{sectionpages}", "{author}", "{title}", "{filename}", "{date}", "{time}", "{date:d MMMM yyyy}", "{time:HH:mm}")
        ]
        + [para({"text": " kept ", "field": "{date}"}, {"text": "1", "field": "{page}"}, {"text": "1", "field": "{page}"}, "{page} is literal")],
    },
    "field, link and bookmark on one run": {"blocks": [para({"text": "3", "field": "{page}", "bookmark": "here", "link": "#HERE"}), para({"text": "s", "field": "{title}", "link": "https://example.com/"})]},
    "field on bad tokens": {"blocks": [para({"text": "t", "field": value}) for value in ("page", "{page} ", "{page}{pages}", "", None, 4, ["{page}"], "{date:a\"b}", "{Page}")]},
    "field in the wrong place": {
        "page": {"footer": {"blocks": [para({"text": "1", "field": "{page}"}, {"text": "2", "field": "nope"}, {"text": "b", "bookmark": "b"})]}},
        "blocks": [para({"text": "", "field": "{page}", "bookmark": "m", "footnote": {"blocks": [para({"text": "x", "bookmark": "n"}, {"text": "1", "field": "{page}"})]}})],
    },
    "bookmark names": {
        "blocks": [
            para({"text": "t", "bookmark": value})
            for value in ("ok", "OK", "a b", "1a", "_Toc1", "x" * 40, "y" * 41, "", None, 7, "LastWordCode_py", "caf\u00e9", "ok\n", "a-b", "ok2")
        ]
    },
    "links to nothing": {
        "blocks": [para(*({"text": "t", "link": link} for link in ("#nope", "#", "#a b", "#_Toc1", "#one", "#ONE"))), para({"text": "1", "bookmark": "One"})]
    },
    "links to nothing, many known": {"blocks": [para({"text": "t", "link": "#nope"}), *(para({"text": "t", "bookmark": f"b{i}"}) for i in range(12))]},
    "toc levels": {"blocks": [head(1, "One"), head(6, "Six"), *({**TOC, "levels": v} for v in (1, 6, 0, 9, "2", "x", 2.0, 2.5, None, True))]},
    "toc nested": {"blocks": [{"type": "quote", "blocks": [TOC]}, {"type": "table", "rows": [{"cells": [{"blocks": [TOC, para("x")]}]}]}, para(note("n"), {"text": "", "footnote": {"blocks": [TOC, para("y")]}})]},
    "too many tocs": {"blocks": [TOC] * 12 + [head(1, "H")]},
    "a toc of nothing": {"blocks": [TOC, para("x")]},
    "unknown run keys": {"blocks": [para({"text": 5, "bookmark": "five", "field": "{page}"}, {"bookmark": "gone"})]},
}


@pytest.mark.parity
def test_bookmarks_links_fields_and_toc_are_php_s_in_every_function(php_oracle) -> None:
    assert_parity(DOCS)


def t(text: str, props: str = "") -> str:
    return f'<w:r>{props}<w:t xml:space="preserve">{text}</w:t></w:r>'


def fld(kind: str) -> str:
    return f'<w:r><w:fldChar w:fldCharType="{kind}"/></w:r>'


def field(instr: str, result: str = "") -> str:
    return fld("begin") + f"<w:r><w:instrText>{instr}</w:instrText></w:r>" + fld("separate") + result + fld("end")


def p(inner: str, props: str = "") -> str:
    return f"<w:p>{props}{inner}</w:p>"


def mark(name: str, inner: str = "", number: int = 1) -> str:
    return f'<w:bookmarkStart w:id="{number}" w:name="{name}"/>{inner}<w:bookmarkEnd w:id="{number}"/>'


def link(anchor: str, inner: str) -> str:
    return f'<w:hyperlink w:anchor="{anchor}">{inner}</w:hyperlink>'


B = "<w:rPr><w:b/></w:rPr>"
H1 = '<w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
TOC_INSTR = ' TOC \\o "1-4" \\h '

FILES = {
    "a bookmark around fragments": docx(p(mark("one", t("a") + t("b"))) + p(link("ONE", t("go")))),
    "a bookmark over two formats is a point": docx(p(mark("one", t("a") + t("b", B)))),
    "bookmarks over paragraphs": docx(p('<w:bookmarkStart w:id="4" w:name="span"/>' + t("a")) + p(t("b") + '<w:bookmarkEnd w:id="4"/>')),
    "nested and hidden bookmarks": docx(p(mark("outer", t("a") + mark("_GoBack", t("b"), 2) + t("c")) + mark("in1", mark("in2", t("d"), 4), 3))),
    "twice, reserved, bad": docx(p(mark("dup", t("a")) + mark("DUP", t("b"), 2) + mark("LastWordCode_py", t("c"), 3) + mark("a-b", t("d"), 5) + mark("same id", t("e"), 1))),
    "links to hidden and absent bookmarks": docx(p(link("_Ref9", t("a")) + link("none", t("b"))) + p(mark("Real", t("c")) + link("real", t("d")))),
    "a bookmark in a cell and a quote": docx(
        '<w:tbl><w:tr><w:tc>' + p(mark("cell", t("a"))) + "</w:tc></w:tr></w:tbl>" + p(mark("quoted", t("q")), '<w:pPr><w:pStyle w:val="Quote"/></w:pPr>')
    ),
    "a complex field": docx(p(t("Page ") + field(" PAGE ", t("7", B)) + t(" on ") + field(' DATE \\@ "yyyy" ', t("2020") + t("!")))),
    "a simple field": docx(p('<w:fldSimple w:instr=" NUMPAGES ">' + t("7", B) + "</w:fldSimple>" + '<w:fldSimple w:instr=" REF x ">' + mark("kept", t("r")) + "</w:fldSimple>")),
    "two fields running": docx(p(field("PAGE", t("1")) + field("PAGE", t("1")) + field("PAGE"))),
    "a field with no result part": docx(p(t("a") + fld("begin") + "<w:r><w:instrText>PAGE</w:instrText></w:r>" + fld("end") + t("b"))),
    "an unknown field keeps its result": docx(p(t("a") + field(" REF there ", t("res")) + t("b"))),
    "a field in an instruction": docx(p(fld("begin") + "<w:r><w:instrText>IF </w:instrText></w:r>" + field("PAGE", t("5")) + "<w:r><w:instrText> = 5</w:instrText></w:r>" + fld("separate") + t("yes") + field("PAGE", t("6")) + fld("end") + t("z"))),
    "a field in a captured one": docx(p(fld("begin") + "<w:r><w:instrText>TITLE</w:instrText></w:r>" + fld("separate") + t("T") + field("PAGE", t("6")) + fld("end"))),
    "a field that runs past its paragraph": docx(p(fld("begin") + "<w:r><w:instrText>PAGE</w:instrText></w:r>" + fld("separate") + t("a")) + p(t("b") + fld("end")) + p(fld("end") + t("c"))),
    "fields nested deep": docx(p((fld("begin") + "<w:r><w:instrText>REF</w:instrText></w:r>" + fld("separate")) * 40 + t("deep") + fld("end") * 40 + t(" after"))),
    "a field all in one run": docx(p('<w:r><w:t>n</w:t><w:fldChar w:fldCharType="begin"/><w:instrText>PAGE</w:instrText><w:fldChar w:fldCharType="separate"/><w:t>3</w:t><w:fldChar w:fldCharType="end"/><w:t>m</w:t></w:r>')),
    "a toc over paragraphs": docx(
        p(t("Before ") + fld("begin") + f"<w:r><w:instrText>{TOC_INSTR}</w:instrText></w:r>" + fld("separate") + link("_Toc1", t("One") + field(" PAGEREF _Toc1 ", t("3"))))
        + p(link("_Toc2", t("Two")))
        + p(fld("end") + t(" after"))
        + p(mark("_Toc1", t("One")), H1)
    ),
    "a toc in a content control": docx("<w:sdt><w:sdtContent>" + p(t("Contents")) + p(field("TOC", t("cached"))) + "</w:sdtContent></w:sdt>" + p(t("x"))),
    "a simple toc": docx(p(t("a", B) + '<w:fldSimple w:instr=" toc \\o &quot;2-9&quot; ">' + t("cached") + "</w:fldSimple>" + t("b"), '<w:pPr><w:jc w:val="center"/></w:pPr>')),
    "a toc that never ends": docx(p(fld("begin") + "<w:r><w:instrText>TOC</w:instrText></w:r>" + fld("separate") + t("a")) + p(t("b"))),
    "a toc in a cell": docx("<w:tbl><w:tr><w:tc>" + p(field("TOC", t("cached"))) + "</w:tc></w:tr></w:tbl>"),
    "eleven tocs": docx(p(field("TOC", t("cached"))) * 11),
    "TOCS is not a toc": docx(p(field(" TOCS ", t("cached")) + field(" TOC \\o &quot;1-0&quot;", t("x")))),
    "a toc across a table": docx(
        p(fld("begin") + "<w:r><w:instrText>TOC</w:instrText></w:r>" + fld("separate"))
        + "<w:tbl><w:tr><w:tc>" + p(t("in the toc")) + "</w:tc></w:tr></w:tbl>" + p(fld("end")) + p(t("x"))
    ),
}


@pytest.mark.parity
def test_other_producers_fields_and_bookmarks_read_as_php_reads_them(php_oracle) -> None:
    assert_files_read_alike(FILES)


def test_links_to_nothing_are_dropped_and_counted_from_every_format() -> None:
    rtf = rb'{\rtf1 {\field{\*\fldinst HYPERLINK \\l "there"}{\fldrslt go}}}'
    for raw in (docx(p(link("there", t("go")))), rtf):
        doc = last_word.read(raw)
        assert "link" not in doc["blocks"][0]["runs"][0]
        assert last_word.validate(doc) == []
        assert last_word.to_bytes(doc)
    assert last_word.read(docx(p(link("there", t("go")))))["unrepresented"] == [{"where": "/blocks", "kind": "link", "count": 1}]


def test_a_report_round_trips_and_the_second_write_is_the_first() -> None:
    raw = last_word.to_bytes(DOCS["report"])
    read = last_word.read(raw)
    assert read["blocks"][1] == TOC
    assert read["blocks"][2]["runs"] == [MARK]
    assert "unrepresented" not in read
    assert last_word.to_bytes(read) == raw


def test_a_toc_asks_word_to_fill_it_in() -> None:
    raw = last_word.to_bytes({"blocks": [{**TOC, "levels": 2}, head(1, "A")]})
    assert '<w:updateFields w:val="true"/>' in part(raw, "word/settings.xml")
    assert ' TOC \\o "1-2" \\h \\z \\u ' in part(raw, "word/document.xml")


def test_an_unknown_bookmark_is_refused_with_a_code() -> None:
    (error,) = last_word.validate({"blocks": [para({"text": "x", "link": "#nope"})]})
    assert error["code"] == "bookmark_unknown" and error["path"] == "blocks[0].runs[0].link"


def test_a_long_run_of_spaces_in_a_toc_instruction_is_quick() -> None:
    doc = last_word.read(docx(p(field("TOC \\o" + " " * 200_000 + "x", t("cached")))))
    assert doc["blocks"] == [TOC]


def test_thousands_of_bookmarks_in_a_paragraph_read_in_step() -> None:
    marks = "".join(f'<w:bookmarkStart w:id="{i}" w:name="b{i}"/>' for i in range(9000))
    ends = "".join(f'<w:bookmarkEnd w:id="{i}"/>' for i in range(9000))
    doc = last_word.read(docx(p(marks + t("x") + ends)))
    assert sum("bookmark" in run for run in doc["blocks"][0]["runs"]) == 9000
