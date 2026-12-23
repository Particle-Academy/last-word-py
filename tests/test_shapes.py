"""Shapes and text boxes, floating or in line, and `mc:AlternateContent` (PHP 0.22.0)."""

from __future__ import annotations

import copy
import time
from typing import Any

import last_word
from tests._files import docx, part
from tests._model_parity import assert_files_read_alike, assert_parity

HUGE = 10**30


def para(*runs: Any, **extra: Any) -> dict[str, Any]:
    return {"type": "paragraph", "runs": [{"text": r} if isinstance(r, str) else r for r in runs], **extra}


def shape(**extra: Any) -> dict[str, Any]:
    return {"type": "shape", "widthPx": 240, "heightPx": 96, **extra}


def box(*blocks: Any, **extra: Any) -> dict[str, Any]:
    return shape(**extra, blocks=[para(b) if isinstance(b, str) else b for b in blocks])


def table(*blocks: Any) -> dict[str, Any]:
    return {"type": "table", "rows": [{"cells": [{"blocks": list(blocks)}, {"blocks": []}]}]}


NOTE = {"text": "", "footnote": {"blocks": [para("the note")]}}
PIXEL = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="

RICH_BOX = box(
    {"type": "heading", "level": 2, "runs": [{"text": "Key figures"}]},
    para({"text": "Bold", "bold": True}, {"text": " link", "link": "https://example.com/"}, {"text": "3", "field": "{page}"}),
    {"type": "list", "ordered": True, "items": [{"runs": [{"text": "one"}], "children": [{"runs": [{"text": "in"}]}]}]},
    {"type": "code", "language": "sql", "text": "select 1"},
    {"type": "quote", "blocks": [para("said")]},
    {"type": "image", "src": PIXEL, "widthPx": 10, "heightPx": 10},
    {"type": "hr"},
    table(para("cell")),
    geometry="roundRect",
    fill="#fff4d6",
    outline={"color": "#b7791f", "width": 1.25, "style": "dashed"},
    verticalAlign="middle",
    alt='A "boxed" note & more',
    anchor={"horizontal": {"relativeTo": "margin", "align": "right"}, "vertical": {"offset": -12.5}, "wrap": "tight"},
)

VALID: dict[str, dict[str, Any]] = {
    "plain": {"blocks": [shape(), para("after"), shape(geometry="ellipse", fill="#00FF00")]},
    "line": {"blocks": [shape(geometry="line", heightPx=0, flipV=True, outline={"headEnd": "oval", "tailEnd": "triangle"})]},
    "connector": {"blocks": [shape(geometry="straightConnector1", widthPx=0, heightPx=33.3, flipH=False)]},
    "outlines": {
        "blocks": [
            shape(outline={"style": "none"}),
            shape(outline={"style": "dotted", "width": 100}),
            shape(outline={"color": "#000000", "width": 0.75, "style": "solid", "headEnd": "none"}),
            shape(outline={}),
        ]
    },
    "rich box": {"title": "T", "blocks": [para("before"), RICH_BOX, para("after")]},
    "empty box": {"blocks": [box(), box(table(para("x")))]},
    "every wrap": {
        "blocks": [shape(anchor={"wrap": w}) for w in ("square", "tight", "through", "topAndBottom", "behind", "inFront")]
    },
    "anchors": {
        "blocks": [
            shape(anchor={}),
            shape(anchor={"horizontal": {}, "vertical": {"relativeTo": "page", "align": "bottom"}, "allowOverlap": False}),
            shape(anchor={"horizontal": {"relativeTo": "character", "offset": 1584}, "vertical": {"relativeTo": "line", "offset": 0.33}}),
            shape(anchor={"horizontal": {"align": "inside"}, "vertical": {"relativeTo": "margin", "align": "outside"}}),
        ]
    },
    "in a quote and a cell": {"blocks": [{"type": "quote", "blocks": [box("q")]}, table(box("c"), shape())]},
    "beside a toc": {"blocks": [{"type": "toc"}, {"type": "heading", "level": 1, "runs": [{"text": "H"}]}, box({"type": "heading", "level": 1, "runs": [{"text": "Not listed"}]})]},
    "with a chart": {
        "blocks": [
            {"type": "chart", "option": {"xAxis": {"data": ["a"]}, "yAxis": {}, "series": [{"type": "bar", "data": [1]}]}},
            shape(),
        ]
    },
    "sizes": {"blocks": [shape(widthPx=2112, heightPx=0.5), shape(widthPx=100.7, heightPx=33.33)]},
}

REFUSED: dict[str, dict[str, Any]] = {
    # Valid, but thinner than the two decimals a read keeps.
    "a hairline": {"blocks": [shape(outline={"width": 0.001})]},
    "keys": {
        "blocks": [
            {"type": "shape"},
            shape(widthPx="10", heightPx=None),
            shape(widthPx=-1, heightPx=2113),
            shape(widthPx=0, heightPx=0),
            shape(widthPx=0),
            shape(widthPx=True, heightPx=HUGE),
            shape(geometry="blob", fill="red", flipH=1, flipV="yes", alt=3, verticalAlign="top"),
            shape(geometry=["rect"], fill="#fff", outline=[1], anchor="right"),
            shape(outline={"color": "x", "width": 0, "style": "wavy", "headEnd": "x", "tailEnd": 1, "other": 1, "more": 2}),
            shape(outline={"width": 101}),
            shape(outline={"width": "2"}, fill="#FFFFFF\n"),
            shape(geometry="line", blocks=[para("x")]),
            shape(blocks="text"),
            shape(blocks={"type": "paragraph", "runs": []}),
            box("x", verticalAlign="center"),
        ]
    },
    "anchor": {
        "blocks": [
            shape(anchor=a)
            for a in (
                [1],
                None,
                {"x": 1},
                {"x": 1, "y": 2, "wrap": "none", "allowOverlap": 1},
                {"horizontal": 5, "vertical": [1]},
                {"horizontal": {"relativeTo": "paragraph"}, "vertical": {"relativeTo": "column", "z": 1, "w": 2}},
                {"horizontal": {"offset": 1, "align": "left"}},
                {"horizontal": {"align": "top"}, "vertical": {"align": "top"}},
                {"vertical": {"relativeTo": "paragraph", "align": "bottom"}},
                {"vertical": {"relativeTo": "page", "align": "left"}},
                {"horizontal": {"offset": "12"}, "vertical": {"offset": -1584.1}},
                {"horizontal": {"offset": "far"}, "vertical": {"offset": HUGE}},
                {"horizontal": {"offset": None}, "vertical": {"offset": True}},
            )
        ]
    },
    "content": {
        "blocks": [
            box(
                {"type": "pageBreak"},
                {"type": "toc"},
                {"type": "columnBreak"},
                {"type": "chart", "option": {}},
                para({"text": "b", "bookmark": "b"}, NOTE, {"text": "r", "revision": {"insert": {"id": "a", "author": "A"}}}),
                para("p", revision={"delete": {"id": "b", "author": "A"}}),
                {"type": "list", "items": [{"runs": [{"text": "i", "bookmark": "c"}], "revision": {"insert": {"id": "c", "author": "A"}}, "children": [{"runs": [NOTE]}]}]},
                {"type": "quote", "blocks": [{"type": "toc"}, box("nested")]},
                table({"type": "pageBreak"}, para(NOTE)),
                box("inner", shape()),
                "text",
            )
        ]
    },
    "comment in a box": {
        "blocks": [box(para({"text": "x", "comments": ["c1"]}))],
        "comments": [{"id": "c1", "author": "A", "text": "t"}],
    },
    "elsewhere": {
        "page": {"header": {"blocks": [box("in a header"), {"type": "quote", "blocks": [box("deep", shape())]}]}},
        "blocks": [para({"text": "", "footnote": {"blocks": [box("in a note", table(box("cell")))]}})],
    },
    "coerced": {
        "blocks": [
            shape(blocks="typed text"),
            shape(blocks=""),
            shape(blocks=4),
            shape(geometry="line", blocks="on a line"),
            shape(widthPx="12.5", heightPx="abc", alt=4),
            shape(widthPx=3000, heightPx=0, alt=[1], outline="x"),
            shape(geometry="line", widthPx=0, heightPx=0),
            box("bare", para(NOTE), {"type": "chart", "option": {}}),
            {"type": "quote", "blocks": [box(para(NOTE))]},
        ]
    },
    "link to nothing": {"blocks": [box(para({"text": "go", "link": "#nowhere"}))]},
}


def test_shapes_validate_repair_describe_convert_write_and_read_as_php_does():
    assert_parity(copy.deepcopy({**VALID, **REFUSED}))


def test_the_caps_match_php():
    many = {"blocks": [shape(widthPx=1, heightPx=1) for _ in range(1001)]}
    full = {"blocks": [box(*[para(str(i)) for i in range(503)])]}
    wordy = {"blocks": [box("a" * 20000, "é" * 20000, "end")]}
    single = {"blocks": [box("x" * 32769)]}
    assert_parity({"1001 shapes": many, "503 blocks": full, "40,000 characters": wordy, "one too long": single})


def test_a_text_box_round_trips_to_the_same_bytes():
    for name, doc in VALID.items():
        raw = last_word.to_bytes(doc)
        read = last_word.read(raw)
        assert last_word.validate(read) == [], name
        assert part(last_word.to_bytes(read), "word/document.xml") == part(raw, "word/document.xml"), name


WPS = "http://schemas.microsoft.com/office/word/2010/wordprocessingShape"


def wsp(
    text: str | None = "in the box",
    sp: str = '<a:prstGeom prst="rect"/>',
    frame: str = "inline",
    head: str = '<wp:extent cx="1905000" cy="952500"/>',
    tail: str = "",
    attrs: str = "",
    inner: str | None = None,
) -> str:
    content = inner if inner is not None else f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"
    text_box = "" if text is None else f"<wps:txbx><w:txbxContent>{content}</w:txbxContent></wps:txbx>"
    return (
        f'<w:drawing><wp:{frame} {attrs}>{head}<wp:docPr id="1" name="n" descr="d"/><a:graphic><a:graphicData uri="{WPS}">'
        f"<wps:wsp><wps:spPr>{sp}</wps:spPr>{text_box}{tail}</wps:wsp></a:graphicData></a:graphic></wp:{frame}></w:drawing>"
    )


def p(run: str) -> str:
    return f"<w:p><w:r>{run}</w:r></w:p>"


def t(text: str) -> str:
    return f"<w:t>{text}</w:t>"


def alternate(choice: str, fallback: str | None, requires: str = "wps", attrs: str = "") -> str:
    back = "" if fallback is None else f"<mc:Fallback>{fallback}</mc:Fallback>"
    return f'<mc:AlternateContent><mc:Choice Requires="{requires}" {attrs}>{choice}</mc:Choice>{back}</mc:AlternateContent>'


def vml(tag: str = "rect", style: str = "width:100pt;height:50pt", attrs: str = "", inner: str = "<v:textbox><w:txbxContent><w:p><w:r><w:t>vml</w:t></w:r></w:p></w:txbxContent></v:textbox>") -> str:
    return f'<w:pict><v:{tag} style="{style}" {attrs}>{inner}</v:{tag}></w:pict>'


GEOM = '<a:prstGeom prst="rect"/>'


def _drawingml() -> dict[str, str]:
    axis = '<wp:positionH relativeFrom="{0}">{1}</wp:positionH><wp:positionV relativeFrom="{2}">{3}</wp:positionV>'
    off = "<wp:posOffset>{}</wp:posOffset>".format
    ext = '<wp:extent cx="1905000" cy="952500"/>'
    bodies = {
        "a box": wsp(),
        "no text": wsp(None),
        "unknown preset": wsp(sp='<a:prstGeom prst="gear6"/>'),
        "custom geometry": wsp(sp="<a:custGeom/>"),
        "no properties": f'<w:drawing><wp:inline><a:graphic><a:graphicData uri="{WPS}"><wps:wsp/></a:graphicData></a:graphic></wp:inline></w:drawing>',
        "size from xfrm": wsp(head="", sp='<a:xfrm flipH="1" flipV="true" rot="60"><a:ext cx="95250" cy="0"/></a:xfrm>' + GEOM),
        "half a size": wsp(head='<wp:extent cx="95250"/>', sp='<a:xfrm rot="0"><a:ext cx="1" cy="190500"/></a:xfrm>'),
        "bad size": wsp(head='<wp:extent cx="-5" cy="9999999999999999"/>'),
        "too big": wsp(head='<wp:extent cx="99999999999" cy="12345"/>'),
        "fills": "".join(
            wsp(None, sp=GEOM + f)
            for f in (
                '<a:solidFill><a:srgbClr val="ff8800"/></a:solidFill>',
                '<a:solidFill><a:prstClr val="white"/></a:solidFill>',
                '<a:solidFill><a:prstClr val="red"/></a:solidFill>',
                '<a:solidFill><a:schemeClr val="accent1"/></a:solidFill>',
                "<a:gradFill/>",
                "<a:noFill/>",
                "<a:solidFill/>",
            )
        ),
        "theme style": wsp(tail='<wps:style><a:lnRef idx="2"/><a:fillRef idx="1"/></wps:style>'),
        "zero style": wsp(tail='<wps:style><a:lnRef idx="0"/><a:fillRef idx="0"/></wps:style>'),
        "outlines": "".join(
            wsp(None, sp=GEOM + ln)
            for ln in (
                "<a:ln/>",
                '<a:ln w="0"/>',
                '<a:ln w="9525"><a:solidFill><a:srgbClr val="000000"/></a:solidFill></a:ln>',
                '<a:ln w="25400"><a:solidFill><a:srgbClr val="00ff00"/></a:solidFill><a:prstDash val="lgDash"/><a:tailEnd type="arrow"/><a:headEnd type="none"/></a:ln>',
                '<a:ln w="99999999"><a:gradFill/><a:prstDash val="sysDot"/><a:headEnd type="weird"/></a:ln>',
                '<a:ln w="1x"><a:solidFill><a:schemeClr val="x"/></a:solidFill><a:prstDash val="solid"/></a:ln>',
                '<a:ln w="100"><a:noFill/></a:ln>',
                '<a:ln w="50"/>',
            )
        ),
        "body anchor": wsp(tail='<wps:bodyPr anchor="ctr"/>') + wsp(tail='<wps:bodyPr anchor="b"/>') + wsp(tail='<wps:bodyPr anchor="t"/>'),
        "linked box": wsp(None, tail='<wps:linkedTxbx id="1" seq="1"/>'),
        "a line with text": wsp(sp='<a:prstGeom prst="line"/>', head='<wp:extent cx="9525" cy="952500"/>'),
        "a line of no length": wsp(None, sp='<a:prstGeom prst="line"/>', head='<wp:extent cx="0" cy="0"/>'),
        "another drawing": f'<w:drawing><wp:inline><a:graphic><a:graphicData uri="http://example.com/x"><wps:wsp/></a:graphicData></a:graphic></wp:inline></w:drawing>',
        "text beside it": t("before") + wsp() + t("after"),
        "two in a run": wsp("one") + wsp("two"),
    }
    anchored = {
        "aligned": axis.format("margin", "<wp:align> right </wp:align>", "page", "<wp:align>top</wp:align>") + "<wp:wrapSquare/>",
        "offsets": axis.format("column", off("127000"), "paragraph", off("-63531")) + "<wp:wrapTight/>",
        "far": axis.format("page", off("99999999"), "page", off("-99999999")) + "<wp:wrapThrough/>",
        "not a number": axis.format("character", off("1e5"), "line", off("")) + "<wp:wrapTopAndBottom/>",
        "to a paragraph": axis.format("page", "<wp:align>left</wp:align>", "paragraph", "<wp:align>top</wp:align>") + "<wp:wrapNone/>",
        "unknown base": axis.format("leftMargin", off("0"), "topMargin", "<wp:align>centre</wp:align>") + "<wp:wrapNone/>",
        "nothing": "",
        "percent": axis.format(
            "page",
            '<mc:AlternateContent><mc:Choice Requires="w14"><w14:pctPosHOffset>1</w14:pctPosHOffset></mc:Choice><mc:Fallback><wp:posOffset>12700</wp:posOffset></mc:Fallback></mc:AlternateContent>',
            "page",
            "<x/>",
        ),
    }
    for name, head in anchored.items():
        bodies[f"anchor {name}"] = wsp(frame="anchor", head=head + ext, attrs='behindDoc="0"')
        bodies[f"anchor {name} behind"] = wsp(frame="anchor", head=ext + head, attrs='behindDoc="1" allowOverlap="0"')
    bodies["simple position"] = wsp(frame="anchor", head='<wp:simplePos x="12700" y="z"/>' + ext, attrs='simplePos="1"')
    return bodies


def _vml() -> dict[str, str]:
    place = "position:absolute;width:1in;height:2cm;margin-left:10mm;margin-top:-3pc"
    return {
        "rect": vml(),
        "roundrect": vml("roundrect", "width:96px;height:96", 'fillcolor="#abc" strokecolor="#00ff00" strokeweight="2pt"'),
        "oval": vml("oval", attrs='filled="f" stroked="False" alt="an oval"'),
        "shape": vml("shape", attrs='fillcolor="red" strokecolor="#000000" strokeweight=".75pt"'),
        "a picture": vml("shape", inner='<v:imagedata r:id="rId1"/>'),
        "a picture with text": vml("shape", inner='<v:imagedata r:id="rId1"/><v:textbox/>'),
        "line": vml("line", "", 'from="0,0" to="100pt,1in"', ""),
        "line without ends": vml("line", "", "", ""),
        "line with text": vml("line", "", 'from="1pt" to="10pt,20pt,3"'),
        "group": "<w:pict><v:group><v:rect/></v:group></w:pict>",
        "heavy": vml(attrs='strokeweight="900pt" filled="false"'),
        "sizes": vml(style="WIDTH : 9999999in; height: 1 emu") + vml(style="width:12345678901pt;height:-4pt") + vml(style=";;x;width:0;height:0"),
        "placed": vml(style=place),
        "placed by margins": vml(style=place + ";mso-position-horizontal:RIGHT;mso-position-horizontal-relative:right-margin-area;mso-position-vertical:top;mso-position-vertical-relative:page;z-index:-5"),
        "placed by paragraph": vml(style=place + ";mso-position-horizontal:left;mso-position-horizontal-relative:char;mso-position-vertical:bottom;mso-position-vertical-relative:text;z-index:-x"),
        "placed far": vml(style="position:Absolute;left:99999pt;top:x;mso-position-vertical-relative:line", inner='<w10:wrap xmlns:w10="urn:schemas-microsoft-com:office:word" type="tight"/>', attrs='o:allowoverlap="f"'),
        "many declarations": vml(style="a:b;" * 64 + "width:10pt;height:10pt"),
    }


def _alternate() -> dict[str, str]:
    deep = t("deep")
    for _ in range(12):
        deep = alternate(deep, t("wrong"))
    empty = "<mc:AlternateContent/>"
    return {
        "choice": p(alternate(wsp("choice"), vml())),
        "fallback": p(alternate(t("choice"), vml(), "w14")),
        "both needed": p(alternate(t("choice"), t("fallback"), " wps  wps ")),
        "one unknown": p(alternate(t("choice"), t("fallback"), "wps w14")),
        "undeclared": p(alternate(t("choice"), t("fallback"), "nope")),
        "no requires": p(alternate(t("choice"), t("fallback"), "")),
        "prefix declared here": p(alternate(t("choice"), t("fallback"), "q", f'xmlns:q="{WPS}"')),
        "prefix redeclared": p(alternate(t("choice"), t("fallback"), "wps", 'xmlns:wps="urn:other"')),
        "no branch": p(t("a") + alternate(p(t("one")) + p(t("two")), None, "w14") + t("b")),
        "empty": p(t("a") + empty + t("b")),
        "too deep": p(deep),
        "paragraph level": f"<w:p>{alternate('<w:r><w:t>c</w:t></w:r>', '<w:r><w:t>f</w:t></w:r>')}{alternate('<w:r><w:t>c</w:t></w:r>', None, 'w14')}{empty}</w:p>",
        "block level": alternate(p(t("block choice")), p(t("block fallback"))) + alternate(p(t("c")), p(t("f1")) + p(t("f2")), "w14") + alternate(p(t("text only")), None, "w14") + empty,
        "between list items": f"{p(t('x'))}{alternate(p(t('y')), None, 'w14')}{p(t('z'))}",
        "a field across a branch": f'<w:p><w:r>{alternate(t("c"), t("f"))}<w:t xml:space="preserve"> tail</w:t></w:r></w:p>',
    }


def _contents() -> dict[str, str]:
    nested = wsp(inner=p(t("outer")) + p(wsp("inner")) + p(vml()))
    rich = wsp(
        inner='<w:p><w:bookmarkStart w:id="1" w:name="mark"/><w:r><w:t>marked</w:t></w:r><w:bookmarkEnd w:id="1"/></w:p>'
        '<w:p><w:ins w:id="2" w:author="A"><w:r><w:t>added</w:t></w:r></w:ins><w:del w:id="3" w:author="A"><w:r><w:delText>gone</w:delText></w:r></w:del></w:p>'
        '<w:p><w:r><w:t>one</w:t><w:br w:type="page"/><w:t>two</w:t><w:br w:type="column"/><w:t>three</w:t></w:r></w:p>'
        '<w:p><w:pPr><w:rPr><w:del w:id="4" w:author="A"/></w:rPr></w:pPr><w:r><w:t>joined</w:t></w:r></w:p>'
        "<w:tbl><w:tblGrid><w:gridCol w:w=\"3312\"/></w:tblGrid><w:tr><w:tc><w:p><w:r><w:t>cell</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
    )
    return {
        "nested": p(nested),
        "rich": p(rich) + p(t("next")),
        "in a deletion": f'<w:p><w:del w:id="9" w:author="A"><w:r>{wsp()}{vml()}<w:delText>x</w:delText></w:r></w:del><w:r><w:t>kept</w:t></w:r></w:p>',
        "in a cell": f"<w:tbl><w:tr><w:tc>{p(wsp())}</w:tc></w:tr></w:tbl>",
        "in a list": f'<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr><w:r><w:t>item</w:t>{wsp()}</w:r></w:p>',
        "too much": p(wsp(inner=p(t("a")) * 502)) + p(t("after")),
        "too long": p(wsp(inner=p(t("a" * 30000)) + p(t("b" * 3000)) + p(t("c")))),
        "in a toc": f'<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText> PAGE </w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r>{wsp()}<w:t>3</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>',
    }


def _files() -> dict[str, bytes]:
    out = {f"drawingml {k}": docx(p(v)) for k, v in _drawingml().items()}
    out.update({f"vml {k}": docx(p(v)) for k, v in _vml().items()})
    out.update({f"alternate {k}": docx(v) for k, v in _alternate().items()})
    out.update({f"content {k}": docx(v) for k, v in _contents().items()})
    noted = last_word.to_bytes({"blocks": [para("a", NOTE), para("b", {"text": "", "footnote": {"blocks": [para("second")]}})]})
    from tests._files import with_parts

    def into_box(xml: str) -> str:
        start, end = xml.index("<w:body>") + 8, xml.index("<w:sectPr>")
        ref = '<w:p><w:r><w:t>see</w:t></w:r><w:r><w:footnoteReference w:id="1"/></w:r></w:p>'
        opened = xml.replace("<w:document ", '<w:document xmlns:v="urn:schemas-microsoft-com:vml" ', 1)
        shift = len(opened) - len(xml)
        return opened[: start + shift] + p(vml(inner=f"<v:textbox><w:txbxContent>{ref}</w:txbxContent></v:textbox>")) + opened[start + shift : end + shift] + opened[end + shift :]

    def into_note(xml: str) -> str:
        opened = xml.replace("<w:footnotes ", '<w:footnotes xmlns:v="urn:schemas-microsoft-com:vml" ', 1)
        return opened.replace("the note</w:t></w:r>", "the note</w:t></w:r><w:r>" + vml() + "</w:r>", 1)

    out["a footnote in a box"] = with_parts(noted, {"word/document.xml": into_box})
    out["a box in a footnote"] = with_parts(noted, {"word/footnotes.xml": into_note})
    headed = last_word.to_bytes({"page": {"header": {"left": "HEAD"}}, "blocks": [para("x")]})
    ns = f'<w:hdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" xmlns:wps="{WPS}" xmlns:v="urn:schemas-microsoft-com:vml" xmlns:w14="urn:w14">'
    for name, xml in {
        "band branch": p(t("a") + alternate(t("c"), t("f"))),
        "band without a branch": p(t("a") + alternate(t("c"), None, "w14") + "<mc:AlternateContent/>"),
        "band box": p(t("a") + vml()),
        "band box in a branch": p(alternate(vml(), vml()) + t("a")) + p(t("b")),
        "band block branch": alternate(p(t("c")), p(t("f"))) + alternate(p(t("text only")), None, "w14"),
    }.items():
        out[name] = with_parts(headed, {"word/header1.xml": ns + xml + "</w:hdr>"})
    return out


def test_shapes_other_producers_wrote_read_as_php_reads_them():
    files = _files()
    assert_files_read_alike(files)
    assert_files_read_alike(files, {"preserveTrackedChanges": True})


def test_a_file_with_more_shapes_than_a_document_holds_keeps_their_text():
    assert_files_read_alike({"1002 boxes": docx("".join(p(vml()) for _ in range(1002)))})


def test_one_branch_of_alternate_content_is_read_and_never_both():
    read = last_word.read(docx(p(alternate(wsp("once"), vml()))))
    assert [b["type"] for b in read["blocks"]] == ["shape"]
    assert read["blocks"][0]["blocks"] == [para("once")]


def test_hostile_shapes_read_quickly():
    spaces = " " * 200_000
    files = [
        docx(p(vml(style=f"width:1{spaces}x;height:{spaces}1"))),
        docx(p(vml(style=";" * 200_000))),
        docx(p(alternate(t("c"), t("f"), "wps " * 50_000))),
        docx(p(wsp(inner=p(t("a")) * 20_000))),
    ]
    start = time.perf_counter()
    for raw in files:
        last_word.read(raw)
    assert time.perf_counter() - start < 10
    nested = p(t("core"))
    for _ in range(40):
        nested = p(vml(inner=f"<v:textbox><w:txbxContent>{nested}</w:txbxContent></v:textbox>"))
    assert "core" in str(last_word.read(docx(nested))["blocks"])


def test_shape_inputs_are_not_modified():
    for doc in (*VALID.values(), *REFUSED.values()):
        before = copy.deepcopy(doc)
        last_word.validate_and_repair(doc)
        last_word.validate(doc)
        assert doc == before
