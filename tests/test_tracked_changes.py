"""Tracked changes: kept in the model, accepted, counted or refused (PHP 0.22.0)."""

from __future__ import annotations

import copy
from typing import Any

import pytest

import last_word
from tests._files import docx, part, with_parts
from tests._model_parity import assert_files_read_alike, assert_parity

BIDI, ZWSP, NBSP = chr(0x202E), chr(0x200B), chr(0xA0)
PRESERVE = {"preserveTrackedChanges": True}


def rev(rid: Any = "r1", author: Any = "Ann", **extra: Any) -> dict[str, Any]:
    return {"id": rid, "author": author, **extra}


def run(text: str, _more: dict[str, Any] | None = None, **kinds: Any) -> dict[str, Any]:
    return {"text": text, **(_more or {}), "revision": kinds}


def para(*runs: Any, **extra: Any) -> dict[str, Any]:
    return {"type": "paragraph", "runs": [{"text": r} if isinstance(r, str) else r for r in runs], **extra}


def move(rid: str, name: Any = "m1", **extra: Any) -> dict[str, Any]:
    return rev(rid, name=name, **extra)


NOTE = {"text": "", "footnote": {"blocks": [para("n", run("ote", insert=rev("n1")))]}}

EDITED: dict[str, Any] = {
    "blocks": [
        {
            "type": "heading",
            "level": 2,
            "runs": [{"text": "Old "}, run("gone", delete=rev("h1")), run("new", insert=rev("h2"))],
            "revision": {"format": rev("h3", **{"from": {"align": "center", "spaceBefore": 6}})},
        },
        para(
            "Growth ",
            run("was", {"bold": True}, insert=rev("a", "Ann & Co", date="2026-11-21T09:30:00Z")),
            run(" very", insert=rev("a", "Ann & Co", date="2026-11-21T09:30:00Z"), delete=rev("b", "Bo")),
            run(" strong\nindeed", delete=rev("c", "Bo")),
            run("!", {"italic": True}, format=rev("d", **{"from": {"bold": True, "color": "#FF0000", "size": 9.5}})),
            run("plain", format=rev("e", **{"from": {}})),
            align="right",
            revision={"insert": rev("p1"), "delete": rev("p2"), "format": rev("p3", **{"from": {}})},
        ),
        para(run("moved ", moveFrom=move("x1")), run("text", {"bold": True}, moveFrom=move("x1"))),
        para(run("moved ", moveTo=move("y1")), run("text", {"bold": True}, moveTo=move("y1"), format=rev("y2", **{"from": {}}))),
        {
            "type": "list",
            "items": [
                {"runs": [run("one", insert=rev("l1"))], "revision": {"insert": rev("l2")}},
                {"runs": [{"text": "two"}], "revision": {"delete": rev("l3")}, "children": [{"runs": [run("in", delete=rev("l4"))], "revision": {"delete": rev("l5")}}]},
            ],
        },
        {"type": "table", "rows": [{"header": True, "cells": [{"blocks": [para(run("cell", insert=rev("t1")))]}, {"blocks": [para("b")]}]}]},
        {"type": "quote", "blocks": [para(run("q", delete=rev("q1")), "kept", revision={"insert": rev("q2")})]},
        para("note", {**NOTE, "revision": {"insert": rev("f1")}}, {**copy.deepcopy(NOTE), "footnote": {"blocks": [para("second")]}, "revision": {"delete": rev("f2")}}),
    ]
}

LINK = {"link": "https://example.com/a"}
DOCS: dict[str, dict[str, Any]] = {
    "every kind": EDITED,
    "with links, bookmarks, fields and comments": {
        "comments": [{"id": "c1", "author": "Ann", "text": "Why?"}, {"id": "c2", "author": "Bo", "text": "Ok"}],
        "blocks": [
            para(
                run("a", LINK, insert=rev("1")),
                run("b", {**LINK, "comments": ["c1"]}, insert=rev("1")),
                run("c", {**LINK, "bookmark": "here", "comments": ["c1"]}, insert=rev("1"), delete=rev("2")),
                run("d", {"link": "#HERE"}, delete=rev("3")),
                run("2", {"field": "{page}"}, insert=rev("4")),
                run("e", {"code": True, "comments": ["c2"]}, format=rev("5", **{"from": {"code": False, "highlight": "#ffff00"}})),
                run("f", LINK, format=rev("6", **{"from": {"underline": True}})),
                {"text": "", "comments": ["c2"]},
            ),
        ],
    },
    "a toc leaves deleted heading text out": {
        "blocks": [{"type": "toc"}, {"type": "heading", "level": 1, "runs": [run("Old", delete=rev("1")), run("New", insert=rev("2"))]}],
    },
    "joins": {
        "blocks": [
            para("a", align="center", revision={"delete": rev("1")}),
            para("b", run("c", {"bold": True}, insert=rev("2")), revision={"delete": rev("3")}),
            {"type": "list", "items": [{"runs": [{"text": "d"}], "revision": {"delete": rev("4")}}, {"runs": [{"text": "e"}], "revision": {"delete": rev("5")}}]},
            {"type": "heading", "level": 1, "runs": [{"text": "f"}], "revision": {"delete": rev("6")}},
            {"type": "hr"},
            para(run("all of it", delete=rev("7")), revision={"delete": rev("8")}),
            {"type": "list", "items": [{"runs": [run("g", delete=rev("9"))], "revision": {"delete": rev("10")}}]},
            {"type": "table", "rows": [{"cells": [{"blocks": [para("h", revision={"delete": rev("11")}), para("i", revision={"delete": rev("12")})]}]}]},
            {"type": "quote", "blocks": [para(run("j", delete=rev("13")), revision={"delete": rev("14")}), para("k", {"text": "", "footnote": {"blocks": [para("l", revision={"delete": rev("15")}), para("m")]}})]},
            {"type": "list", "items": [{"runs": [{"text": "n"}], "revision": {"delete": rev("16")}, "children": [{"runs": [run("o", delete=rev("17"))], "revision": {"delete": rev("18")}}]}, {"runs": [{"text": "p"}]}]},
        ],
    },
    "entries that are wrong": {
        "blocks": [
            para(run("a", insert=5), run("b", insert=[]), run("c", insert=[1]), run("d", insert={"id": "z", "author": "A", "x": 1}), run("e", insert=rev("-a")), run("f", insert=rev(4)), run("g", insert=rev("a" * 65))),
            para(run("a", insert=rev("1", "")), run("b", insert=rev("2", " x")), run("c", insert=rev("3", "x" + NBSP)), run("d", insert=rev("4", "a" + BIDI + "b")), run("e", insert=rev("5", ZWSP)), run("f", insert=rev("6", 5)), run("g", insert=rev("7", "y" * 256)), run("h", insert={"author": "No id"}), run("i", insert={"id": "noauthor"})),
            para(*(run("x", insert=rev(f"d{i}", date=d)) for i, d in enumerate(("2026-02-30T00:00:00Z", "2026-01-01", None, 5, "2026-01-01T00:00:00.1234567+14:59")))),
            para(run("a", moveFrom=rev("m1")), run("b", moveTo=move("m2", "bad name")), run("c", moveTo=move("m3", 4))),
            para(*(run("x", format=rev(f"g{i}", **({} if f is None else {"from": f}))) for i, f in enumerate((None, 5, [1], [], {"link": "x"}, {"bold": 1}, {"color": "red"}, {"color": "#abcdef"}, {"size": 0}, {"size": "9"}, {"font": ""}, {"font": "a" + BIDI}, {"letterSpacing": -1.5}, {"highlight": 4})))),
            *(para("x", revision={"format": rev(f"p{i}", **{"from": f})}) for i, f in enumerate(({"align": "middle"}, {"align": "justify", "borders": {}, "keepNext": False, "shading": "#fff"}, {"borders": 5}, {"spaceBefore": -1}, {"spaceAfter": -1}, {"indentLeft": 0, "indentRight": 1, "lineHeight": 0}, {"bold": True}))),
        ],
    },
    "places that are wrong": {
        "page": {"header": {"blocks": [para(run("h", insert=rev("1")), revision={"insert": rev("2")})]}},
        "blocks": [
            {**para("a"), "revision": 5}, {**para("b"), "revision": []}, {**para("c"), "revision": [1]}, para("d", revision={"moveTo": move("3"), "insert": rev("4")}), para(revision={"insert": rev("5")}), para("", revision={"insert": rev("6")}),
            {"type": "list", "items": [{"runs": [{"text": "x"}], "revision": {"format": rev("7", **{"from": {}})}}, {"runs": [{"text": "x"}], "revision": "no"}]},
            para({"text": "a", "revision": 5}, {"text": "b", "revision": []}, {"text": "c", "revision": {}}, {"text": "d", "revision": {"rename": rev("8")}}, run("", insert=rev("9")), {"text": "", "field": "{page}", "revision": {"insert": rev("10")}}),
            para(run("a", insert=rev("11"), moveTo=move("12")), run("b", delete=rev("13"), moveFrom=move("14")), run("c", insert=rev("15"), moveFrom=move("16")), run("d", {"field": "{pages}"}, delete=rev("17"))),
            para({**copy.deepcopy(NOTE), "revision": {"format": rev("18", **{"from": {}}), "moveTo": move("19")}}, {"text": "", "footnote": {"blocks": [para(run("m", moveFrom=move("20", "in-note")), run("m", moveTo=move("21", "in-note")))]}}),
        ],
    },
    "ids and ranges that are wrong": {
        "blocks": [
            para(run("a", insert=rev("1")), "gap", run("b", insert=rev("1")), run("c", insert=rev("1")), run("d", insert=rev("1"))),
            para(run("a", insert=rev("2")), run("b", LINK, insert=rev("2"))),
            para(run("a", insert=rev("3")), run("b", insert=rev("3", "Bo"))),
            para(run("a", insert=rev("4")), run("b", delete=rev("4"))),
            para(run("a", insert=rev("5"), delete=rev("6")), run("b", insert=rev("7"), delete=rev("6"))),
            para(run("a", format=rev("8", **{"from": {}})), run("b", format=rev("8", **{"from": {}}))),
            para("a", revision={"insert": rev("9"), "delete": rev("9")}),
            para(run("a", moveFrom=move("10", "alone"))),
            para(run("a", moveFrom=move("11", "broken")), "x", run("a", moveFrom=move("12", "broken")), "y", run("a", moveFrom=move("13", "broken"))),
            para(run("aaa", moveTo=move("14", "broken"))),
            para(run("one", moveFrom=move("15", "changed"))), para(run("two", moveTo=move("16", "changed"))),
            para(run("across ", moveFrom=move("17", "wide"))), para(run("paras", moveFrom=move("18", "wide"))), para(run("across paras", moveTo=move("19", "wide"))),
        ],
    },
    "too many": {"blocks": [para(*(run("x", insert=rev(f"n{i}")) for i in range(10001)))]},
}


@pytest.mark.parity
def test_revisions_are_php_s_in_every_function(php_oracle) -> None:
    assert_parity(DOCS, PRESERVE)


@pytest.mark.parity
def test_the_default_read_accepts_what_php_accepts(php_oracle) -> None:
    # Joining into a paragraph all of whose text went is this package's own rule: see
    # `test_the_default_read_ends_a_join_at_the_paragraph_whose_text_moved_away`.
    edited = copy.deepcopy(EDITED)
    del edited["blocks"][1]["revision"]["delete"]
    assert_parity({**DOCS, "every kind": edited})


def test_the_default_read_ends_a_join_at_the_paragraph_whose_text_moved_away() -> None:
    blocks = last_word.read(last_word.to_bytes(EDITED))["blocks"]
    assert ["".join(run["text"] for run in block["runs"]) for block in blocks[1:3]] == ["Growth was!plain", "moved text"]


# ---------------- files other producers wrote ----------------

A = 'w:author="Ann" w:date="2026-11-21T09:30:00Z"'


def t(text: str, props: str = "", tag: str = "t") -> str:
    return f'<w:r>{props}<w:{tag} xml:space="preserve">{text}</w:{tag}></w:r>'


def d(text: str) -> str:
    return t(text, tag="delText")


def p(inner: str, props: str = "") -> str:
    return f"<w:p>{f'<w:pPr>{props}</w:pPr>' if props else ''}{inner}</w:p>"


def el(tag: str, inner: str = "", attrs: str = A, n: int = 1) -> str:
    return f'<w:{tag} w:id="{n}" {attrs}>{inner}</w:{tag}>'


def rng(kind: str, name: str, inner: str, n: int = 9) -> str:
    return f'<w:{kind}RangeStart w:id="{n}" w:name="{name}" {A}/>{inner}<w:{kind}RangeEnd w:id="{n}"/>'


GONE = f"<w:rPr>{el('del')}</w:rPr>"
DRAWN = "<w:r><w:drawing/></w:r>"
RPR = '<w:rPr><w:b/>{}</w:rPr>'
CELL = "<w:tbl><w:tblPr>{tbl}</w:tblPr><w:tblGrid><w:gridCol w:w=\"100\"/></w:tblGrid><w:tr><w:trPr>{row}</w:trPr><w:tc><w:tcPr>{cell}</w:tcPr>" + p(t("c")) + "</w:tc></w:tr></w:tbl>"

BODIES = {
    "insertion, deletion": p(t("a") + el("ins", t("b")) + el("del", d("c")) + t("d")),
    "a deletion inside an insertion": p(el("ins", t("a") + el("del", d("b"), 'w:author="Bo"') + t("c"))),
    "an insertion inside a deletion": p(el("del", el("ins", d("b"), 'w:author="Bo"') + d("c"))),
    "nested twins": p(el("ins", t("a") + el("ins", t("b"), 'w:author="Bo"')) + el("del", d("x") + el("del", d("y")) + el("moveFrom", d("z")))),
    "delText outside a deletion, w:t inside one": p(d("lost") + el("del", t("kept")) + t("live")),
    "a move": p(rng("moveFrom", "move1", el("moveFrom", t("walk")))) + p(t("x") + rng("moveTo", "move1", el("moveTo", t("walk")))),
    "a move over two paragraphs": p(f'<w:moveFromRangeStart w:id="1" w:name="m" {A}/>' + el("moveFrom", t("one ")), "") + p(el("moveFrom", t("two")) + '<w:moveFromRangeEnd w:id="1"/>') + p(rng("moveTo", "m", el("moveTo", t("one two")))),
    "a move with a name the model cannot hold": p(rng("moveFrom", "my move", el("moveFrom", t("a"))) + rng("moveFrom", "move1", el("moveFrom", t("b")), 8)) + p(rng("moveTo", "my move", el("moveTo", t("a"))) + rng("moveTo", "move1", el("moveTo", t("b")), 8)),
    "a move without ranges": p(el("moveFrom", t("a")) + el("moveFrom", t("b")) + el("moveTo", t("ab"))),
    "a move of whole paragraphs": f'<w:moveFromRangeStart w:id="1" w:name="m" {A}/>' + p(el("moveFrom", t("one"))) + '<w:moveFromRangeEnd w:id="1"/>' + p(t("x")) + f'<w:moveToRangeStart w:id="2" w:name="m" {A}/>' + p(el("moveTo", t("one"))) + '<w:moveToRangeEnd w:id="2"/>',
    "half a move": p(rng("moveFrom", "m", el("moveFrom", t("a"))) + t("b")),
    "a move that changed": p(rng("moveFrom", "m", el("moveFrom", t("a")))) + p(rng("moveTo", "m", el("moveTo", t("b")))),
    "formatting": p(t("a", RPR.format(el("rPrChange", "<w:rPr><w:i/><w:sz w:val=\"30\"/></w:rPr>"))) + t("b", RPR.format(el("rPrChange", "<w:rPr/>"))) + t("c", RPR.format(el("rPrChange")))),
    "paragraph formatting": p(t("a"), '<w:jc w:val="center"/>' + el("pPrChange", '<w:pPr><w:jc w:val="right"/><w:spacing w:before="120"/></w:pPr>')) + p(t("b"), el("pPrChange", '<w:pPr><w:pStyle w:val="Heading1"/><w:numPr><w:numId w:val="1"/></w:numPr></w:pPr>')) + p(t("c"), el("pPrChange")),
    "marks": p(t("a"), f"<w:rPr>{el('ins')}</w:rPr>") + p(t("b"), f"<w:rPr>{el('ins')}{el('del')}{el('rPrChange', '<w:rPr/>')}</w:rPr>") + p(t("c"), f"<w:rPr>{el('moveTo')}</w:rPr>") + p(t("d"), f"<w:rPr>{el('moveFrom')}</w:rPr>") + p(t("e"), f"<w:rPr>{el('ins')}{el('moveTo')}</w:rPr>"),
    "a deleted mark joins the next": p(t("a "), GONE) + p(t("b"), '<w:jc w:val="center"/>') + p(el("del", d("c")), GONE) + CELL.format(tbl="", row="", cell=""),
    "a deleted mark at the end": p(t("a")) + p(el("del", d("c")), GONE),
    "a deleted mark in a list": p(t("a"), f'<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>{GONE}') + p(t("b"), f'<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>{el("pPrChange", "<w:pPr/>")}') + p(t("c")),
    "marks on what is not text": p("", GONE) + p('<w:r><w:br w:type="page"/></w:r>', GONE) + p(t("quoted"), f'<w:pStyle w:val="Quote"/>{GONE}') + p(t("code") + el("del", d("x")), f'<w:pStyle w:val="CodeBlock"/>{GONE}') + p(t("z")),
    "a title": p(el("ins", t("New")) + el("del", d("Old")) + t(" title"), '<w:pStyle w:val="Title"/>') + p(t("b")),
    "deleted things that are not text": p(el("del", '<w:r><w:br w:type="page"/><w:br w:type="column"/><w:br/><w:tab/></w:r>' + DRAWN) + t("a")),
    "tables, rows and cells": CELL.format(tbl=el("tblPrChange", "<w:tblPr/>"), row=el("ins") + el("trPrChange", "<w:trPr/>"), cell=el("cellIns") + el("tcPrChange", "<w:tcPr/>")),
    "sections": p(t("a")) + f'<w:sectPr>{el("sectPrChange", "<w:sectPr/>")}</w:sectPr>',
    "authors and dates": p("".join(el("ins", t(str(i)), attrs) + t("|") for i, attrs in enumerate(('', 'w:author=""', f'w:author=" x{BIDI} "', f'w:author="{ZWSP}"', 'w:author="A" w:date="yesterday"', 'w:author="A" w:date="2026-02-30T00:00:00Z"', f'w:author="{"y" * 300}"')))),
    "deleted field code": p(el("del", '<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:delInstrText> PAGE </w:delInstrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r>' + d("3") + '<w:r><w:fldChar w:fldCharType="end"/></w:r>') + t("x")),
    "one element, split runs": p(el("ins", t("a") + t("b", "<w:rPr><w:b/></w:rPr>") + '<w:bookmarkStart w:id="4" w:name="here"/>' + t("c") + '<w:bookmarkEnd w:id="4"/>')),
    "another namespace": p(t("a")).replace("<w:p>", '<w:p><x:ins xmlns:x="urn:other"/>'),
    "a column break": '<w:p>' + t("a") + el("ins", '<w:r><w:t>b</w:t><w:br w:type="column"/><w:t>c</w:t></w:r>') + f"</w:p>{p(t('x'), GONE)}",
}

NOTES = with_parts(
    last_word.to_bytes({"blocks": [para("a", {"text": "", "footnote": {"blocks": [para("PLACE")]}}, "b")]}),
    {
        "word/footnotes.xml": lambda old: old.replace("PLACE</w:t></w:r>", "PLACE</w:t></w:r>" + el("ins", t("in")) + el("del", d("out")) + rng("moveTo", "m", el("moveTo", t("mv")))),
        "word/document.xml": lambda old: old.replace("<w:body>", "<w:body>" + p(rng("moveFrom", "m", el("moveFrom", t("mv"))))),
    },
)
BAND = with_parts(
    last_word.to_bytes({"page": {"header": {"blocks": [para("PLACE", {"text": "x", "bold": True})]}}, "blocks": [para("body")]}),
    {"word/header1.xml": lambda old: old.replace("PLACE</w:t></w:r>", "PLACE</w:t></w:r>" + el("ins", t("in")) + el("del", d("out")) + el("moveFrom", t("away")))},
)
FILES = {**{name: docx(body) for name, body in BODIES.items()}, "in a footnote": NOTES, "in a header": BAND}


@pytest.mark.parity
@pytest.mark.parametrize("options", [{}, PRESERVE, {"refuseTrackedChanges": True}], ids=["accept", "preserve", "refuse"])
def test_other_producers_files_read_as_php_reads_them(options: dict[str, Any], php_oracle) -> None:
    assert_files_read_alike(FILES, options)


# ---------------- what a consumer relies on ----------------


def test_a_whole_deleted_field_is_deleted_text() -> None:
    body = p(el("ins", f'<w:hyperlink w:anchor="nowhere">{t("a")}</w:hyperlink><w:fldSimple w:instr=" PAGE ">{t("1")}</w:fldSimple>') + el("del", f'<w:fldSimple w:instr=" PAGE ">{d("2")}</w:fldSimple>') + f'<w:hyperlink w:anchor="nowhere">{el("ins", t("b"))}{t("c")}</w:hyperlink>')
    doc = last_word.read(docx(body), preserve_tracked_changes=True)
    assert [(r["text"], r.get("field"), *r.get("revision", {})) for r in doc["blocks"][0]["runs"]] == [
        ("a", None, "insert"), ("1", "{page}", "insert"), ("2", None, "delete"), ("b", None, "insert"), ("c", None),
    ]
    assert doc["unrepresented"] == [{"where": "/blocks", "kind": "link", "count": 3}]


def test_a_kept_document_writes_back_the_same_changes() -> None:
    raw = last_word.to_bytes(EDITED)
    kept = last_word.read(raw, preserve_tracked_changes=True)
    assert "unrepresented" not in kept
    assert kept["trackedChanges"] == {"present": True, "insertions": 9, "deletions": 9, "moves": 1, "formatChanges": 5}
    again = last_word.to_bytes(kept)
    assert part(again, "word/document.xml") == part(raw, "word/document.xml")
    assert last_word.read(again, preserve_tracked_changes=True) == kept


def test_deleted_text_is_never_live_text() -> None:
    doc = {"blocks": [para("keep ", run("SECRET", delete=rev("1")), run("MOVED", moveFrom=move("2"))), para(run("MOVED", moveTo=move("3")))]}
    assert "SECRET" not in last_word.to_markdown(doc)
    assert last_word.to_markdown(doc).count("MOVED") == 1
    assert "Words: 2" in last_word.describe(doc)
    assert "Tracked changes: 2 (1 deletion, 1 move)" in last_word.describe(doc)
    read = last_word.read(last_word.to_bytes(doc))
    assert "SECRET" not in str(read) and str(read).count("MOVED") == 1
    assert read["trackedChanges"]["deletions"] == 1


def test_a_document_without_changes_reads_as_it_did() -> None:
    raw = last_word.to_bytes({"blocks": [para("a")]})
    assert last_word.read(raw) == {"blocks": [para("a")]}
    assert last_word.read(raw, refuse_tracked_changes=True) == last_word.read(raw, preserve_tracked_changes=True) == last_word.read(raw)


def test_refusal_names_counts_and_never_text() -> None:
    with pytest.raises(last_word.TrackedChangesRefused) as caught:
        last_word.read(FILES["insertion, deletion"], refuse_tracked_changes=True)
    error = caught.value
    assert (error.reason, error.insertions, error.deletions, error.moves, error.format_changes) == ("tracked_changes_present", 1, 1, 0, 0)
    assert "1 insertion, 1 deletion, 0 moves, 0 formatting changes" in str(error)


@pytest.mark.parametrize("options", [{"refuse_tracked_changes": 1}, {"preserve_tracked_changes": "yes"}, {"refuse_tracked_changes": True, "preserve_tracked_changes": True}])
def test_the_options_are_booleans_and_exclusive(options: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="read option"):
        last_word.read(b"", **options)


def test_reading_accepting_and_repairing_leave_their_input_alone() -> None:
    doc = copy.deepcopy(DOCS["joins"])
    broken = copy.deepcopy(DOCS["entries that are wrong"])
    last_word.to_markdown(doc)
    last_word.describe(doc)
    last_word.validate_and_repair(broken)
    assert doc == DOCS["joins"] and broken == DOCS["entries that are wrong"]
