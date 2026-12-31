"""Writing onto a house template: `template`, `template_parts`, `template_first_page_only`.

PHP's `TemplateBindingTest` (last-word#3), `LetterheadTemplateTest` (last-word#5) and the
`templateFirstPageOnly` cases of `FirstPageBandsTest`, compared rather than transcribed:
every document here is written onto every template by both engines, and every part must be
the same bytes, or both must refuse with the same message. The letterhead is authored by
`letterhead()`, never a customer's file.
"""

from __future__ import annotations

import base64
import io
import random
import itertools
import time
import zipfile
from pathlib import Path
from typing import Any

import pytest

import last_word
from last_word.archive.part_xml import MAX_DEPTH
from tests import _oracle

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
PNG = b"\x89PNG\r\n\x1a\n" + b"logo bytes"
PNG_DOC = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
ALL = ["styles", "headers", "footers", "page"]


def rels(*rows: tuple[str, str, str, bool]) -> str:
    out = "".join(
        f'<Relationship Id="{rid}" Type="{R}/{kind}" Target="{target}"' + (' TargetMode="External"' if external else "") + "/>"
        for rid, kind, target, external in rows
    )
    return f'{XML}<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{out}</Relationships>'


def part(kind: str, body: str) -> str:
    return (
        f'{XML}<w:{kind} xmlns:w="{W}" xmlns:r="{R}" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
        ' xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" xmlns:v="urn:schemas-microsoft-com:vml">'
        f"{body}</w:{kind}>"
    )


def text(words: str) -> str:
    return f"<w:p><w:r><w:t>{words}</w:t></w:r></w:p>"


def style(style_id: str) -> str:
    return f'<w:style w:type="paragraph" w:styleId="{style_id}"><w:name w:val="{style_id}"/></w:style>'


STYLES = f'{XML}<w:styles xmlns:w="{W}">' + "".join(map(style, ("Normal", "Title", "Heading1", "Quote", "House&amp;Note"))) + "</w:styles>"
THEME = f'{XML}<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="House"/>'
LOGO = '<w:p><w:r><w:drawing><wp:inline><wp:docPr id="7" name="Logo"/><a:blip r:embed="rId1"/></wp:inline></w:drawing></w:r></w:p>'
SIZE = '<w:pgSz w:w="11000" w:h="15000"/><w:pgMar w:top="2600" w:right="1000" w:bottom="-1500" w:left="1100" w:header="400" w:footer="300" w:gutter="90"/>'
REFS = '<w:headerReference w:type="default" r:id="rId8"/><w:footerReference r:id="rId9"/>'


def letterhead(sect: str = REFS + SIZE, header: str = LOGO + text("ACME LETTERHEAD"), header_rels: str | None = None, doc_rels: tuple = (), **parts: Any) -> bytes:
    """A letterhead `.docx`: `sect` is the body's section, `parts` replaces or adds a
    package part by name (None drops it)."""
    package: dict[str, Any] = {
        "[Content_Types].xml": f'{XML}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
        "word/document.xml": f'{XML}<w:document xmlns:w="{W}" xmlns:r="{R}"><w:body>{text("Sample letter, never taken.")}<w:sectPr>{sect}</w:sectPr></w:body></w:document>',
        "word/_rels/document.xml.rels": rels(("rId8", "header", "header1.xml", False), ("rId9", "footer", "footer1.xml", False), *doc_rels),
        "word/header1.xml": part("hdr", header),
        "word/_rels/header1.xml.rels": header_rels or rels(("rId1", "image", "media/image1.png", False)),
        "word/footer1.xml": part("ftr", '<w:p><w:hyperlink r:id="rId1"><w:r><w:t>example.com</w:t></w:r></w:hyperlink></w:p>'),
        "word/_rels/footer1.xml.rels": rels(("rId1", "hyperlink", "https://example.com/?a=1&amp;b='2'", True)),
        "word/media/image1.png": PNG,
        "word/styles.xml": STYLES,
        "word/theme/theme1.xml": THEME,
        **parts,
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in package.items():
            if data is not None:
                archive.writestr(name, data)
    return buffer.getvalue()


def media(name: str, data: bytes | None, target: str | None = None) -> bytes:
    """The letterhead with its logo stored as `name`."""
    return letterhead(header_rels=rels(("rId1", "image", target or f"media/{name}", False)), **{"word/media/image1.png": None, f"word/media/{name}": data})


def header_with(body: str) -> bytes:
    return letterhead(header=LOGO + body)


def field(*instruction: str, end: bool = True) -> str:
    pieces = "".join(f"<w:r><w:instrText>{one}</w:instrText></w:r>" for one in instruction)
    return f'<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r>{pieces}' + ('<w:r><w:fldChar w:fldCharType="end"/></w:r>' if end else "") + "</w:p>"


THREE = dict(
    sect='<w:headerReference w:type="even" r:id="rId11"/><w:headerReference w:type="first" r:id="rId10"/>' + REFS + SIZE + "<w:titlePg/>",
    doc_rels=(("rId10", "header", "header2.xml", False), ("rId11", "header", "header3.xml", False)),
    **{
        "word/header2.xml": part("hdr", text("ACME FIRST PAGE")),
        "word/header3.xml": part("hdr", text("ACME EVEN PAGE")),
        "word/settings.xml": f'{XML}<w:settings xmlns:w="{W}"><w:evenAndOddHeaders/></w:settings>',
    },
)

TEMPLATES = {
    "a letterhead": letterhead(),
    "first and even headers": letterhead(**THREE),
    "first header, titlePg off": letterhead(**{**THREE, "sect": THREE["sect"].replace("<w:titlePg/>", '<w:titlePg w:val="0"/>')}),
    "its own last-word file": last_word.to_bytes({"page": {"firstHeader": {"left": "One"}, "header": {"left": "Rest"}, "size": "a4", "orientation": "landscape"}, "blocks": []}),
    "no section, theme or footer": letterhead(**{"word/theme/theme1.xml": None, "word/document.xml": f'{XML}<w:document xmlns:w="{W}"><w:body><w:p/></w:body></w:document>'}),
}

BODY = [
    {"type": "heading", "level": 3, "runs": [{"text": "A level the template omits"}]},
    {"type": "paragraph", "runs": [{"text": "code", "code": True}, {"text": "", "footnote": {"blocks": [{"type": "paragraph", "runs": [{"text": "n"}]}]}}]},
    {"type": "image", "src": f"data:image/png;base64,{PNG_DOC}", "widthPx": 40, "heightPx": 40},
    {"type": "chart", "option": {"xAxis": {"data": ["a"]}, "series": [{"type": "bar", "data": [1]}]}},
    {"type": "shape", "widthPx": 60, "heightPx": 40, "blocks": [{"type": "paragraph", "runs": [{"text": "box"}]}]},
    {"type": "table", "rows": [{"cells": [{"blocks": [{"type": "paragraph", "runs": [{"text": word}]}]} for word in "ab"]}]},
]
BREAK = {"type": "pageBreak", "page": {"orientation": "landscape"}}
DOCS: dict[str, dict[str, Any]] = {
    "plain": {"title": "Quote 42", "blocks": BODY},
    "own header": {"page": {"header": {"right": "Page {page}"}}, "blocks": BODY},
    "own first header": {"page": {"firstHeader": {"left": "Our own cover"}}, "blocks": BODY},
    "own empty first and even": {"page": {"firstHeader": {}, "evenFooter": {"left": "Even"}}, "blocks": BODY},
    "own page": {"page": {"size": "a4", "orientation": "landscape", "margins": {"top": 36, "header": 10}, "columns": {"count": 2, "widths": [250, 200]}}, "blocks": BODY},
    "later stretches": {
        "page": {"footer": {"left": "Ours"}},
        "blocks": [*BODY, BREAK, {"type": "paragraph", "runs": [{"text": "two"}]}, {"type": "pageBreak", "page": {"header": {}}}, {"type": "paragraph", "runs": [{"text": "three"}]}, {"type": "pageBreak", "page": {"evenHeader": {"left": "E"}, "header": {"left": "Four"}}}],
    },
    "stretches keep the template": {"blocks": [{"type": "paragraph", "runs": [{"text": "one"}]}, BREAK, {"type": "paragraph", "runs": [{"text": "two"}]}, {"type": "pageBreak", "page": {"firstHeader": {"left": "F"}}}]},
}
OPTIONS: list[dict[str, Any]] = [
    {},
    {"templateParts": ALL},
    {"templateParts": ALL, "templateFirstPageOnly": True},
    {"templateParts": ["footers", "headers", "headers"], "templateFirstPageOnly": False},
    {"templateParts": ["page"], "templateFirstPageOnly": True},
]


def ours(doc: dict[str, Any], template: Any, options: dict[str, Any]) -> bytes:
    named = {"templateParts": "template_parts", "templateFirstPageOnly": "template_first_page_only"}
    return last_word.to_bytes(doc, template=template, **{named[key]: value for key, value in options.items()})


def compare(cases: dict[str, tuple[dict[str, Any], bytes, dict[str, Any]]]) -> tuple[list[str], int]:
    """(disagreements with PHP, how many both refused)."""
    calls = [{"fn": "write", "doc": doc, "write": {"template": base64.b64encode(raw).decode("ascii"), **options}} for doc, raw, options in cases.values()]
    out, refused = [], 0
    for (name, (doc, raw, options)), php in zip(cases.items(), _oracle.php_ops(calls), strict=True):
        try:
            mine: Any = _oracle.parts(ours(doc, raw, options))
        except last_word.TemplateException as error:
            refused += 1
            if (php.get("error"), php.get("message")) != ("LastWord\\Exceptions\\TemplateException", str(error)):
                out.append(f"{name}: refused ({error}); PHP: {str(php)[:200]}")
            continue
        if "base64" not in php:
            out.append(f"{name}: written; PHP: {php}")
            continue
        theirs = _oracle.parts(base64.b64decode(php["base64"]))
        if list(mine) != list(theirs):
            out.append(f"{name}: {list(mine)} is not PHP's {list(theirs)}")
        out += [f"{name}: {part}\n  {mine[part][:3000]!r}\n  {theirs[part][:3000]!r}" for part in mine if not part.endswith(".xlsx") and mine[part] != theirs.get(part)]
    return out, refused


def test_every_document_on_every_template_writes_php_s_parts():
    cases = {
        f"{doc} / {template} / {options}": (DOCS[doc], TEMPLATES[template], options)
        for doc, template, options in itertools.product(DOCS, TEMPLATES, OPTIONS)
    }
    found, refused = compare(cases)
    assert not found, f"{len(found)} of {len(cases)}:\n" + "\n".join(found[:4])
    assert refused == 0


#: Letterheads PHP refuses to carry. `template_parts` is every part.
HOSTILE = {
    "DOCTYPE in the header": letterhead(**{"word/header1.xml": part("hdr", LOGO).replace("?>", '?><!DOCTYPE w:hdr [<!ENTITY e SYSTEM "file:///etc/passwd">]>', 1)}),
    "DOCTYPE in the document": letterhead(**{"word/document.xml": '<!DOCTYPE w:document [<!ENTITY x "x">]>' + f'<w:document xmlns:w="{W}"/>'}),
    "DOCTYPE in the header rels": letterhead(header_rels=rels().replace("?>", "?><!DOCTYPE Relationships>", 1)),
    "DOCTYPE in the settings": letterhead(**{"word/settings.xml": "<!DOCTYPE x><x/>"}),
    "DOCTYPE in the styles": letterhead(**{"word/styles.xml": STYLES.replace("?>", "?><!DOCTYPE x>", 1)}),
    "DOCTYPE in the theme": letterhead(**{"word/theme/theme1.xml": "<!DOCTYPE x>" + THEME}),
    "malformed header": letterhead(**{"word/header1.xml": "<w:hdr"}),
    "header nested too deep": header_with("<w:p>" * MAX_DEPTH + "</w:p>" * MAX_DEPTH),
    "a footer where a header should be": letterhead(**{"word/header1.xml": part("ftr", LOGO)}),
    "no header part": letterhead(**{"word/header1.xml": None}),
    "no document": letterhead(**{"word/document.xml": None}),
    "no styles": letterhead(**{"word/styles.xml": None}),
    "oversized header": header_with(f"<!--{'x' * 2100000}-->"),
    "oversized relationships": letterhead(header_rels=rels() + f"<!--{'x' * 2100000}-->"),
    "externally linked image": letterhead(header_rels=rels(("rId1", "image", "http://example.com/logo.png", True))),
    "javascript link": letterhead(header_rels=rels(("rId1", "hyperlink", "javascript:alert(1)", True))),
    "SVG logo": media("image1.svg", b"<svg/>"),
    "SVG named .png": media("image1.png", b"<svg/>"),
    "logo missing": media("image1.png", None, "media/none.png"),
    "logo without an extension": media("logo", PNG),
    "target out of the package": media("image1.png", PNG, "../../media/image1.png"),
    "target with a scheme": media("image1.png", PNG, "file:///c:/logo.png"),
    "encoded backslash target": media("image1.png", PNG, "media%5Cimage1.png"),
    "empty target": letterhead(header_rels=rels(("rId1", "image", "", False))),
    "OLE object": letterhead(header_rels=rels(("rId1", "oleObject", "embeddings/ole.bin", False))),
    "INCLUDEPICTURE split across runs": header_with(field(" INCLUDE", 'PICTURE "http://example.com/x.png" ')),
    "field that never ends": header_with(field(" link Excel.Sheet ", end=False)),
    "DDE in a simple field": header_with('<w:p><w:fldSimple w:instr=" DDEAUTO cmd "/></w:p>'),
    "VML image with a URL": header_with('<w:p><w:r><w:pict><v:imagedata src=" HTTP://example.com/x.png"/></w:pict></w:r></w:p>'),
    "VML image on a share": header_with('<w:p><w:r><w:pict><v:imagedata href="\\\\host\\x.png"/></w:pict></w:r></w:p>'),
    "undeclared relationship": header_with('<w:p><w:hyperlink r:id="rId99"/></w:p>'),
    "repeated relationship id": letterhead(header_rels=rels(("rId1", "image", "media/image1.png", False), ("rId1", "image", "media/image1.png", False))),
    "header reference naming a footer": letterhead(sect='<w:headerReference r:id="rId9"/>'),
    "header reference naming nothing": letterhead(sect='<w:headerReference r:id="rId70"/>'),
    "header reference of an unknown type": letterhead(sect='<w:headerReference w:type="odd" r:id="rId8"/>'),
    "not an archive": b"PK\x03\x04 but not really",
    "not a package or a path": b"not-a-package",
}

#: Odd ones PHP carries.
CARRIED = {
    "each kind of picture": [
        media("a.gif", b"GIF89a"), media("a.JPG", b"\xff\xd8\xff"), media("a.jpeg", b"\xff\xd8\xff"), media("a.bmp", b"BM"),
        media("a.tif", b"II*\0"), media("a.tiff", b"MM\0*"), media("a.emf", b"\1\0\0\0" + b"\0" * 36 + b" EMF"),
        media("a.wmf", b"\xd7\xcd\xc6\x9a"), media("b.wmf", b"\2\0\x09\0"),
    ],
    "targets": [media("a b.png", PNG, "media/a%20b.png"), media("a.png", PNG, "/word/media/a.png"), media("a.png", PNG, "./x/../media//a.png")],
    "geometry out of range": [
        letterhead(sect=REFS + '<w:pgSz w:w="99999" w:h="15000" w:orient="landscape"/><w:pgMar w:top="-99999" w:right="-1" w:left="1.5"/>'),
        letterhead(sect=REFS + '<w:pgSz w:w="15000" w:h="11000"/>'),
        letterhead(sect=REFS + '<w:pgSz w:w="11000" w:h="15000" w:orient="landscape"/>'),
    ],
    "the same part twice, and a type twice": [letterhead(sect=REFS + '<w:headerReference w:type="first" r:id="rId8"/><w:headerReference w:type="default" r:id="rId9x"/>'.replace("rId9x", "rId8") + "<w:titlePg/>")],
    "a field that fetches nothing": [header_with(field(" PAGE ")), header_with(field(" LINKED ", end=False))],
    "a style id in entities": [letterhead(**{"word/styles.xml": f'<w:styles xmlns:w="{W}"><w:style w:styleId="&#72;eading3"/><w:style w:styleId="CodeBlock" w:x="1"/><w:stylesheet w:styleId="InlineCode"/></w:styles>'})],
    "a header at the package root": [
        letterhead(header=text("x"), header_rels="", **{
            "word/_rels/document.xml.rels": rels(("rId8", "header", "/header9.xml", False), ("rId9", "footer", "footer1.xml", False)),
            "header9.xml": part("hdr", text("root")),
        })
    ],
}


@pytest.mark.parametrize("first_only", [False, True])
def test_a_template_php_refuses_is_refused_with_the_same_message(first_only: bool):
    doc = DOCS["plain"]
    options = {"templateParts": ALL, "templateFirstPageOnly": first_only}
    found, refused = compare({name: (doc, raw, options) for name, raw in HOSTILE.items()})
    assert not found, "\n".join(found[:6])
    # Only the default part is read for a first-page letterhead, and never the settings.
    assert refused == len(HOSTILE) - (1 if first_only else 0)


def test_an_odd_template_php_carries_is_carried():
    doc = DOCS["plain"]
    found, refused = compare({f"{name} {n}": (doc, raw, {"templateParts": ALL}) for name, group in CARRIED.items() for n, raw in enumerate(group)})
    assert not found, "\n".join(found[:6])
    assert refused == 0


def test_a_hostile_section_cannot_fail_the_look():
    data = last_word.to_bytes(DOCS["plain"], template=HOSTILE["externally linked image"])
    assert "word/header1.xml" not in _oracle.parts(data)


@pytest.mark.parametrize("parts", [["styles", "header"], "headers", [], ["styles", 1], {"0": "styles"}])
def test_an_unknown_part_name_is_refused(parts: Any):
    with pytest.raises(last_word.TemplateException, match="template_parts"):
        last_word.to_bytes({"blocks": []}, template=letterhead(), template_parts=parts)


def test_the_options_are_checked_and_a_blank_template_is_no_template(tmp_path: Path):
    doc = DOCS["plain"]
    plain = last_word.to_bytes(doc)
    for blank in (None, "", b""):
        assert last_word.to_bytes(doc, template=blank, template_parts=["nope"], template_first_page_only="x") == plain
    with pytest.raises(last_word.TemplateException, match="template_first_page_only must be true or false"):
        last_word.to_bytes(doc, template=letterhead(), template_first_page_only=1)
    with pytest.raises(last_word.TemplateException, match="raw bytes or a filesystem path"):
        last_word.to_bytes(doc, template=42)
    with pytest.raises(last_word.TemplateException, match="nor a readable file path"):
        last_word.to_bytes(doc, template=str(tmp_path / "none.dotx"))
    (tmp_path / "house.dotx").write_bytes(letterhead())
    onto = last_word.to_bytes(doc, template=letterhead(), template_parts=ALL)
    assert onto != plain
    for path in (tmp_path / "house.dotx", str(tmp_path / "house.dotx")):
        assert last_word.to_bytes(doc, template=path, template_parts=ALL) == onto
    last_word.write(doc, tmp_path / "out.docx", template=letterhead(), template_parts=ALL)
    assert (tmp_path / "out.docx").read_bytes() == onto


def test_the_letterhead_reads_back_and_nothing_of_its_body_travels():
    data = last_word.to_bytes(DOCS["plain"], template=letterhead(), template_parts=ALL)
    parts = _oracle.parts(data)
    assert parts["word/header1.xml"] == part("hdr", LOGO + text("ACME LETTERHEAD")).encode()
    assert parts["word/media/template1.png"] == PNG and parts["word/media/image1.png"] == base64.b64decode(PNG_DOC)
    assert b'<wp:docPr id="8"' in parts["word/document.xml"]
    assert not any(b"never taken" in raw for raw in parts.values())
    assert "ACME LETTERHEAD" in str(last_word.read(data)["page"]["header"])


@pytest.mark.parametrize(
    ("name", "xml", "what"),
    [
        ("word/header1.xml", part("hdr", "<q:p/>"), "header"),
        ("word/header1.xml", part("hdr", '<w:p q:id="1"/>'), "header"),
        ("word/header1.xml", part("hdr", f'<w:p xmlns:x="{W}" w:id="1" x:id="2"/>'), "header"),
        ("word/footer1.xml", part("ftr", "<w:p>"), "footer"),
        ("word/styles.xml", STYLES.replace("</w:styles>", "<q:style/></w:styles>"), "styles"),
        ("word/styles.xml", f'<w:styles xmlns:w="{W}"><w:style></w:styles>', "styles"),
        ("word/styles.xml", f'<w:styles xmlns:w="{W}">', "styles"),
        ("word/styles.xml", f'<w:styles xmlns:w="{W}"><w:style w:x="1" w:x="2"/></w:styles>', "styles"),
        ("word/theme/theme1.xml", "<a:theme/>", "theme"),
    ],
)
def test_a_carried_part_that_is_not_well_formed_is_refused(name: str, xml: str, what: str):
    with pytest.raises(last_word.TemplateException, match=f"The template's {what} part is not well-formed XML."):
        last_word.to_bytes(DOCS["plain"], template=letterhead(**{name: xml}), template_parts=ALL)


def test_the_logo_of_a_header_at_the_package_root_is_carried():
    raw = letterhead(header_rels="", **{
        "word/_rels/document.xml.rels": rels(("rId8", "header", "/header9.xml", False), ("rId9", "footer", "footer1.xml", False)),
        "header9.xml": part("hdr", LOGO),
        "_rels/header9.xml.rels": rels(("rId1", "image", "media/logo.png", False)),
        "media/logo.png": PNG,
    })
    assert _oracle.parts(last_word.to_bytes(DOCS["plain"], template=raw, template_parts=ALL))["word/media/template1.png"] == PNG


def test_a_style_is_known_by_its_id_however_it_is_written():
    styles = f"<w:styles xmlns:w='{W}'><w:style w:type='paragraph' w:styleId='Heading1'/><!-- <w:style w:styleId=\"Heading2\"/> --></w:styles>"
    doc = {"blocks": [{"type": "heading", "level": n, "runs": [{"text": "h"}]} for n in (1, 2)]}
    out = _oracle.parts(last_word.to_bytes(doc, template=letterhead(**{"word/styles.xml": styles})))["word/styles.xml"].decode()
    assert out.count('w:styleId="Heading1"') == 0 and out.count('w:styleId="Heading2"') == 2


@pytest.mark.parametrize(
    "body",
    [
        field("INCLUDE", "PICTURE x"),
        '<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText>INCLUDE<w:instrText>TEXT x</w:instrText></w:instrText></w:r></w:p>',
        f"<w:p><w:r><w:t>{field('LINK x')}</w:t></w:r></w:p>",
        f"<w:p><w:r><w:instrText>{field('LINK x')}</w:instrText></w:r></w:p>",
        '<w:p><w:r><w:fldChar w:fldCharType="begin"/><w:instrText>' + "a " * 50 + 'INCLUDEPICT</w:instrText><w:fldChar w:fldCharType="separate"/><w:instrText>URE x</w:instrText><w:fldChar w:fldCharType="end"/></w:r></w:p>',
    ],
)
def test_a_field_that_fetches_is_refused_however_its_instruction_is_split(body: str):
    with pytest.raises(last_word.TemplateException, match="pulls content in"):
        last_word.to_bytes(DOCS["plain"], template=header_with(body), template_parts=ALL)


def test_a_word_that_ends_like_a_fetching_field_is_not_one():
    instruction = "X" * 40 + "LINK"
    mark = '<w:fldChar w:fldCharType="separate"/>'
    body = f'<w:p><w:r><w:fldChar w:fldCharType="begin"/><w:instrText>{instruction}</w:instrText>{mark}<w:instrText> y</w:instrText>{mark}</w:r></w:p>'
    last_word.to_bytes(DOCS["plain"], template=header_with(body), template_parts=ALL)


def test_the_media_of_a_letterhead_is_limited(monkeypatch: pytest.MonkeyPatch):
    from last_word.writer import template_section

    assert (template_section.MEDIA_LIMIT, template_section.MEDIA_TOTAL_LIMIT) == (16 * 2**20, 32 * 2**20)

    def write(*sizes: int) -> None:
        noise = random.Random(1).randbytes(4096)  # an archive that packs too well is refused first
        logos = {f"word/media/{n}.png": (PNG + noise * (size // 4096))[:size] for n, size in enumerate(sizes)}
        header_rels = rels(*((f"rId{n + 1}", "image", f"media/{n}.png", False) for n in range(len(sizes))))
        last_word.to_bytes({"blocks": []}, template=letterhead(header_rels=header_rels, **logos), template_parts=ALL)

    mib = 2**20
    write(16 * mib, 16 * mib)
    for sizes in ((16 * mib + 1,), (16 * mib, 16 * mib, len(PNG))):
        with pytest.raises(last_word.TemplateException, match="exceed the size limit"):
            write(*sizes)


def _many_styles_template() -> bytes:
    return letterhead(**{"word/styles.xml": f'<w:styles xmlns:w="{W}">' + '<w:style w:styleId="a"/>' * 100000 + "</w:styles>"})


def test_the_style_performance_fixture_is_refused_at_the_default_budget():
    with pytest.raises(last_word.TemplateException) as caught:
        last_word.to_bytes({"blocks": []}, template=_many_styles_template(), template_parts=ALL)
    cause = caught.value.__cause__
    assert isinstance(cause, last_word.ArchiveRefused)
    assert (cause.reason, cause.limit, cause.max, cause.actual) == ("archive_limit", "maxStyles", 100000, 100001)


def test_hostile_instructions_and_styles_cost_linear_time():
    def seconds(raw: bytes, **limits: int) -> float:
        started = time.perf_counter()
        last_word.to_bytes({"blocks": []}, template=raw, template_parts=ALL, **limits)
        return time.perf_counter() - started

    marks = lambda n: '<w:p><w:r><w:fldChar w:fldCharType="begin"/>' + '<w:instrText>abcdefgh </w:instrText><w:fldChar w:fldCharType="separate"/>' * n + "</w:r></w:p>"  # noqa: E731
    deep = "<w:instrText>" * 240 + "x" * 500000 + "</w:instrText>" * 240
    for raw in (
        header_with(marks(20000)),
        header_with(f'<w:p><w:r><w:fldChar w:fldCharType="begin"/>{deep}</w:r></w:p>'),
    ):
        assert seconds(raw) < 10
    # The root plus 100,000 definitions exceed the default. Keep the same
    # hostile workload and original time assertion through a trusted override.
    assert seconds(_many_styles_template(), max_styles=200000) < 10
