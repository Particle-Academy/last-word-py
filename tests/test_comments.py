"""Review comments, replies and resolved state (PHP 0.22.0)."""

from __future__ import annotations

from typing import Any

import pytest

import last_word
from tests._files import docx, part, with_parts
from tests._model_parity import assert_files_read_alike, assert_parity

BIDI, ZWSP, NBSP, BOM = chr(0x202E), chr(0x200B), chr(0xA0), chr(0xFEFF)


def para(*runs: Any) -> dict[str, Any]:
    return {"type": "paragraph", "runs": [{"text": r} if isinstance(r, str) else r for r in runs]}


def on(text: str, *ids: Any, **extra: Any) -> dict[str, Any]:
    return {"text": text, "comments": list(ids), **extra}


def c(cid: Any = "c1", author: Any = "Ann", text: Any = "Why?", **extra: Any) -> dict[str, Any]:
    return {"id": cid, "author": author, "text": text, **extra}


REVIEWED = {
    "comments": [
        c("c1", "Ann Reviewer", "Check this.\n\tTwice & <again>", initials="AR", date="2026-11-21T09:30:00Z"),
        c("c2", "Bo", "Done", replyTo="c1", done=True),
        c("c3", "Cy", "A point"),
        c("c4", "Di", "Overlaps", date="2026-11-21T09:30:00.25+02:00"),
    ],
    "blocks": [
        para("Growth was ", on("18%", "c1", bold=True), on(" this ", "c1", "c4")),
        {"type": "list", "items": [{"runs": [on("item", "c4")]}]},
        para("and ", {"text": "", "comments": ["c3"]}, "after"),
    ],
}

NOTE = {"text": "", "footnote": {"blocks": [para("n")]}, "comments": ["c1"]}
ANCHOR = para(on("x", "c1"))

DOCS: dict[str, dict[str, Any]] = {
    "reviewed": REVIEWED,
    "plain comments part": {"comments": [c()], "blocks": [ANCHOR]},
    "done, no reply": {"comments": [c(done=True), c("b", done=False)], "blocks": [para(on("x", "c1", "b"))]},
    "on a footnote mark, a bookmark, a field and a link": {
        "comments": [c(), c("c2")],
        "blocks": [
            para(on("a", "c1"), NOTE, {**on("", "c1"), "bookmark": "m"}, on("1", "c1", field="{page}"), on("l", "c1", "c2", link="https://example.com/")),
        ],
    },
    "in a table and a quote": {
        "comments": [c()],
        "blocks": [
            {"type": "table", "rows": [{"header": True, "cells": [{"blocks": [para(on("a", "c1"))]}, {"blocks": [para(on("b", "c1"))]}]}]},
            {"type": "quote", "blocks": [para(on("q", "c1"))]},
        ],
    },
    "not lists": {"comments": {"a": 1}, "blocks": [ANCHOR]},
    "null list": {"comments": None, "blocks": [ANCHOR]},
    "bad entries": {
        "comments": [
            "x", [], {}, c(1), c(""), c("-a"), c("a" * 65), c("dup"), c("dup"), c("k", extra=1, text=None),
            c("a1", ""), c("a2", " x"), c("a3", "x" + NBSP), c("a4", "a" + BIDI + "b"), c("a5", "a" + ZWSP), c("a6", BIDI), c("a7", 5), c("a8", "y" * 256),
            c("i1", initials=""), c("i2", initials="ABCDEFGHIJKLMNOPQ"), c("i3", initials=BOM + "Z "), c("i4", initials=None), c("i5", initials=" "),
            *(c(f"d{i}", date=d) for i, d in enumerate(("2026-02-30T00:00:00Z", "2026-01-01", "2026-01-01T24:00:00Z", "2026-01-01T00:00:00+15:00", "0000-01-01T00:00:00Z", 5, "2026-01-01T00:00:00Z\n", "2026-01-01T00:00:60"))),
            c("t1", text="a\x07b"), c("t2", text="z" * 32769), c("t3", text=chr(0xFFFE)), c("done", done="yes"), c("r1", replyTo="nope"), c("r2", replyTo="r2"), c("r3", replyTo="r1"), c("r4", replyTo=None),
        ],
        "blocks": [ANCHOR],
    },
    "bad anchors": {
        "comments": [c(), c("c2"), c("r", replyTo="c1"), c("lost"), c("lost-r", replyTo="lost")],
        "page": {"header": {"blocks": [para(on("h", "c1"))]}},
        "blocks": [
            para(on("a", "c1"), "gap", on("b", "c1"), on("c", "c1", "c1"), on("d", "r"), on("e", "none"), on("f", "bad id"), on("g", 4), {"text": "h", "comments": "c1"}, {"text": "i", "comments": {"a": "c1"}}, on("j")),
            para({"text": "", "footnote": {"blocks": [para(on("n", "c1"))]}}, on("k", "c2")),
        ],
    },
    "too many on a run": {"comments": [c(f"c{i}") for i in range(34)], "blocks": [para(on("x", *(f"c{i}" for i in range(34))), on("y", *(f"c{i}" for i in range(32))))]},
    "numeric ids": {"comments": [c("1"), c("01"), c("1.0")], "blocks": [para(on("x", "1", "01", "1.0"))]},
}


@pytest.mark.parity
def test_comments_are_php_s_in_every_function(php_oracle) -> None:
    assert_parity(DOCS)


# ---------------- files other producers wrote ----------------

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml"'


def t(text: str) -> str:
    return f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>'


def p(inner: str, props: str = "") -> str:
    return f"<w:p>{props}{inner}</w:p>"


def start(n: int) -> str:
    return f'<w:commentRangeStart w:id="{n}"/>'


def end(n: int) -> str:
    return f'<w:commentRangeEnd w:id="{n}"/>'


def ref(n: int) -> str:
    return f'<w:r><w:commentReference w:id="{n}"/></w:r>'


def comment(n: Any, inner: str = "", attrs: str = 'w:author="Ann"') -> str:
    return f'<w:comment w:id="{n}" {attrs}>{inner or p(t("note"))}</w:comment>'


def reviewed(body: str, comments: str, extended: str | None = None, target: str = "comments.xml") -> bytes:
    rels = f'<Relationship Id="rIdC" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments" Target="{target}"/>'
    parts = {"word/comments.xml": f"<w:comments {W}>{comments}</w:comments>"}
    if extended is not None:
        rels += '<Relationship Id="rIdX" Type="http://schemas.microsoft.com/office/2011/relationships/commentsExtended" Target="commentsExtended.xml"/>'
        parts["word/commentsExtended.xml"] = f'<w15:commentsEx xmlns:w15="http://schemas.microsoft.com/office/word/2012/wordml">{extended}</w15:commentsEx>'
    raw = docx(body, parts)
    return with_parts(raw, {"word/_rels/document.xml.rels": lambda old: old.replace("</Relationships>", rels + "</Relationships>")})


def threaded(*links: tuple[int, int | None, str]) -> tuple[str, str]:
    """Comments 0..n with paraIds, and their commentsExtended: (n, parent or None, done)."""
    comments = "".join(comment(n, f'<w:p w14:paraId="0000000{n + 1}">{t(f"note {n}")}</w:p>') for n, _, _ in links)
    extended = "".join(
        f'<w15:commentEx w15:paraId="0000000{n + 1}"' + (f' w15:paraIdParent="0000000{parent + 1}"' if parent is not None else "") + f' w15:done="{done}"/>'
        for n, parent, done in links
    )
    return comments, extended


ONE = p(start(0) + t("a") + end(0) + ref(0))
MANY = 40
FILES = {
    "a range over paragraphs and a table": reviewed(
        p(t("x") + start(0) + t("a")) + "<w:tbl><w:tr><w:tc>" + p(t("cell")) + "</w:tc></w:tr></w:tbl>" + p(t("b") + end(0) + ref(0) + t("y")), comment(0)
    ),
    "no end, a reference": reviewed(p(start(0) + t("a") + ref(0) + t("b")), comment(0)),
    "no end, no reference": reviewed(p(start(0) + t("a")), comment(0)),
    "an end before its start": reviewed(p(end(0) + t("a") + start(0) + t("b") + end(0) + ref(0)), comment(0)),
    "a point": reviewed(p(t("a") + ref(0) + t("b")), comment(0)),
    "a range with no text is a point": reviewed(p(t("a") + start(0) + end(0) + ref(0) + t("b")), comment(0)),
    "ranges between paragraphs": reviewed(start(0) + p(t("a")) + end(0) + p(t("b") + ref(0)), comment(0)),
    "an orphan reference and an unanchored comment": reviewed(p(t("a") + ref(9)), comment(0)),
    "names cleaned": reviewed(
        ONE + p(start(1) + t("b") + end(1)) + p(start(2) + t("c") + end(2)),
        comment(0, attrs=f'w:author=" A{BIDI}nn " w:initials="{ZWSP}" w:date="2026-11-21T09:30:00Z"')
        + comment(1, attrs=f'w:author="{BIDI}" w:initials="ABCDEFGHIJKLMNOPQRS" w:date="yesterday"')
        + comment(2, attrs='w:initials="C"'),
    ),
    "text of every kind": reviewed(ONE, comment(0, p("<w:r><w:annotationRef/><w:t>one</w:t><w:tab/><w:t>two</w:t><w:br/><w:t>three</w:t><w:cr/></w:r>") + p("") + p(t("last")))),
    "long text is cut": reviewed(ONE, comment(0, p(t("z" * 33000)))),
    "duplicate ids": reviewed(ONE, comment(0) + comment(0, p(t("second"))) + comment("")),
    "a thread, one done": reviewed(ONE + p(start(1) + t("b") + end(1) + ref(1)), *threaded((0, None, "1"), (1, 0, "0"), (2, 1, "true"))),
    "a loop and a lost parent": reviewed(p("".join(start(i) + t("x") + end(i) + ref(i) for i in range(3))), *threaded((0, 1, "0"), (1, 0, "0"), (2, 7, "1"))),
    "too many open": reviewed(p("".join(start(i) for i in range(MANY)) + t("x") + "".join(end(i) + ref(i) for i in range(MANY))), "".join(comment(i) for i in range(MANY))),
    "in a header and a footnote only": reviewed(p(t("a")), comment(0)),
    "on a hyperlink, a field and a tab": reviewed(
        p(start(0) + '<w:hyperlink w:anchor="m">' + t("go") + '</w:hyperlink><w:fldSimple w:instr="PAGE">' + t("3") + "</w:fldSimple><w:r><w:tab/></w:r>" + end(0) + ref(0)), comment(0)
    ),
    "an absolute target": reviewed(ONE, comment(0), target="/word/comments.xml"),
    "a doctype": with_parts(reviewed(ONE, comment(0)), {"word/comments.xml": f"<!DOCTYPE x><w:comments {W}>{comment(0)}</w:comments>"}),
    "beside a toc": reviewed(
        p(start(0) + t("before") + end(0) + ref(0) + '<w:fldSimple w:instr="TOC">' + t("cached") + "</w:fldSimple>" + start(1) + t("after") + end(1)), comment(0) + comment(1)
    ),
    "over a column break": reviewed(
        p(start(0) + t("a") + '<w:r><w:br w:type="column"/></w:r>' + t("b") + end(0) + ref(0)) + '<w:sectPr><w:cols w:num="2"/></w:sectPr>', comment(0)
    ),
}


@pytest.mark.parity
def test_other_producers_comments_read_as_php_reads_them(php_oracle) -> None:
    assert_files_read_alike(FILES)


def test_a_reviewed_document_round_trips_and_the_second_write_is_the_first() -> None:
    raw = last_word.to_bytes(REVIEWED)
    read = last_word.read(raw)
    assert read["comments"] == REVIEWED["comments"]
    assert "unrepresented" not in read
    assert last_word.to_bytes(read) == raw


def test_a_document_without_comments_has_no_comment_parts() -> None:
    raw = last_word.to_bytes({"comments": [], "blocks": [para("x")]})
    assert raw == last_word.to_bytes({"blocks": [para("x")]})
    assert part(raw, "word/comments.xml") == ""


def test_the_words_of_a_comment_are_not_the_document_s() -> None:
    assert "Check this" not in last_word.to_markdown(REVIEWED)
    assert "Words: 7" in last_word.describe(REVIEWED) and "Comments: 4 (1 reply, 1 done)" in last_word.describe(REVIEWED)


def test_a_comment_cannot_hold_half_a_character() -> None:
    codes = [e["code"] for e in last_word.validate({"comments": [c(author="A" + chr(0xD800)), c("c2", text=chr(0xDC00))], "blocks": [para(on("x", "c1", "c2"))]})]
    assert codes == ["comment_author_invalid", "comment_text_invalid"]


def test_a_long_reply_chain_and_many_ranges_read_in_step() -> None:
    n = 4000
    comments = "".join(comment(i, f'<w:p w14:paraId="{i + 1:08X}">{t("n")}</w:p>') for i in range(n))
    chain = "".join(f'<w15:commentEx w15:paraId="{i + 1:08X}"' + (f' w15:paraIdParent="{i:08X}"' if i else "") + "/>" for i in range(n))
    doc = last_word.read(reviewed(ONE, comments, chain))
    assert len(doc["comments"]) == n and {x["replyTo"] for x in doc["comments"][1:]} == {"c1"}
