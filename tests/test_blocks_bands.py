"""A header or footer that holds blocks: `{"blocks": [...]}` (PHP 0.10.0, last-word#6)."""

from __future__ import annotations

import base64
import struct
import zlib
from typing import Any

import pytest

import last_word
from tests._files import NS, part, with_parts
from tests._model_parity import assert_files_read_alike, assert_parity


def _png(width: int = 4, height: int = 2) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = b"".join(b"\x00" + b"\x10\x20\x30" * width for _ in range(height))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows, 1)) + chunk(b"IEND", b"")


PNG = _png()
SRC = "data:image/png;base64," + base64.b64encode(PNG).decode("ascii")


def para(text: str, **extra: Any) -> dict[str, Any]:
    return {"type": "paragraph", "runs": [{"text": text}], **extra}


BODY = [para("Body text.")]
LOGO = {"type": "image", "src": SRC, "widthPx": 144, "heightPx": 48, "alt": "Logo"}
NOTE = {"text": "", "footnote": {"blocks": [para("n")]}}


def table(*blocks: dict[str, Any]) -> dict[str, Any]:
    return {"type": "table", "rows": [{"cells": [{"blocks": list(blocks)}, {"blocks": [para("right")]}]}]}


def doc(page: dict[str, Any], *blocks: dict[str, Any]) -> dict[str, Any]:
    return {"title": "Bands", "page": page, "blocks": list(blocks) or BODY}


def header(*blocks: Any, **more: Any) -> dict[str, Any]:
    return doc({"header": {"blocks": list(blocks), **more}})


DOCS: dict[str, dict[str, Any]] = {
    "logo and address": header(LOGO, para("1 Example Street", align="right"), para("Page {page} of {pages}, {date:yyyy}")),
    "one plain paragraph": header(para("Just text")),
    "ends in a table": header(table(para("left"), LOGO)),
    "quote, list, code, hr, heading": header(
        {"type": "quote", "blocks": [para("q {title}")]},
        {"type": "list", "ordered": True, "items": [{"runs": [{"text": "one"}]}]},
        {"type": "code", "language": "php", "text": "a\nb"},
        {"type": "hr"},
        {"type": "heading", "level": 2, "runs": [{"text": "H"}]},
    ),
    "links have the part's own relationships": {
        "page": {"footer": {"blocks": [{"type": "paragraph", "runs": [{"text": "site", "link": "https://example.com/?a=1&b=2"}]}, LOGO]}},
        "blocks": [LOGO, {"type": "paragraph", "runs": [{"text": "b", "link": "https://example.org/"}]}],
    },
    "every slot": doc({k: {"blocks": [para(k + " {section}")]} for k in ("header", "footer", "firstHeader", "firstFooter", "evenHeader", "evenFooter")}),
    "blank first page": doc({"header": {"blocks": [LOGO]}, "firstHeader": {"blocks": []}}),
    "an empty blocks band is nothing": doc({"header": {"blocks": []}, "footer": {"blocks": []}}),
    "per stretch": doc(
        {"header": {"blocks": [table(para("w"))]}},
        *BODY,
        {"type": "pageBreak", "page": {"orientation": "landscape"}},
        *BODY,
        {"type": "pageBreak", "page": {"header": {"blocks": [LOGO]}, "firstFooter": {"blocks": [para("f")]}}},
        *BODY,
    ),
    "styled field tokens": header({"type": "paragraph", "runs": [{"text": "{page}{pages} x {author}", "bold": True, "size": 8}, {"text": "a\nb {unknown}"}]}),
    "mixed with slots": header(para("x"), left="y", color="#112233"),
    "blocks is not a list": doc({"header": {"blocks": "x"}, "footer": {"blocks": {"a": 1}}, "evenHeader": {"blocks": [1, {}, {"type": 3}]}}),
    "refused types at every depth": header(
        {"type": "chart", "option": {"series": []}},
        {"type": "pageBreak"},
        {"type": "quote", "blocks": [{"type": "pageBreak"}, para("kept")]},
        table({"type": "pageBreak"}, para("kept too")),
    ),
    "a footnote in a band": header({"type": "paragraph", "runs": [{"text": "x"}, NOTE]}),
    "typed footnote text in a band": header({"type": "paragraph", "runs": [{"text": "typed", "footnote": "why"}]}),
    "bytes that are not what they say": header({"type": "image", "src": "data:image/jpeg;base64," + SRC.split(",")[1]}, {"type": "image", "src": "data:image/png;base64,!!!!"}),
    "a base64 without its padding": header({"type": "image", "src": SRC.rstrip("=")}),
    "band that is text": doc({"header": "text", "footer": 3}),
    "run errors, in order": doc({}, {"type": "paragraph", "runs": [{"text": 1, "font": 2, "size": -1, "letterSpacing": "x", "color": "red", "highlight": 3, "link": 4}]}),
    "repairable band": doc({"header": {"blocks": ["bare", {"text": "typed"}, {"type": "paragraph", "text": "short", "align": "up"}]}}),
}


@pytest.mark.parity
def test_blocks_bands_are_php_s_in_every_function(php_oracle) -> None:
    assert_parity(DOCS)


# ─── Files another producer wrote ────────────────────────────────────────

_RELS = '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">%s</Relationships>'
_IMAGE = '<Relationship Id="%s" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="%s"%s/>'
_LINK = '<Relationship Id="rL" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="https://example.com/" TargetMode="External"/>'


def _drawing(attr: str) -> str:
    return (
        '<w:r><w:drawing><wp:inline><wp:extent cx="1371600" cy="457200"/><wp:docPr id="9" name="p" descr="Logo"/>'
        f"<a:graphic><a:graphicData><pic:pic><pic:blipFill><a:blip {attr}/></pic:blipFill></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r>"
    )


def _file(inner: str, rels: str = _IMAGE % ("rI", "media/logo.png", ""), media: bytes = PNG, name: str = "logo.png") -> bytes:
    raw = last_word.to_bytes(doc({"header": {"left": "x"}, "footer": {"left": "foot"}}))
    return with_parts(
        raw,
        {
            "word/header1.xml": f'<?xml version="1.0"?><w:hdr {NS}>{inner}</w:hdr>',
            "word/_rels/header1.xml.rels": _RELS % rels,
            f"word/media/{name}": media,
        },
    )


_TEXT = "<w:r><w:t>%s</w:t></w:r>"
_FIELD = '<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText> %s </w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:rPr><w:b/></w:rPr><w:t>7</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r>'

FILES: dict[str, bytes] = {
    "logo before the text": _file("<w:p>" + _drawing('r:embed="rI"') + _TEXT % "Acme" + "</w:p>"),
    "logo after the text": _file("<w:p>" + _TEXT % "Acme" + _drawing('r:embed="rI"') + "</w:p>"),
    "logo then an address": _file("<w:p>" + _drawing('r:embed="rI"') + "</w:p><w:p>" + _TEXT % "Street" + "</w:p><w:p/>"),
    "a linked picture is a URL": _file("<w:p>" + _drawing('r:link="rI"') + "</w:p>", _IMAGE % ("rI", "https://example.com/x.png", ' TargetMode="External"')),
    "an embedded external picture": _file("<w:p>" + _drawing('r:embed="rI"') + "</w:p>", _IMAGE % ("rI", "media/logo.png", ' TargetMode="External"')),
    "bytes that are not a png": _file("<w:p>" + _drawing('r:embed="rI"') + _TEXT % "t" + "</w:p>", media=b"<svg/>"),
    "an emf logo": _file("<w:p>" + _drawing('r:embed="rI"') + "</w:p>", _IMAGE % ("rI", "media/logo.emf", ""), b"\x01\x00\x00\x00", "logo.emf"),
    "vml picture and an object": _file("<w:p><w:r><w:pict/></w:r>" + _TEXT % "t" + "</w:p><w:p><w:r><w:object/></w:r></w:p>"),
    "word's page number footer": _file('<w:sdt><w:sdtContent><w:p><w:pPr><w:jc w:val="center"/></w:pPr>' + _TEXT % "Page " + _FIELD % "PAGE" + _TEXT % " of " + _FIELD % "NUMPAGES" + "</w:p></w:sdtContent></w:sdt>"),
    "a field that is no token": _file("<w:p>" + _TEXT % "a" + "</w:p><w:p>" + _FIELD % "STYLEREF x" + '<w:fldSimple w:instr="AUTHOR">' + _TEXT % "Ada" + '</w:fldSimple><w:fldSimple w:instr="REF y">' + _TEXT % "ref" + "</w:fldSimple></w:p>"),
    "a table": _file("<w:tbl><w:tr><w:tc><w:p>" + _TEXT % "cell" + _drawing('r:embed="rI"') + "</w:p></w:tc></w:tr></w:tbl><w:p/>"),
    "a page break": _file("<w:p>" + _TEXT % "a" + '</w:p><w:p><w:r><w:br w:type="page"/></w:r></w:p><w:p>' + _TEXT % "b" + "</w:p>"),
    "a link of the part's own": _file('<w:p><w:hyperlink r:id="rL">' + _TEXT % "site" + "</w:hyperlink></w:p><w:p>" + _TEXT % "b" + "</w:p>", _LINK),
    "one paragraph stays a line": _file("<w:p>" + _TEXT % "a" + "<w:r><w:tab/></w:r>" + _TEXT % "b" + "</w:p><w:p><w:r><w:t> </w:t></w:r></w:p>"),
    "a doctype in the relationships": with_parts(
        _file("<w:p>" + _drawing('r:embed="rI"') + "</w:p>"), {"word/_rels/header1.xml.rels": lambda x: x.replace("<Relationships", "<!DOCTYPE a><Relationships", 1)}
    ),
    "more than the part limit": _file("<w:p>" + _TEXT % "a" + "</w:p><w:p>" + _TEXT % ("x" * 2097152) + "</w:p>"),
}


@pytest.mark.parity
def test_other_producers_bands_read_as_php_reads_them(php_oracle) -> None:
    assert_files_read_alike(FILES)


def test_a_letterhead_reads_as_its_logo_then_its_text() -> None:
    read = last_word.read(FILES["logo before the text"])
    assert read["page"]["header"] == {"blocks": [LOGO, para("Acme")]}
    assert "unrepresented" not in read


def test_a_blocks_band_is_a_part_with_its_own_relationships() -> None:
    raw = last_word.to_bytes(DOCS["logo and address"])
    xml = part(raw, "word/header1.xml")
    assert '<w:tag w:val="lastword:band"/>' in xml and " PAGE " in xml
    assert 'Target="media/image1.png"' in part(raw, "word/_rels/header1.xml.rels")
    assert "image1.png" not in part(raw, "word/_rels/document.xml.rels")
    assert last_word.read(raw)["page"] == DOCS["logo and address"]["page"]


def test_what_a_band_cannot_hold_is_reported_by_place_and_count() -> None:
    read = last_word.read(FILES["vml picture and an object"])
    assert read["page"]["header"] == {"blocks": [para("t")]}
    assert read["unrepresented"] == [{"where": "/page/header", "kind": "image", "count": 2}]
    assert "/page/header: 2 image" in last_word.describe(read)


def test_the_images_of_the_bands_share_one_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    from last_word.writer import template_section

    monkeypatch.setattr(template_section, "MEDIA_TOTAL_LIMIT", len(PNG) * 2)
    # Pictures of other bytes, for the same picture again counts once.
    one, two, three = ({**LOGO, "src": "data:image/png;base64," + base64.b64encode(PNG[:-1] + bytes([i])).decode("ascii")} for i in range(3))
    page = {"header": {"blocks": [one, two, one]}, "footer": {"blocks": [three]}}
    assert [e["path"] for e in last_word.validate(doc(page))] == ["page.footer.blocks[0].src"]
    monkeypatch.setattr(template_section, "MEDIA_LIMIT", len(PNG) - 1)
    assert "is over" in last_word.validate(header(LOGO))[0]["message"]


def test_the_schema_publishes_the_blocks_form() -> None:
    schema = last_word.json_schema()
    page = schema["properties"]["page"]["properties"]
    for key in last_word.Schema.PAGE_BANDS:
        assert page[key]["oneOf"] == [{"$ref": "#/$defs/band"}, {"$ref": "#/$defs/blocksBand"}]
    assert schema["$defs"]["blocksBand"]["additionalProperties"] is False
