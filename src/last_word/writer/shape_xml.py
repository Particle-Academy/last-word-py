"""The WordprocessingML of one `shape` block: a `w:drawing` holding a `wps:wsp` (the Word
2010 wordprocessingShape namespace) inside `wp:inline` or, with an anchor, `wp:anchor`.
The text box's content arrives already rendered; nothing here reads text.

Every value written is a number computed from validated model values, an enum value the
model allows, or escaped text. No VML fallback (`mc:AlternateContent`) is written: Word
2010 and later, and LibreOffice, read `wps:wsp` itself. Mirrors PHP `Writer\\ShapeXml`.
"""

from __future__ import annotations

from typing import Any

from ..helpers.php import php_int_round
from ..helpers.xml import attr as xml_attr
from ..schema import anchor as anchors
from ..schema import shapes
from ..schema._numbers import finite

NS_WPS = "http://schemas.microsoft.com/office/word/2010/wordprocessingShape"

_EMU_PER_PX = 9525

#: Word's default text box insets: 0.1 inch left and right, 0.05 inch top and bottom.
_INSET_LR = 91440
_INSET_TB = 45720

#: Left and right gap to wrapped text: 0.125 inch, Word's default for a floating object.
_WRAP_GAP = 114300

_DASH = {"dashed": "dash", "dotted": "sysDot"}

#: wp:wrapTight and wp:wrapThrough carry a polygon: the drawing's own rectangle.
_POLYGON = (
    '<wp:wrapPolygon edited="0"><wp:start x="0" y="0"/><wp:lineTo x="0" y="21600"/>'
    '<wp:lineTo x="21600" y="21600"/><wp:lineTo x="21600" y="0"/><wp:lineTo x="0" y="0"/></wp:wrapPolygon>'
)
_WRAPS = {
    "tight": f'<wp:wrapTight wrapText="bothSides">{_POLYGON}</wp:wrapTight>',
    "through": f'<wp:wrapThrough wrapText="bothSides">{_POLYGON}</wp:wrapThrough>',
    "topAndBottom": "<wp:wrapTopAndBottom/>",
    "behind": "<wp:wrapNone/>",
    "inFront": "<wp:wrapNone/>",
}


def inner_twips(shape: dict[str, Any]) -> int:
    """A text box's inner width in twips, for laying out its tables: the box less the insets."""
    px = finite(shape.get("widthPx"))
    return max(1, php_int_round((shapes.DEFAULT_WIDTH_PX if px is None else px) * 15) - 2 * (_INSET_LR // 635))


def drawing(shape: dict[str, Any], content: str | None, doc_pr_id: int, n: int) -> str:
    """The drawing of a valid shape block.

    `content` is the text box's rendered blocks, or None for a shape without text;
    `doc_pr_id` the package-unique drawing id; `n` the shape's number, which is its name
    and its stacking order when it floats.
    """
    geometry = shape["geometry"] if shape.get("geometry") in shapes.GEOMETRIES else "rect"
    cx, cy = _emu(shape.get("widthPx"), shapes.DEFAULT_WIDTH_PX), _emu(shape.get("heightPx"), shapes.DEFAULT_HEIGHT_PX)
    alt = shape.get("alt")
    descr = f' descr="{xml_attr(alt)}"' if isinstance(alt, str) and alt != "" else ""
    doc_pr = f'<wp:docPr id="{doc_pr_id}" name="{"Shape" if content is None else "Text Box"} {n}"{descr}/>'

    flip = "".join(f' {flag}="1"' for flag in ("flipH", "flipV") if shape.get(flag) is True)
    fill = shape.get("fill")
    outline = shape.get("outline")
    wsp = (
        f'<wps:wsp xmlns:wps="{NS_WPS}">'
        + ("<wps:cNvSpPr/>" if content is None else '<wps:cNvSpPr txBox="1"/>')
        + "<wps:spPr>"
        f'<a:xfrm{flip}><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        f'<a:prstGeom prst="{geometry}"><a:avLst/></a:prstGeom>'
        + (f'<a:solidFill><a:srgbClr val="{fill[1:].upper()}"/></a:solidFill>' if shapes.is_hex(fill) else "<a:noFill/>")  # type: ignore[index]
        + _outline(outline if isinstance(outline, dict) else {})
        + "</wps:spPr>"
    )
    if content is None:
        wsp += "<wps:bodyPr/>"
    else:
        vertical = {"middle": "ctr", "bottom": "b"}.get(str(shape.get("verticalAlign")), "t")
        wsp += (
            f"<wps:txbx><w:txbxContent>{content}</w:txbxContent></wps:txbx>"
            f'<wps:bodyPr rot="0" vert="horz" wrap="square" lIns="{_INSET_LR}" tIns="{_INSET_TB}" rIns="{_INSET_LR}" '
            f'bIns="{_INSET_TB}" anchor="{vertical}" anchorCtr="0"><a:noAutofit/></wps:bodyPr>'
        )
    wsp += "</wps:wsp>"
    graphic = f'<a:graphic><a:graphicData uri="{NS_WPS}">{wsp}</a:graphicData></a:graphic>'
    extent = f'<wp:extent cx="{cx}" cy="{cy}"/><wp:effectExtent l="0" t="0" r="0" b="0"/>'

    if not isinstance(shape.get("anchor"), (dict, list)):
        return (
            '<w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0">'
            f"{extent}{doc_pr}<wp:cNvGraphicFramePr/>{graphic}</wp:inline></w:drawing>"
        )

    anchor = anchors.full(shape["anchor"] or {})
    wrap = anchor["wrap"]
    gap = _WRAP_GAP if wrap in ("square", "tight", "through") else 0
    return (
        f'<w:drawing><wp:anchor distT="0" distB="0" distL="{gap}" distR="{gap}" simplePos="0" relativeHeight="{n}" '
        f'behindDoc="{int(wrap == "behind")}" locked="0" layoutInCell="1" allowOverlap="{int(anchor["allowOverlap"])}">'
        '<wp:simplePos x="0" y="0"/>'
        + _position("H", anchor["horizontal"])
        + _position("V", anchor["vertical"])
        + extent
        + _WRAPS.get(wrap, '<wp:wrapSquare wrapText="bothSides"/>')
        + f"{doc_pr}<wp:cNvGraphicFramePr/>{graphic}</wp:anchor></w:drawing>"
    )


def _position(hv: str, axis: dict[str, Any]) -> str:
    # Validation has already refused anything else; these checks keep the markup closed
    # even for a caller that skipped it.
    if hv == "H":
        from_, aligns, default = anchors.HORIZONTAL_FROM, anchors.HORIZONTAL_ALIGN, anchors.DEFAULT_HORIZONTAL
    else:
        from_, aligns, default = anchors.VERTICAL_FROM, anchors.VERTICAL_ALIGN, anchors.DEFAULT_VERTICAL
    relative = axis["relativeTo"] if axis["relativeTo"] in from_ else default["relativeTo"]
    if axis.get("align") in aligns:
        inner = f"<wp:align>{axis['align']}</wp:align>"
    else:
        offset = max(-anchors.MAX_OFFSET, min(anchors.MAX_OFFSET, finite(axis.get("offset")) or 0.0))
        inner = f"<wp:posOffset>{php_int_round(offset * anchors.EMU_PER_PT)}</wp:posOffset>"
    return f'<wp:position{hv} relativeFrom="{relative}">{inner}</wp:position{hv}>'


def _outline(outline: dict[str, Any]) -> str:
    style = outline["style"] if outline.get("style") in shapes.OUTLINE_STYLES else "solid"
    if style == "none":
        return "<a:ln><a:noFill/></a:ln>"
    width = finite(outline.get("width"))
    w = php_int_round((shapes.DEFAULT_OUTLINE_WIDTH if width is None else width) * anchors.EMU_PER_PT)
    color = outline["color"] if shapes.is_hex(outline.get("color")) else shapes.DEFAULT_OUTLINE_COLOR
    xml = f'<a:ln w="{max(1, w)}"><a:solidFill><a:srgbClr val="{color[1:].upper()}"/></a:solidFill>'
    if style in _DASH:
        xml += f'<a:prstDash val="{_DASH[style]}"/>'
    for end in ("headEnd", "tailEnd"):
        kind = outline.get(end)
        if kind in shapes.LINE_ENDS and kind != "none":
            xml += f'<a:{end} type="{kind}"/>'
    return xml + "</a:ln>"


def _emu(px: Any, default: int) -> int:
    number = finite(default if px is None else px) or 0.0
    return max(0, php_int_round(min(shapes.MAX_EXTENT_PX, number) * _EMU_PER_PX))
