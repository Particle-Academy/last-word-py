"""Files no writer means to make, and ordinary ones with something the model has no place
for. One rule for all of them: what `read()` returns validates, and writes, in time and
memory proportional to what the file holds.
"""

from __future__ import annotations

import base64
import copy
import json
import math
import random
import re
import time
import tracemalloc
import zipfile
import io
from typing import Any, Callable

import pytest

import last_word
from last_word.schema import comments as comment_rules
from last_word.schema import nesting
from tests._files import NS, docx, part, with_parts

KEEP = {"preserve_tracked_changes": True}
BY = 'w:id="9" w:author="Ann"'
PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"

Doc = dict[str, Any]


def r(inner: str, props: str = "") -> str:
    return f"<w:r>{f'<w:rPr>{props}</w:rPr>' if props else ''}{inner}</w:r>"


def t(text: str, props: str = "") -> str:
    return r(f'<w:t xml:space="preserve">{text}</w:t>', props)


def gone(text: str) -> str:
    return f"<w:del {BY}>{r(f'<w:delText>{text}</w:delText>')}</w:del>"


def p(inner: str = "", props: str = "") -> str:
    return f"<w:p>{f'<w:pPr>{props}</w:pPr>' if props else ''}{inner}</w:p>"


def words(text: str) -> str:
    return p(t(text))


def fld(kind: str) -> str:
    return f'<w:fldChar w:fldCharType="{kind}"/>'


def field(instr: str, shown: str) -> str:
    return r(fld("begin")) + r(f"<w:instrText> {instr} </w:instrText>") + r(fld("separate")) + shown + r(fld("end"))


def mark(kind: str) -> str:
    return f"<w:rPr><w:{kind} {BY}/></w:rPr>"


def with_rels(raw: bytes, *rels: tuple[str, str, str]) -> bytes:
    more = "".join(f'<Relationship Id="{i}" Type="{REL}{kind}" Target="{target}"/>' for i, kind, target in rels)
    return with_parts(raw, {"word/_rels/document.xml.rels": lambda old: old.replace("</Relationships>", more + "</Relationships>")})


def commented(body: str, ids: tuple[int, ...] = (1,)) -> bytes:
    notes = "".join(f'<w:comment w:id="{i}" w:author="Ann">{words(f"note {i}")}</w:comment>' for i in ids)
    return with_rels(docx(body, {"word/comments.xml": f"<w:comments {NS}>{notes}</w:comments>"}), ("rIdC", "comments", "comments.xml"))


def noted(body: str, *notes: str) -> bytes:
    """Footnotes 2, 3 ... with these blocks."""
    inner = "".join(f'<w:footnote w:id="{i}">{blocks}</w:footnote>' for i, blocks in enumerate(notes, 2))
    return with_rels(docx(body, {"word/footnotes.xml": f"<w:footnotes {NS}>{inner}</w:footnotes>"}), ("rIdF", "footnotes", "footnotes.xml"))


def ref(note: int = 2) -> str:
    return r(f'<w:footnoteReference w:id="{note}"/>')


def start(i: int = 1) -> str:
    return f'<w:commentRangeStart w:id="{i}"/>'


def point(i: int = 1) -> str:
    return r(f'<w:commentReference w:id="{i}"/>')


def end(i: int = 1) -> str:
    return f'<w:commentRangeEnd w:id="{i}"/>{point(i)}'


def bookmark(name: str, inner: str = "", i: int = 5) -> str:
    return f'<w:bookmarkStart w:id="{i}" w:name="{name}"/>{inner}<w:bookmarkEnd w:id="{i}"/>'


def picture(extent: str = 'cx="95250" cy="95250"') -> str:
    return r(f'<w:drawing><wp:inline><wp:extent {extent}/><a:graphic><a:graphicData><a:blip r:embed="rIdP"/></a:graphicData></a:graphic></wp:inline></w:drawing>')


def drawn(body: str) -> bytes:
    png = base64.b64decode(PNG.partition(",")[2])
    return with_rels(docx(body, {"word/media/p.png": png}), ("rIdP", "image", "media/p.png"))


def quote(inner: str) -> str:
    return f'<w:sdt><w:sdtPr><w:tag w:val="lastword:quote"/></w:sdtPr><w:sdtContent>{inner}</w:sdtContent></w:sdt>'


def table(inner: str, tbl: str = "", tc: str = "") -> str:
    return f"<w:tbl>{tbl}<w:tr><w:tc>{tc}{inner}</w:tc></w:tr></w:tbl>"


def nested(around: Callable[[str], str], depth: int, inner: str) -> str:
    for _ in range(depth):
        inner = around(inner)
    return inner


def sound(raw: bytes, about: str = "") -> Doc:
    """Both reads of a file, each valid and writable; the preserving one is returned."""
    doc: Doc = {}
    for options in ({}, KEEP):
        doc = last_word.read(raw, **options)
        assert last_word.validate(doc) == [], about
        last_word.to_bytes(doc)
        json.dumps(doc, allow_nan=False)
    return doc


def texts(doc: Doc) -> list[Any]:
    return [[(run["text"], run.get("comments")) for run in block["runs"]] for block in doc["blocks"] if "runs" in block]


# ---------------- comments ----------------


def test_a_comment_covers_a_bookmark_and_another_comments_point() -> None:
    inner = t("one ") + bookmark("here", t("two ") + t("three", "<w:b/>")) + t(" four")
    doc = sound(commented(p(start() + inner + end())))
    assert texts(doc) == [[(text, ["c1"]) for text in ("one ", "", "two ", "three", " four")]]
    assert "unrepresented" not in doc
    assert last_word.read(last_word.to_bytes(doc)) == doc

    doc = sound(commented(p(start() + t("one ") + point(2) + t("two") + end()), (1, 2)))
    assert texts(doc) == [[("one ", ["c1"]), ("", ["c1", "c2"]), ("two", ["c1"])]]
    assert last_word.read(last_word.to_bytes(doc)) == doc


@pytest.mark.parametrize("before", ["1 ", ""])
def test_a_simple_field_carries_the_comments_of_every_run_in_it(before: str) -> None:
    doc = sound(commented(p(f'<w:fldSimple w:instr=" DATE ">{t(before)}{start()}{t("May")}{end()}</w:fldSimple>')))
    assert doc["blocks"][0]["runs"] == [{"text": before + "May", "comments": ["c1"], "field": "{date}"}]


@pytest.mark.parametrize(
    "body",
    [
        p(start() + t("code") + end(), '<w:pStyle w:val="CodeBlock"/>'),
        p(start() + t("A title") + end(), '<w:pStyle w:val="Title"/>'),
        p(start() + r('<w:br w:type="page"/>') + end()),
        p(start() + picture() + end()),
    ],
    ids=["code", "title", "page break", "image"],
)
def test_a_comment_nothing_in_the_model_can_carry_is_dropped_and_counted(body: str) -> None:
    raw = with_parts(commented(body + words("after")), {"word/media/p.png": base64.b64decode(PNG.partition(",")[2])})
    doc = sound(with_rels(raw, ("rIdP", "image", "media/p.png")))
    assert "comments" not in doc
    assert '"comments"' not in json.dumps(doc["blocks"])
    assert doc["unrepresented"] == [{"where": "/comments", "kind": "comment", "count": 1}]


def test_the_comment_that_would_be_one_too_many_on_a_run_is_dropped() -> None:
    ids = tuple(range(1, 34))
    body = "".join(map(start, ids[:32])) + t("a") + point(33) + t("b") + "".join(map(end, ids[:32]))
    doc = sound(commented(p(body), ids))
    assert len(doc["comments"]) == 32
    assert doc["unrepresented"] == [{"where": "/comments", "kind": "comment", "count": 1}]


def test_a_paragraph_inside_another_in_a_comment_is_one_line_of_its_own() -> None:
    comments = f'<w:comment w:id="1" w:author="A"><w:p>{t("out")}{words("in")}{t("er")}</w:p></w:comment>'
    raw = with_parts(commented(p(t("x") + point())), {"word/comments.xml": f"<w:comments {NS}>{comments}</w:comments>"})
    assert last_word.read(raw)["comments"][0]["text"] == "outer\nin"


def test_the_names_of_a_comment_are_escaped() -> None:
    name = 'A"/><w:p>&'
    doc = {"comments": [{"id": "c1", "author": name, "initials": name, "text": name}], "blocks": [{"type": "paragraph", "runs": [{"text": "x", "comments": ["c1"]}]}]}
    raw = last_word.to_bytes(doc)
    xml = part(raw, "word/comments.xml")
    assert 'w:author="A&quot;/&gt;&lt;w:p&gt;&amp;"' in xml and 'w:initials="A&quot;/&gt;&lt;w:p&gt;&amp;"' in xml
    assert last_word.read(raw)["comments"] == doc["comments"]


# ---------------- tracked changes ----------------

NUMBERED = '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>'


@pytest.mark.parametrize(
    "body",
    [
        p(bookmark("here"), mark("ins")),
        p("", NUMBERED + mark("ins")),
        p(f"{t('x')}<w:ins {BY}>{field('PAGE', '')}</w:ins>"),
        p(f'{t("x")}<w:ins {BY}><w:fldSimple w:instr=" PAGE "/></w:ins>'),
    ],
    ids=["a bookmark alone", "an empty list item", "an empty field", "an empty simple field"],
)
def test_a_change_with_nothing_to_be_about_is_accepted_and_counted(body: str) -> None:
    doc = sound(docx(words("a") + body + words("z")))
    assert '"revision"' not in json.dumps(doc["blocks"])
    assert doc["unrepresented"] == [{"where": "/blocks", "kind": "tracked-change", "count": 1}]


@pytest.mark.parametrize("kind", ["del", "moveFrom"])
def test_the_default_read_joins_a_paragraph_whose_mark_is_gone_and_invents_no_change(kind: str) -> None:
    doc = last_word.read(docx(p(t("one "), mark(kind)) + words("two")))
    assert doc["blocks"] == [{"type": "paragraph", "runs": [{"text": "one two"}]}]
    doc = last_word.read(docx(p(bookmark("here"), mark(kind)) + words("next")))
    assert doc["blocks"] == [{"type": "paragraph", "runs": [{"text": "", "bookmark": "here"}, {"text": "next"}]}]


def shown(blocks: list[Any]) -> list[str]:
    """Each paragraph's text, a heading as `#text`, any other block by its type."""
    return [("#" if b["type"] == "heading" else "") + "".join(run["text"] for run in b["runs"]) if "runs" in b else b["type"] for b in blocks]


@pytest.mark.parametrize(
    ("empty", "expected"),
    [
        ("<w:p/>", ["one", "two"]),
        ("<w:p/><w:p/>", ["one", "two"]),
        (p("", mark("del")), ["onetwo"]),
        (p("", mark("del")) + "<w:p/>", ["one", "two"]),
        (p(gone("x")), ["one", "two"]),
        (p("", '<w:pStyle w:val="Heading2"/>'), ["#one", "two"]),
    ],
)
def test_a_deleted_mark_joins_the_empty_paragraph_after_it_not_the_one_past_it(empty: str, expected: list[str]) -> None:
    pair = p(t("one"), mark("del")) + empty + words("two")
    doc = last_word.read(docx(pair))
    assert shown(doc["blocks"]) == expected
    assert "lastword" not in json.dumps(doc)
    sound(docx(pair))
    assert shown(last_word.read(docx(table(pair)))["blocks"][0]["rows"][0]["cells"][0]["blocks"]) == expected
    assert shown(last_word.read(docx(quote(pair)))["blocks"][0]["blocks"]) == expected
    assert shown(last_word.read(noted(p(t("x") + ref()), pair))["blocks"][0]["runs"][1]["footnote"]["blocks"]) == expected


def test_a_deleted_mark_on_a_list_item_joins_the_empty_paragraph_after_the_list() -> None:
    one = p(t("a"), NUMBERED) + p(t("one"), NUMBERED + mark("del"))
    blocks = last_word.read(docx(one + "<w:p/>" + words("two")))["blocks"]
    assert blocks[0]["items"] == [{"runs": [{"text": "a"}]}] and shown(blocks[1:]) == ["one", "two"]
    # Nothing joined it: the empty paragraph is read as nothing, as anywhere else.
    assert shown(last_word.read(docx(p("", NUMBERED + mark("del")) + "<w:p/>" + words("two")))["blocks"]) == ["two"]
    for options in ({}, KEEP):
        assert shown(last_word.read(docx("<w:p/>" + words("one") + "<w:p/>" + words("two")), **options)["blocks"]) == ["one", "two"]


def test_the_empty_paragraph_after_a_deleted_mark_is_kept_with_the_change() -> None:
    doc = last_word.read(docx(p(t("one"), mark("del")) + "<w:p/><w:p/>" + words("two")), **KEEP)
    assert shown(doc["blocks"]) == ["one", "", "two"] and doc["blocks"][1] == {"type": "paragraph", "runs": []}
    assert last_word.validate(doc) == [] and last_word.to_markdown(doc) == "one\n\ntwo\n"
    raw = last_word.to_bytes(doc)
    assert last_word.read(raw, **KEEP) == doc
    assert shown(last_word.read(raw)["blocks"]) == ["one", "two"]


@pytest.mark.parametrize(
    "inner",
    [f'<w:fldSimple w:instr=" AUTHOR ">{t("Ann")}{gone("GONE")}</w:fldSimple>', field("AUTHOR", gone("GONE") + t("Ann"))],
    ids=["simple", "complex"],
)
def test_a_fields_deleted_text_never_reads_as_live(inner: str) -> None:
    doc = sound(docx(p(inner)))
    assert doc["blocks"][0]["runs"] == [{"text": "Ann", "field": "{author}"}]
    assert doc["unrepresented"] == [{"where": "/blocks", "kind": "tracked-change", "count": 1}]


def test_an_empty_item_or_quote_whose_mark_is_deleted_is_accepted_away() -> None:
    for props in (NUMBERED, '<w:pStyle w:val="Quote"/>'):
        doc = sound(docx(words("a") + p("", props + mark("del"))))
        assert doc["blocks"] == [{"type": "paragraph", "runs": [{"text": "a"}]}]
        assert doc["unrepresented"] == [{"where": "/blocks", "kind": "tracked-change", "count": 1}]


def test_the_second_mark_of_a_footnote_holds_it_accepted_and_the_changes_are_counted() -> None:
    raw = noted(p(t("x") + ref() + t("y") + ref()), p(t("kept") + gone("gone")))
    doc = sound(raw)
    first, second = (run["footnote"]["blocks"][0]["runs"] for run in doc["blocks"][0]["runs"] if "footnote" in run)
    assert [run["text"] for run in first] == ["kept", "gone"] and second == [{"text": "kept"}]
    assert doc["unrepresented"] == [{"where": "/blocks", "kind": "tracked-change", "count": 1}]


def test_a_field_whose_whole_result_is_another_field_is_that_field() -> None:
    doc = sound(docx(p(f'<w:fldSimple w:instr=" DATE ">{field("PAGE", t("3"))}</w:fldSimple>')))
    assert doc["blocks"][0]["runs"] == [{"text": "3", "field": "{page}"}]


def test_text_inserted_then_moved_away_is_inserted_then_deleted() -> None:
    away = f'<w:moveFromRangeStart w:id="1" w:name="m" w:author="Ann"/><w:ins {BY}><w:moveFrom {BY}>{t("x")}</w:moveFrom></w:ins><w:moveFromRangeEnd w:id="1"/>'
    here = f'<w:moveToRangeStart w:id="2" w:name="m" w:author="Ann"/><w:moveTo {BY}>{t("x")}</w:moveTo><w:moveToRangeEnd w:id="2"/>'
    doc = sound(docx(p(away) + p(here)))
    assert [list(block["runs"][0]["revision"]) for block in doc["blocks"]] == [["insert", "delete"], ["insert"]]


def test_a_deletion_is_accepted_however_deep_it_is() -> None:
    inner = p(t("kept") + gone("secret"), mark("del")) + words("next")
    for around, depth in ((table, 79), (quote, 119)):
        raw = docx(nested(around, depth, inner + (p() if around is table else "")))
        assert "revision" not in json.dumps(last_word.read(raw)) and "keptnext" in json.dumps(last_word.read(raw))
        kept = sound(raw)
        assert '"id": "r1"' in json.dumps(kept)
        shown = last_word.to_markdown(kept)
        assert "secret" not in shown and ("keptnext" in shown or around is table)  # a cell shows no table


def test_a_model_nested_deeper_than_any_file_shows_no_text_that_may_be_deleted() -> None:
    blocks: list[Any] = [{"type": "paragraph", "runs": [{"text": "secret", "revision": {"delete": {"id": "a", "author": "Ann"}}}]}]
    for _ in range(400):
        blocks = [{"type": "quote", "blocks": blocks}]
    shown = last_word.to_markdown({"blocks": [*blocks, {"type": "paragraph", "runs": [{"text": "live"}]}]})
    assert "live" in shown and "secret" not in shown


# ---------------- borders and other markup from a file ----------------

LIVE = "x&quot;/&gt;&lt;/w:pBdr&gt;&lt;w:r&gt;&lt;w:instrText&gt;INCLUDETEXT&lt;/w:instrText&gt;&lt;/w:r&gt;"


def test_a_border_keeps_its_edge_and_loses_a_style_the_model_does_not_have() -> None:
    def edge(style: str) -> str:
        return f'<w:pBdr><w:top w:val="{style}" w:sz="24"/></w:pBdr>'

    now = sound(docx(p(t("x"), edge("thickThinSmallGap"))))
    assert now["blocks"][0]["borders"] == {"top": {"width": 3}}
    assert now["unrepresented"] == [{"where": "/blocks", "kind": "format-approximated", "count": 1}]

    before = sound(docx(p(t("x"), f'<w:jc w:val="center"/><w:pPrChange {BY}><w:pPr>{edge(LIVE)}</w:pPr></w:pPrChange>')))
    assert before["blocks"][0]["revision"]["format"]["from"] == {"borders": {"top": {"width": 3}}}
    assert before["unrepresented"] == [{"where": "/blocks", "kind": "tracked-change", "count": 1}]
    assert "INCLUDETEXT" not in part(last_word.to_bytes(before), "word/document.xml")


BAD_BORDERS: list[Any] = [
    [], 5, {"top": 5}, {"top": {"style": 'x"/><w:p/>'}}, {"left": {"style": "wave"}}, {"top": {"width": 0}},
    {"top": {"width": "2"}}, {"top": {"color": "red"}}, {"top": {"color": "#112233\n"}}, {"top": {"width": math.inf}},
]


@pytest.mark.parametrize("borders", BAD_BORDERS, ids=map(repr, BAD_BORDERS))
def test_a_changes_old_borders_are_held_to_the_rules_of_any_border(borders: Any) -> None:
    def doc(value: Any) -> Doc:
        change = {"format": {"id": "a", "author": "Ann", "from": {"borders": value}}}
        return {"blocks": [{"type": "paragraph", "runs": [{"text": "x"}], "revision": change}]}

    assert [e["code"] for e in last_word.validate(doc(borders))] == ["revision_from_invalid"]
    with pytest.raises(last_word.SchemaException):
        last_word.to_bytes(doc(borders))
    repaired = last_word.validate_and_repair(doc(borders))
    assert repaired["ok"] and repaired["schema"]["blocks"][0]["revision"]["format"]["from"] == {}
    good = {"top": {"style": "double", "width": 1.5, "color": "#112233"}}
    assert last_word.validate(doc(good)) == []


def test_the_writer_writes_only_the_border_styles_there_are() -> None:
    from last_word.writer.docx_writer import _border_edge_xml

    assert _border_edge_xml("top", {"style": 'x"/><w:p/>'}) == '<w:top w:val="single" w:sz="4" w:space="0" w:color="auto"/>'


@pytest.mark.parametrize("kind", ["png/../../x", 'png"/><Default Extension="bin', "svg+xml", "jpeg.", "PNG"])
def test_the_type_in_a_data_url_never_reaches_the_package(kind: str) -> None:
    src = PNG.replace("image/png", "image/" + kind)
    doc = {"blocks": [{"type": "image", "src": src}]}
    assert last_word.validate(doc) != []
    with pytest.raises(last_word.SchemaException):
        last_word.to_bytes(doc)


def test_a_footnote_mark_stands_after_all_of_its_paragraphs_properties() -> None:
    change = {"format": {"id": "a", "author": "Ann", "from": {"align": "right"}}}
    note = {"blocks": [{"type": "paragraph", "align": "center", "runs": [{"text": "n"}], "revision": change}]}
    raw = last_word.to_bytes({"blocks": [{"type": "paragraph", "runs": [{"text": "a"}, {"text": "", "footnote": note}]}]})
    assert re.search(r"</w:pPrChange></w:pPr><w:r><w:rPr><w:rStyle", part(raw, "word/footnotes.xml"))
    assert last_word.read(raw, **KEEP)["blocks"][0]["runs"][1]["footnote"]["blocks"][0]["align"] == "center"


# ---------------- values the model does not take ----------------


def test_each_formatting_value_left_out_is_counted() -> None:
    tbl = (
        '<w:tblPr><w:tblW w:w="9000" w:type="pct"/><w:tblBorders><w:insideH w:val="wave" w:sz="0" w:color="red"/></w:tblBorders></w:tblPr>'
        '<w:tblGrid><w:gridCol w:w="-5"/><w:gridCol w:w="50"/></w:tblGrid>'
    )
    tc = '<w:tcPr><w:tcBorders><w:top w:val="wave"/></w:tcBorders><w:shd w:fill="none"/></w:tcPr>'
    body = (
        p(t("x", '<w:color w:val="red"/><w:sz w:val="0"/><w:shd w:fill="zz"/>'), '<w:shd w:fill="x"/><w:spacing w:line="-240" w:lineRule="auto"/>')
        + table(words("c"), tbl, tc)
        + '<w:sectPr><w:pgMar w:top="1440" w:header="-20" w:footer="-1"/></w:sectPr>'
    )
    doc = sound(docx(body))
    assert doc["blocks"][0] == {"type": "paragraph", "runs": [{"text": "x"}]}
    assert not doc["blocks"][1].keys() & {"width", "widths"}
    assert doc["unrepresented"] == [
        {"where": "/page", "kind": "layout-not-preserved", "count": 2},
        {"where": "/blocks", "kind": "format-approximated", "count": 12},
    ]


def test_a_list_or_outline_level_out_of_range_is_the_nearest_one() -> None:
    items = [0, 1, 2, 3, 4, 5, 1000000000, -3]
    doc = sound(docx("".join(p(t(str(i)), f'<w:numPr><w:ilvl w:val="{i}"/><w:numId w:val="1"/></w:numPr>') for i in items)))
    level = doc["blocks"][0]["items"]
    assert len(level) == 2
    for _ in range(5):
        level = level[0]["children"]
    assert [item["runs"][0]["text"] for item in level] == ["5", "1000000000"]
    assert sound(docx(p(t("x"), '<w:outlineLvl w:val="-5"/>')))["blocks"][0]["level"] == 1


NUMBERS = ["0", "-1", "-99999999", "1e999", "-1e999", "NaN", "", "99999999999", "9" * 400, "-" + "9" * 400, "9" * 5000]


@pytest.mark.parametrize("number", NUMBERS, ids=lambda n: n[:12] + f"({len(n)})")
def test_no_number_in_a_file_makes_an_invalid_model(number: str) -> None:
    n = f'w:val="{number}"'
    run_props = f'<w:sz {n}/><w:spacing {n}/><w:color {n}/>'
    sides = "".join(f'w:{side}="{number}" ' for side in ("before", "after", "line", "left", "right", "firstLine"))
    edges = "".join(f'<w:{side} w:val="single" w:sz="{number}" w:space="{number}"/>' for side in ("top", "left", "bottom", "right"))
    para_props = f'<w:spacing {sides} w:lineRule="auto"/><w:ind {sides}/><w:outlineLvl {n}/><w:pBdr>{edges}</w:pBdr>'
    old = f'<w:rPrChange {BY}><w:rPr>{run_props}</w:rPr></w:rPrChange>'
    old_para = f'<w:pPrChange {BY}><w:pPr>{para_props}</w:pPr></w:pPrChange>'
    margins = "".join(f'<w:{side} w:w="{number}"/>' for side in ("top", "left", "bottom", "right"))
    tbl = f'<w:tblPr><w:tblW w:w="{number}" w:type="pct"/><w:tblCellMar>{margins}</w:tblCellMar></w:tblPr><w:tblGrid><w:gridCol w:w="{number}"/><w:gridCol w:w="5"/></w:tblGrid>'
    tc = f'<w:tcPr><w:gridSpan {n}/><w:tcMar>{margins}</w:tcMar></w:tcPr>'
    sect = (
        f'<w:sectPr><w:pgSz w:w="{number}" w:h="{number}"/><w:pgMar w:top="{number}" w:left="{number}" w:right="{number}" w:header="{number}" w:footer="{number}"/>'
        f'<w:pgBorders w:offsetFrom="page">{edges}</w:pgBorders><w:pgNumType w:start="{number}"/><w:cols w:num="{number}" w:space="{number}"/></w:sectPr>'
    )
    shape = f'<w:r><w:pict><v:rect style="width:{number}pt;height:{number}" strokeweight="{number}"/></w:pict></w:r>'
    body = (
        p(t("a", run_props + old), para_props + old_para)
        + p(t("i"), f"<w:numPr><w:ilvl {n}/><w:numId {n}/></w:numPr>")
        + table(words("c"), tbl, tc)
        + p(picture(f'cx="{number}" cy="{number}"'))
        + p(shape)
        + sect
    )
    styles = f"<w:styles {NS}><w:docDefaults><w:rPrDefault><w:rPr><w:sz {n}/></w:rPr></w:rPrDefault></w:docDefaults></w:styles>"
    doc = sound(with_parts(drawn(body), {"word/styles.xml": styles}))
    image = next(block for block in doc["blocks"] if block["type"] == "image")
    if len(number) >= 400:
        assert not image.keys() & {"widthPx", "heightPx"}


MODEL: Doc = {
    "title": "T",
    "defaultFont": "Arial",
    "defaultSize": 12,
    "comments": [{"id": "c1", "author": "Ann", "text": "hm"}, {"id": "c2", "author": "Bo", "text": "yes", "replyTo": "c1"}],
    "page": {
        "margins": {"top": 50, "header": 20},
        "border": {"width": 1, "style": "dashed", "inset": 20},
        "columns": {"count": 2, "widths": [200, 200]},
        "header": {"left": "L", "right": "{page}", "size": 8},
        "footer": {"blocks": [{"type": "image", "src": PNG}, {"type": "paragraph", "align": "center", "runs": [{"text": "f"}]}]},
    },
    "blocks": [
        {"type": "toc", "levels": 2},
        {"type": "heading", "level": 1, "runs": [{"text": "Head", "bookmark": "top"}]},
        {
            "type": "paragraph", "align": "center", "spaceBefore": 6, "spaceAfter": 7, "lineHeight": 1.5, "indentLeft": 10, "indentRight": 4,
            "shading": "#EEEEEE", "borders": {"top": {"style": "double", "width": 1, "color": "#112233"}},
            "runs": [
                {"text": "a", "size": 14, "color": "#445566", "highlight": "#FFFF00", "letterSpacing": 1, "comments": ["c1"]},
                {"text": "b", "link": "#top", "comments": ["c1"]},
                {"text": "", "footnote": {"blocks": [{"type": "paragraph", "runs": [{"text": "note"}]}]}},
            ],
            "revision": {"format": {"id": "p", "author": "Ann", "date": "2026-11-20T10:00:00Z", "from": {"align": "right", "spaceBefore": 1, "spaceAfter": 3, "lineHeight": 2, "indentLeft": 5, "indentRight": 6, "borders": {"left": {"style": "dotted", "width": 1}}}}},
        },
        {
            "type": "paragraph",
            "runs": [
                {"text": "in", "revision": {"insert": {"id": "i", "author": "Ann"}}},
                {"text": "out", "revision": {"delete": {"id": "d", "author": "Ann"}}},
                {"text": "was", "size": 9, "revision": {"format": {"id": "f", "author": "Ann", "from": {"size": 8, "letterSpacing": 2, "color": "#010203"}}}},
                {"text": "1", "field": "{page}"},
            ],
        },
        {"type": "columnBreak"},
        {"type": "list", "items": [{"runs": [{"text": "1"}], "spaceBefore": 2, "children": [{"runs": [{"text": "2"}]}]}]},
        {
            "type": "table", "width": 80, "widths": [1, 2], "align": "center", "borders": {"top": {"width": 2}}, "cellPadding": {"top": 4},
            "rows": [
                {"header": True, "cells": [{"blocks": [], "rowSpan": 2, "colSpan": 1, "shading": "#ABCDEF", "borders": {"left": {"width": 1}}, "padding": {"left": 2}, "valign": "center"}, {"blocks": []}]},
                {"cells": [{"blocks": []}]},
            ],
        },
        {"type": "image", "src": PNG, "widthPx": 20, "heightPx": 20, "alt": "pic"},
        {"type": "chart", "numberFormat": "0", "width": 50, "widthPx": 300, "heightPx": 200, "option": {"xAxis": {"type": "category", "data": ["Q1", 2]}, "yAxis": {"type": "value"}, "series": [{"type": "bar", "name": "S", "itemStyle": {"color": "#102030"}, "data": [1, 2]}]}},
        {
            "type": "shape", "geometry": "rect", "widthPx": 200, "heightPx": 90, "fill": "#DDEEFF", "outline": {"width": 2, "color": "#334455"},
            "anchor": {"horizontal": {"relativeTo": "page", "offset": 10}, "vertical": {"relativeTo": "margin", "align": "top"}, "wrap": "square"},
            "blocks": [{"type": "paragraph", "runs": [{"text": "box"}]}],
        },
        {"type": "pageBreak", "page": {"orientation": "landscape", "margins": {"left": 40}, "header": {"center": "two", "size": 7}}},
        {"type": "code", "language": "js", "text": "x"},
        {"type": "quote", "blocks": [{"type": "paragraph", "runs": [{"text": "q"}]}]},
    ],
}


def places(value: Any, at: tuple[Any, ...] = ()) -> list[tuple[tuple[Any, ...], Any]]:
    """Every value in the model that holds no other, and where it is."""
    if isinstance(value, dict):
        return [found for key, one in value.items() for found in places(one, (*at, key))]
    if isinstance(value, list) and value:
        return [found for key, one in enumerate(value) for found in places(one, (*at, key))]
    return [(at, value)]


def with_value(at: tuple[Any, ...], value: Any) -> Doc:
    doc = copy.deepcopy(MODEL)
    holder: Any = doc
    for key in at[:-1]:
        holder = holder[key]
    holder[at[-1]] = value
    return doc


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


@pytest.mark.parametrize("number", [10**400, -(10**400), math.inf, math.nan], ids=["10**400", "-10**400", "inf", "nan"])
def test_a_number_that_is_not_finite_is_refused_wherever_a_number_goes(number: Any) -> None:
    assert last_word.validate(MODEL) == []
    at_all = [at for at, value in places(MODEL) if is_number(value)]
    assert len(at_all) > 40
    for at in at_all:
        doc = with_value(at, number)
        spans = at[-1] in ("colSpan", "rowSpan", "count", "level", "levels") and number in (10**400, -(10**400))
        if last_word.validate(doc) == []:
            assert spans, at  # a count, which the writer clamps
            last_word.to_bytes(doc)
        else:
            with pytest.raises(last_word.SchemaException):
                last_word.to_bytes(doc)
        repaired = last_word.validate_and_repair(doc)
        if repaired["ok"]:
            last_word.to_bytes(repaired["schema"])


@pytest.mark.parametrize("value", [{}, {"a": {"b": 1}}, [], [[1]], None, True, 1.5, -(10**5000)], ids=lambda v: type(v).__name__)
def test_any_value_of_any_kind_is_an_error_and_never_a_crash(value: Any) -> None:
    for at, _ in places(MODEL):
        doc = with_value(at, value)
        last_word.validate(doc)
        repaired = last_word.validate_and_repair(doc)
        assert isinstance(repaired["ok"], bool), at
        if repaired["ok"]:
            last_word.to_bytes(repaired["schema"])
        last_word.describe(doc)


# ---------------- characters XML cannot hold ----------------


@pytest.mark.parametrize("char", ["&#x110000;", "&#0;", "&#xD800;", "&#x1;", "&#xFFFE;"])
def test_a_document_that_refers_to_a_forbidden_character_is_refused(char: str) -> None:
    with pytest.raises(RuntimeError):
        last_word.read(docx(p(t("a" + char))))
    styles = f'<w:styles {NS}><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Arial{char}"/></w:rPr></w:rPrDefault></w:docDefaults></w:styles>'
    assert "defaultFont" not in last_word.read(docx(words("x"), {"word/styles.xml": styles}))


BAD = "".join(map(chr, (0, 1, 8, 0xB, 0xC, 0x1F, 0xD800, 0xFFFE, 0xFFFF)))


def test_no_forbidden_character_is_written_whatever_field_holds_it() -> None:
    held = 0
    for at, value in places(MODEL):
        if not isinstance(value, str) or at[-1] == "src":
            continue
        doc = with_value(at, value[:1] + BAD + value[1:])
        if last_word.validate(doc):
            continue
        held += 1
        with zipfile.ZipFile(io.BytesIO(last_word.to_bytes(doc))) as archive:
            for name in archive.namelist():
                data = archive.read(name)
                if name.endswith((".xml", ".rels")):
                    text = data.decode("utf-8")
                    assert not any(c in text for c in BAD), (at, name)
    assert held > 15
    doc = last_word.read(last_word.to_bytes({"title": f"Ti{BAD}tle", "blocks": [{"type": "paragraph", "runs": [{"text": f"te{BAD}xt\tand\nmore"}]}]}))
    assert doc["title"] == "Title" and doc["blocks"][0]["runs"] == [{"text": "text\tand\nmore"}]


# ---------------- footnotes, shapes, sections and tables of contents ----------------


def test_a_page_break_is_left_out_of_a_footnote_and_counted() -> None:
    broken = p(t("note") + r('<w:br w:type="page"/>'))
    doc = sound(noted(p(t("body") + ref()), broken + table(broken)))
    assert "pageBreak" not in json.dumps(doc)
    assert doc["unrepresented"] == [{"where": "/blocks", "kind": "layout-not-preserved", "count": 2}]


def test_the_mark_of_a_footnote_whose_text_is_all_deleted_goes() -> None:
    raw = noted(p(t("body") + ref()), p(gone("x") + bookmark("b"), mark("del")))
    assert last_word.read(raw)["blocks"] == [{"type": "paragraph", "runs": [{"text": "body"}]}]
    sound(raw)


@pytest.mark.parametrize("more", [picture(), r('<w:br w:type="page"/>')], ids=["image", "page break"])
def test_a_footnote_mark_is_kept_beside_nothing_but_a_picture_or_a_break(more: str) -> None:
    raw = noted(p(ref() + more), words("the note"))
    raw = with_rels(with_parts(raw, {"word/media/p.png": base64.b64decode(PNG.partition(",")[2])}), ("rIdP", "image", "media/p.png"))
    doc = sound(raw)
    assert doc["blocks"][0]["runs"][0]["footnote"]["blocks"] == [{"type": "paragraph", "runs": [{"text": "the note"}]}]
    assert [block["type"] for block in doc["blocks"][1:]] in (["image"], ["pageBreak"])


def test_a_footnote_mark_in_a_simple_field_stands_after_it() -> None:
    doc = sound(noted(p(f'<w:fldSimple w:instr=" AUTHOR ">{t("An")}{ref()}{t("n")}</w:fldSimple>'), words("note")))
    first, second = doc["blocks"][0]["runs"]
    assert first == {"text": "Ann", "field": "{author}"} and "footnote" in second


BOX = "<v:textbox><w:txbxContent>{}</w:txbxContent></v:textbox>"


@pytest.mark.parametrize(
    ("vml", "size"),
    [
        ('<v:rect style="width:-50pt;height:75pt"/>', (None, 100)),
        ('<v:line from="0,0" to="75pt,0">' + BOX.format(words("x")) + "</v:line>", (100, 1)),
        ('<v:line from="0,0" to="75pt,0">' + BOX.format("") + "</v:line>", (100, 1)),
        ('<v:line from="0,0" to="0,75pt">' + BOX.format(p()) + "</v:line>", (1, 100)),
        ('<v:rect style="width:75pt;height:75pt" strokeweight="0.001pt"/>', (100, 100)),
    ],
    ids=["negative width", "flat line with text", "flat line, empty box", "upright line, empty paragraph", "hairline"],
)
def test_a_vml_shape_at_the_edge_of_the_model_validates(vml: str, size: tuple[Any, int]) -> None:
    from last_word.schema import shapes

    shape = next(block for block in sound(docx(p(r(f"<w:pict>{vml}</w:pict>"))))["blocks"] if block["type"] == "shape")
    assert (shape["widthPx"], shape["heightPx"]) == (size[0] or shapes.DEFAULT_WIDTH_PX, size[1])
    assert "outline" not in shape and "geometry" not in shape


@pytest.mark.parametrize(
    "sect",
    [
        '<w:pgSz w:w="12240" w:h="15840"/><w:pgMar w:left="9000" w:right="9000"/><w:cols w:num="3"/>',
        '<w:pgMar w:left="99999" w:right="99999"/><w:cols w:num="2" w:equalWidth="0"><w:col w:w="100"/><w:col w:w="100"/></w:cols>',
        '<w:type w:val="continuous"/><w:pgMar w:left="0" w:right="0"/><w:cols w:num="20" w:space="0"/>',
    ],
)
def test_columns_that_do_not_fit_the_page_read_as_ones_that_do(sect: str) -> None:
    first = '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/><w:pgMar w:left="5000" w:right="5000"/></w:sectPr>'
    sound(docx(words("a") + f"<w:sectPr>{sect}</w:sectPr>"))
    doc = sound(docx(p(t("a"), first) + words("b") + f"<w:sectPr>{sect}</w:sectPr>"))
    assert any(note["kind"] == "layout-not-preserved" for note in doc["unrepresented"])


TOC = fld("begin") + '<w:instrText> TOC \\o "1-3" </w:instrText>' + fld("separate") + "<w:t>cached</w:t>" + fld("end")


@pytest.mark.parametrize(
    "inner",
    [
        r(f"<w:t>before</w:t>{TOC}<w:t>after</w:t>", "<w:b/>"),
        f"<w:ins {BY}>{t('before', '<w:b/>')}{r(TOC)}{t('after', '<w:b/>')}</w:ins>",
        f'<w:hyperlink w:anchor="x">{r(f"<w:t>before</w:t>{TOC}", "<w:b/>")}{t("after", "<w:b/>")}</w:hyperlink>',
        f'<w:smartTag>{t("before", "<w:b/>")}<w:fldSimple w:instr="TOC">{t("cached")}</w:fldSimple>{t("after", "<w:b/>")}</w:smartTag>',
    ],
    ids=["one run", "an insertion", "a link", "a simple field"],
)
def test_text_that_shares_an_element_with_a_table_of_contents_is_kept(inner: str) -> None:
    doc = last_word.read(docx(p(inner)))
    bold = [{"type": "paragraph", "runs": [{"text": text, "bold": True}]} for text in ("before", "after")]
    assert doc["blocks"] == [bold[0], {"type": "toc"}, bold[1]]
    sound(docx(p(inner)))


def test_text_after_a_table_of_contents_that_ends_in_a_later_paragraph_is_kept() -> None:
    first = p(r(f'<w:t>before</w:t>{fld("begin")}<w:instrText>TOC</w:instrText>{fld("separate")}<w:t>one</w:t>'))
    last = p(f"<w:ins {BY}>{r('<w:t>two</w:t>' + fld('end') + '<w:t>after</w:t>')}</w:ins>")
    doc = last_word.read(docx(first + words("cached") + last))
    assert [block.get("runs", [{}])[0].get("text", block["type"]) for block in doc["blocks"]] == ["before", "toc", "after"]


def shape(content: str | None = None) -> str:
    uri = "http://schemas.microsoft.com/office/word/2010/wordprocessingShape"
    box = f"<wps:txbx><w:txbxContent>{content}</w:txbxContent></wps:txbx>" if content is not None else ""
    wsp = f'<wps:wsp><wps:spPr><a:prstGeom prst="rect"/></wps:spPr>{box}</wps:wsp>'
    return r(f'<w:drawing><wp:inline><wp:extent cx="952500" cy="952500"/><a:graphic><a:graphicData uri="{uri}">{wsp}</a:graphicData></a:graphic></wp:inline></w:drawing>')


def test_a_footnote_is_kept_when_the_text_box_that_refers_to_it_is_not() -> None:
    from last_word.schema import shapes

    note = [{"type": "paragraph", "runs": [{"text": "the note"}]}]
    many = sound(noted(p(shape()) * shapes.MAX_SHAPES + p(shape(p(t("box") + ref()))), words("the note")))
    assert many["blocks"][shapes.MAX_SHAPES :] == [{"type": "paragraph", "runs": [{"text": "box"}]}, *note]

    inner = sound(noted(p(shape(words("outer") + p(shape(p(t("inner") + ref()))))), words("the note")))
    assert inner["blocks"][0]["type"] == "shape" and "inner" in json.dumps(inner["blocks"][0]) and inner["blocks"][1:] == note

    held = sound(noted(p(t("body") + ref()), p(t("first") + shape(p(t("box") + ref(3)))), words("second")))
    assert [block["runs"][0]["text"] for block in held["blocks"][0]["runs"][1]["footnote"]["blocks"]] == ["first", "box", "second"]


def test_footnotes_whose_text_boxes_refer_to_each_other_are_read_once_each() -> None:
    ids = range(2, 40)
    notes = [p(t(f"note{i}.") + shape(p(t("box") + "".join(map(ref, (2, i, i + 1, i + 1, i + 2)))))) for i in ids]
    text = json.dumps(sound(noted(p(t("body") + "".join(map(ref, ids))), *notes)))
    # Once as itself, and at most once more after a box in another footnote.
    assert all(1 <= text.count(f"note{i}.") <= 2 for i in ids)


# ---------------- depth ----------------


@pytest.mark.parametrize("around", [quote, table, lambda inner: f"<w:customXml>{inner}</w:customXml>"], ids=["quotes", "tables", "wrappers"])
def test_a_document_past_the_nesting_limit_is_refused_not_read_as_empty(around: Callable[[str], str]) -> None:
    with pytest.raises(RuntimeError):
        last_word.read(docx(nested(around, 300, words("x"))))


def deep(kind: str, depth: int, inner: list[Any] | None = None) -> list[Any]:
    blocks: list[Any] = inner or [{"type": "paragraph", "runs": [{"text": "x", "bold": True}]}]
    for _ in range(depth):
        blocks = [{"type": "quote", "blocks": blocks}] if kind == "quote" else [{"type": "table", "rows": [{"cells": [{"blocks": blocks}]}]}]
    return blocks


@pytest.mark.parametrize(("kind", "most"), [("quote", 120), ("table", 80)])
def test_blocks_nested_past_what_can_be_read_back_are_refused(kind: str, most: int) -> None:
    link = {"id": "a", "author": "A"}
    inner = [
        {"type": "paragraph", "runs": [{"text": "x", "link": "https://example.com/", "revision": {"insert": link, "delete": {**link, "id": "b"}, "format": {**link, "id": "c", "from": {"bold": True}}}}]},
        {"type": "image", "src": PNG},
        {"type": "chart", "option": {"xAxis": {"data": ["a"]}, "series": [{"type": "bar", "data": [1]}]}},
        {"type": "shape", "widthPx": 9, "heightPx": 9, "outline": {"width": 2}},
        {"type": "code", "text": "c"},
        {"type": "list", "items": [{"runs": [{"text": "i"}]}]},
    ]
    doc = {"blocks": deep(kind, most, inner)}
    assert last_word.validate(doc) == []
    back = last_word.read(last_word.to_bytes(doc), **KEEP)
    assert json.dumps(back).count(f'"type": "{kind}"') == most
    last_word.to_markdown(doc)
    last_word.diff(doc, back)

    for depth in (most + 1, 130, 5000):
        doc = {"blocks": deep(kind, depth)}
        errors = last_word.validate(doc)
        assert [e["code"] for e in errors] == ["nesting_too_deep"]
        with pytest.raises(last_word.SchemaException):
            last_word.to_bytes(doc)
        repaired = last_word.validate_and_repair(doc)
        assert repaired["ok"]
        assert last_word.read(last_word.to_bytes(repaired["schema"])) == {"blocks": deep(kind, most)}


def test_the_deepest_document_needs_little_of_the_callers_stack() -> None:
    def under_frames(n: int, call: Callable[[], Any]) -> Any:
        return call() if n == 0 else under_frames(n - 1, call)

    for kind, depth in (("quote", 120), ("table", 80)):
        doc, other = {"blocks": deep(kind, depth)}, {"blocks": deep(kind, depth, [{"type": "code", "text": "y"}])}
        raw = last_word.to_bytes(doc)
        calls: list[Callable[[], Any]] = [
            lambda: last_word.read(raw, **KEEP),
            lambda: last_word.to_bytes(doc),
            lambda: last_word.validate_and_repair(doc),
            lambda: last_word.to_markdown(doc),
            lambda: last_word.describe(doc),
            lambda: last_word.reduce(doc, [{"op": "doc.replace", "doc": other}]),
        ]
        for call in calls:
            under_frames(400, call)
        assert last_word.reduce(doc, last_word.diff(doc, other)) == other


def test_every_kind_of_nesting_has_a_limit() -> None:
    items: list[Any] = [{"runs": [{"text": "x"}]}]
    for _ in range(3000):
        items = [{"runs": [{"text": "i"}], "children": items}]
    note: list[Any] = [{"type": "paragraph", "runs": [{"text": "n"}]}]
    for _ in range(3000):
        note = [{"type": "paragraph", "runs": [{"text": "", "footnote": {"blocks": note}}]}]
    shape: list[Any] = [{"type": "paragraph", "runs": [{"text": "s"}]}]
    for _ in range(3000):
        shape = [{"type": "shape", "widthPx": 9, "heightPx": 9, "blocks": shape}]
    for blocks in ([{"type": "list", "items": items}], note, shape):
        for doc in ({"blocks": blocks}, {"page": {"header": {"blocks": blocks}}, "blocks": []}):
            assert {e.get("code") for e in last_word.validate(doc)} == {"nesting_too_deep"}
            assert isinstance(last_word.validate_and_repair(doc)["ok"], bool)
    fitted, _ = nesting.fit({"blocks": [{"type": "list", "items": items}]})
    assert json.dumps(fitted).count('"runs"') == 3001


def test_a_file_nested_nearly_to_the_limit_keeps_its_text() -> None:
    doc = sound(docx(nested(quote, 126, words("deep"))))
    assert json.dumps(doc).count('"quote"') == 0 or '"deep"' in json.dumps(doc)
    assert '"deep"' in json.dumps(doc)
    assert doc["unrepresented"] == [{"where": "/blocks", "kind": "nested-block", "count": 1}]


# ---------------- time and memory ----------------


def cost(raw: bytes, **options: Any) -> tuple[Doc, float]:
    """The document and the most memory its reading held, in MB."""
    tracemalloc.start()
    try:
        doc = last_word.read(raw, **options)
        return doc, tracemalloc.get_traced_memory()[1] / 2**20
    finally:
        tracemalloc.stop()


def under(element: str, n: int, times: int = 240) -> str:
    return f"<w:{element}>" * times + "a" * n + f"</w:{element}>" * times


def test_text_under_nested_elements_is_read_once_not_once_a_level() -> None:
    n = 300000
    inner = "<w:p>" * 240 + t("a" * n) + "</w:p>" * 240
    comments = f'<w:comments {NS}><w:comment w:id="1" w:author="A">{inner}</w:comment></w:comments>'
    files = {
        "a comment": with_parts(commented(p(t("x") + point())), {"word/comments.xml": comments}),
        "an instruction": docx(p(r(fld("begin")) + r(under("instrText", n)) + r(fld("end")))),
        "text": docx(p(r(under("t", n)))),
        "deleted text": docx(p(f"<w:del {BY}>{r(under('delText', n))}</w:del>")),
    }
    for name, raw in files.items():
        doc, peak = cost(raw, **KEEP)
        assert peak < 25, name
        if name == "a comment":
            assert len(doc["comments"][0]["text"]) == comment_rules.MAX_TEXT
        elif name != "an instruction":
            assert doc["blocks"][0]["runs"][0]["text"] == "a" * n


def headers(sections: int, paragraphs: int) -> bytes:
    hdr = {f"word/header{i}.xml": f"<w:hdr {NS}>{words(str(i)) * paragraphs}</w:hdr>" for i in (0, 1)}
    body = "".join(p(t("a"), f'<w:sectPr><w:headerReference w:type="default" r:id="h{i % 2}"/></w:sectPr>') for i in range(sections))
    return with_rels(docx(body, hdr), ("h0", "header", "header0.xml"), ("h1", "header", "header1.xml"))


def test_what_many_places_show_is_one_object() -> None:
    doc, peak = cost(headers(500, 500))
    assert peak < 25
    bands = [block["page"]["header"] for block in doc["blocks"] if block["type"] == "pageBreak"]
    # The two headers, and the last section's none.
    assert len(bands) == 500 and len({id(band["blocks"]) for band in bands}) == 3
    assert last_word.validate(last_word.read(headers(5, 5))) == []

    for options in ({}, KEEP):
        doc, peak = cost(noted(p(ref() * 500), words("n") * 500), **options)
        assert peak < 25
        notes = [run["footnote"]["blocks"] for run in doc["blocks"][0]["runs"]]
        assert len(notes) == 500 and all(note == notes[0] for note in notes)

    big = with_parts(drawn(p(picture()) * 200), {"word/media/p.png": base64.b64decode(PNG.partition(",")[2]) + b"\0" * 2**20})
    doc, peak = cost(big)
    assert len(doc["blocks"]) == 200 and peak < 25


def test_a_document_repeats_a_header_a_footnote_or_a_chart_only_so_often() -> None:
    from last_word.reader import docx_reader

    doc = last_word.read(headers(1500, 1500))
    assert {(re.sub("[0-9]+", "N", note["where"]), note["kind"]) for note in doc["unrepresented"]} == {("/blocks/N/page/header", "layout-not-preserved")}
    assert last_word.validate(doc) == []
    kept = len(json.dumps(doc))
    assert kept < 80 * 2**20
    changes = [block for block in doc["blocks"] if block["type"] == "pageBreak" and "header" in block["page"]]
    header = len(part(headers(1500, 1500), "word/header0.xml"))
    assert len(changes) <= docx_reader.MAX_REPEATED // header + 3

    doc = last_word.read(noted(p(ref() * 1500), words("n") * 1500))
    assert doc["unrepresented"][0]["kind"] == "structure-not-recovered"
    marks = len(doc["blocks"][0]["runs"])
    assert marks + doc["unrepresented"][0]["count"] == 1500 and 200 < marks < 700


def test_the_images_of_a_header_shown_again_count_towards_their_limit() -> None:
    logo = base64.b64decode(PNG.partition(",")[2]) + bytes(2**20)
    rel = f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rIdP" Type="{REL}image" Target="media/p.png"/></Relationships>'
    parts: dict[str, Any] = {"word/media/p.png": logo}
    for i in (0, 1):
        parts[f"word/header{i}.xml"] = f"<w:hdr {NS}>{words(str(i))}{p(picture())}</w:hdr>"
        parts[f"word/_rels/header{i}.xml.rels"] = rel
    body = "".join(p(t("a"), f'<w:sectPr><w:headerReference w:type="default" r:id="h{i % 2}"/></w:sectPr>') for i in range(60))
    doc = last_word.read(with_rels(docx(body, parts), ("h0", "header", "header0.xml"), ("h1", "header", "header1.xml")))
    assert last_word.validate(doc) == []
    shown_in = [block for block in doc["blocks"] if block["type"] == "pageBreak" and block["page"].get("header", {}).get("blocks")]
    assert 28 <= len(shown_in) <= 32
    assert {note["kind"] for note in doc["unrepresented"]} == {"layout-not-preserved"}


def seconds(raw: bytes, **options: Any) -> float:
    best = math.inf
    for _ in range(3):
        started = time.perf_counter()
        last_word.read(raw, **options)
        best = min(best, time.perf_counter() - started)
    return best


GROWS: dict[str, tuple[Callable[[int], bytes], int, dict[str, Any]]] = {
    "rows": (lambda n: docx(table(words("x")).replace("</w:tbl>", f"<w:tr><w:tc>{words('x')}</w:tc></w:tr>" * n + "</w:tbl>")), 500, {}),
    "merged cells": (lambda n: docx("<w:tbl>" + ("<w:tr>" + '<w:tc><w:tcPr><w:vMerge w:val="restart"/></w:tcPr><w:p/></w:tc>' * n + "</w:tr>") * 2 + "</w:tbl>"), 400, {}),
    "reports": (lambda n: docx(p("", '<w:sectPr><w:type w:val="oddPage"/></w:sectPr>') * n + p(r(fld("begin"))) * n), 500, {}),
    "headers": (lambda n: headers(n, n), 100, {}),
    "open moves": (
        lambda n: docx(p("".join(f'<w:moveFromRangeStart w:id="{i}" w:name="m{i}"/>' for i in range(n)) + "".join(f"<w:moveFrom {BY}>{t('x', '<w:b/>' * (i % 2))}</w:moveFrom>" for i in range(n)))),
        500,
        KEEP,
    ),
    "deleted marks": (lambda n: docx(p(t("a", "<w:b/>") + t("b"), mark("del")) * n + words("end")), 500, {}),
    "deleted marks, one format": (lambda n: docx(p(t("y" * 200), mark("del")) * n + words("end")), 500, {}),
    "spaces in a toc instruction": (lambda n: docx(p(r(fld("begin")) + r(f"<w:instrText>TOC \\o{' ' * n}x-</w:instrText>") + r(fld("separate")) + t("a") + r(fld("end")))), 4000, {}),
    "text pieces in a run": (lambda n: docx(p(r("<w:t>ab</w:t><w:tab/>" * n))), 1500, {}),
    "instruction pieces": (lambda n: docx(p(r(fld("begin")) + r("<w:instrText>TOC a</w:instrText>" * n) + r(fld("end")))), 1500, {}),
    "comments": (lambda n: commented(p("".join(start(i) + t("a") + end(i) for i in range(n))), tuple(range(n))), 200, {}),
}


@pytest.mark.parametrize("name", GROWS)
def test_reading_takes_time_in_proportion_to_the_file(name: str) -> None:
    make, n, options = GROWS[name]
    small, large = make(n), make(8 * n)
    seconds(small, **options)
    # Eight times the work: 8 when linear, 64 when quadratic.
    assert seconds(large, **options) / max(seconds(small, **options), 0.002) < 24


def test_accepting_deleted_marks_takes_time_in_proportion_to_them() -> None:
    def doc(n: int) -> Doc:
        change = {"delete": {"id": "a", "author": "A"}}
        return {"blocks": [{"type": "paragraph", "runs": [{"text": "a", "bold": True}, {"text": "y" * 200}], "revision": change}] * n}

    def spent(n: int) -> float:
        best = math.inf
        for _ in range(3):
            started = time.perf_counter()
            last_word.to_markdown(doc(n))
            best = min(best, time.perf_counter() - started)
        return best

    assert spent(8000) / spent(1000) < 24


def test_a_container_of_many_children_is_read() -> None:
    n = 50000
    link = last_word.read(docx(p(f'<w:hyperlink w:anchor="a">{r("<w:t>x</w:t>") * n}</w:hyperlink>')))
    assert link["blocks"][0]["runs"] == [{"text": "x" * n}]
    assert len(last_word.read(docx(f"<w:sdt><w:sdtContent>{words('x') * n}</w:sdtContent></w:sdt>"))["blocks"]) == n


# ---------------- anything at all ----------------


def test_any_mix_of_what_a_body_holds_reads_as_a_model_that_validates() -> None:
    rng = random.Random(7)
    marks = 0

    def inline(depth: int) -> str:
        nonlocal marks
        i = rng.randint(1, 4)

        def inner() -> str:
            return "".join(t("d") if depth > 2 else inline(depth + 1) for _ in range(rng.randrange(4)))

        kind = rng.randrange(16)
        if kind == 0:
            return t(rng.choice(["a", " b", "c "]), rng.choice(["", "", "<w:b/>", f"<w:i/><w:rPrChange {BY}><w:rPr/></w:rPrChange>"]))
        if kind == 4:
            marks += 1
            close = f'<w:bookmarkEnd w:id="{marks}"/>' if rng.randrange(3) else ""
            return f'<w:bookmarkStart w:id="{marks}" w:name="b{marks}"/>{inner()}{close}'
        if kind == 10:
            return f'<w:moveFrom {BY}>{t("m")}</w:moveFrom><w:moveFromRangeEnd w:id="{i}"/>'
        if kind == 11:
            return f'<w:moveToRangeStart w:id="{i}" w:name="m{i}"/><w:moveTo {BY}>{t("m")}</w:moveTo><w:moveToRangeEnd w:id="{i}"/>'
        if kind == 13:
            return r(rng.choice(['<w:br w:type="page"/>', '<w:br w:type="column"/>', "<w:tab/>", '<w:footnoteReference w:id="2"/>']))
        simple: dict[int, Callable[[], str]] = {
            1: lambda: start(i),
            2: lambda: f'<w:commentRangeEnd w:id="{i}"/>',
            3: lambda: point(i),
            5: lambda: field(rng.choice(["PAGE", "REF x", 'TOC \\o "1-2"']), inner()),
            6: lambda: f'<w:fldSimple w:instr=" DATE ">{inner()}</w:fldSimple>',
            7: lambda: f"<w:ins {BY}>{inner()}</w:ins>",
            8: lambda: gone("gone"),
            9: lambda: f'<w:moveFromRangeStart w:id="{i}" w:name="m{i}"/>',
            12: lambda: f'<w:hyperlink w:anchor="b{i}">{inner()}</w:hyperlink>',
            14: lambda: r(f'<w:pict><v:line from="0,0" to="9,0">{BOX.format(p(inner()) if depth < 2 else "")}</v:line></w:pict>'),
            15: lambda: picture(),
        }
        return simple[kind]()

    def block(depth: int) -> str:
        style = rng.choice(["", "", "", *(f'<w:pStyle w:val="{s}"/>' for s in ("CodeBlock", "Quote", "Heading2", "Title")), '<w:numPr><w:ilvl w:val="1"/><w:numId w:val="1"/></w:numPr>'])
        if depth < 3 and rng.randrange(8) == 0:
            return f"<w:tbl><w:tr><w:tc>{block(depth + 1)}</w:tc><w:tc>{block(depth + 1)}</w:tc></w:tr></w:tbl>"
        if rng.randrange(10) == 0:
            return rng.choice([start(rng.randint(1, 4)), f'<w:commentRangeEnd w:id="{rng.randint(1, 4)}"/>'])
        return p("".join(inline(0) for _ in range(rng.randrange(6))), style + rng.choice(["", "", mark("ins"), mark("del"), mark("moveFrom")]))

    notes = f"<w:footnotes {NS}><w:footnote w:id=\"2\">{{}}</w:footnote></w:footnotes>"
    base = with_rels(drawn(""), ("rIdC", "comments", "comments.xml"), ("rIdF", "footnotes", "footnotes.xml"))
    base = with_parts(base, {"word/comments.xml": part(commented("", (1, 2, 3, 4)), "word/comments.xml")})
    for i in range(500):
        body = "".join(block(0) for _ in range(rng.randint(1, 6))) + rng.choice(["", '<w:sectPr><w:cols w:num="2"/></w:sectPr>'])
        raw = with_parts(base, {
            "word/document.xml": f"<w:document {NS}><w:body>{body}</w:body></w:document>",
            "word/footnotes.xml": notes.format(block(1)),
        })
        for options in ({}, KEEP):
            doc = last_word.read(raw, **options)
            assert last_word.validate(doc) == [], (i, options, body)
            lost = sum(note["count"] for note in doc.get("unrepresented", []) if note["kind"] == "comment")
            assert len(doc.get("comments", [])) + lost == 4, (i, options, body)
            again = last_word.read(last_word.to_bytes(doc), **options)
            assert len(again.get("comments", [])) == len(doc.get("comments", [])), (i, options, body)
            if not options:
                assert "revision" not in json.dumps(doc), (i, body)


PARTS = re.compile(r"word/(?:document|styles|numbering|settings|footnotes|comments\w*|header\d|footer\d|charts/chart\d)\.xml")
VALUES = ["", "0", "-1", "-99999999", "1e9", "99999999999", "0.0001", "NaN", "none", "x&quot;/&gt;&lt;w:p/&gt;", "&#x9;", "1e999", "9" * 400, "9" * 5000]


@pytest.mark.parametrize("offset", range(3))
def test_any_attribute_of_any_part_can_hold_anything(offset: int) -> None:
    raw = last_word.to_bytes(MODEL)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        files = {name: archive.read(name).decode("utf-8") for name in archive.namelist() if PARTS.fullmatch(name)}
    tried = 0
    for name, xml in files.items():
        seen: set[tuple[str, str]] = set()  # each attribute of each element once
        for tag in re.finditer(r'<([\w:]+)((?:\s+[\w:]+="[^"]*")+)\s*/?>', xml):
            for attribute in re.finditer(r'([\w:]+)="([^"]*)"', tag.group(2)):
                key = (tag.group(1), attribute.group(1))
                if key[1].startswith("xmlns") or key in seen:
                    continue
                seen.add(key)
                at = tag.start(2) + attribute.start(2)
                for i, value in enumerate(VALUES):
                    # One value in nine, in turn; in the parts beside the document, one in 18.
                    if (i + len(seen)) % (9 if name == "word/document.xml" else 18) != offset:
                        continue
                    changed = with_parts(raw, {name: xml[:at] + value + xml[at + len(attribute.group(2)) :]})
                    tried += 1
                    try:
                        sound(changed, f"{name}: {key}={value[:20]!r}")
                    except AssertionError:
                        raise
                    except Exception as error:  # says which value it was
                        raise AssertionError(f"{name}: {key}={value[:20]!r}: {error!r}") from error
    assert tried > 100
