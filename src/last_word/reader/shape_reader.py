"""A shape's own properties, read from its markup into the model's `shape` block: a
DrawingML `wps:wsp` in its `wp:inline` / `wp:anchor` frame, or a VML shape (`v:rect`,
`v:roundrect`, `v:oval`, `v:line`, `v:shape`) from a `w:pict`. Its text box content is NOT
read here: the caller gets the `w:txbxContent` element back and reads it as blocks.

Nothing in the markup is trusted to be in range. Every number is matched digit by digit
before it is cast (at most 15 digits), and every value outside what the model holds becomes
the nearest one it does, with a note. A note is a report kind, never document text.

Also the branch choice for `mc:AlternateContent`: the first `mc:Choice` whose `Requires`
names only namespaces this reader understands, else `mc:Fallback`. Mirrors PHP
`Reader\\ShapeReader`.
"""

from __future__ import annotations

import re
from typing import Any
from xml.etree import ElementTree as ET

from ..archive.part_xml import REQUIRED_NAMESPACES
from ..helpers.php import php_int_round, php_round, php_trim
from ..schema import anchor as anchors
from ..schema import shapes
from ..schema.run_walk import ascii_lower
from ..writer.shape_xml import NS_WPS

NS_VML = "urn:schemas-microsoft-com:vml"
_NS_OFFICE = "urn:schemas-microsoft-com:office:office"

#: Namespaces whose `mc:Choice` this reader takes over the fallback.
_UNDERSTOOD = frozenset({NS_WPS})

#: VML shape elements read as shapes, and the geometry each is.
_VML_SHAPES = {f"{{{NS_VML}}}{tag}": geometry for tag, geometry in (
    ("rect", "rect"), ("roundrect", "roundRect"), ("oval", "ellipse"), ("line", "line"), ("shape", "rect"),
)}  # fmt: skip

_EMU_PER_PX = 9525

#: At most this many declarations of a VML `style` are looked at.
_MAX_CSS = 64

_WRAPS = {"wrapSquare": "square", "wrapTight": "tight", "wrapThrough": "through", "wrapTopAndBottom": "topAndBottom"}

_HEX6 = re.compile(r"[0-9A-Fa-f]{6}")
_HEX3 = re.compile(r"#[0-9A-Fa-f]{3}")
_DIGITS = re.compile(r"[0-9]{1,15}")
_SIGNED_DIGITS = re.compile(r"-?[0-9]{1,15}")
#: White space either side is stripped first.
_LENGTH = re.compile(r"(-?[0-9]{1,9}(?:\.[0-9]{1,6})?)[ \t\n\v\f\r]*(pt|in|px|cm|mm|pc|emu)?", re.ASCII | re.IGNORECASE)
_SPACE = " \t\n\v\f\r"

#: A unit in points, as (multiply by, divide by); a bare number is px, as VML takes it.
_UNITS = {"pt": (1, 1), "in": (72, 1), "cm": (72, 2.54), "mm": (72, 25.4), "pc": (12, 1), "emu": (1, 12700)}

#: The shape without its `blocks`, its `w:txbxContent` or None, and what was approximated.
ShapeRead = tuple[dict[str, Any], "ET.Element | None", list[str]]


def branch(alternate: ET.Element) -> ET.Element | None:
    """The branch of an `mc:AlternateContent` to read, or None for none."""
    fallback: ET.Element | None = None
    for child in alternate:
        name = _local(child)
        if name == "Choice":
            required: Any = child.get(REQUIRED_NAMESPACES)
            if required and all(uri in _UNDERSTOOD for uri in required):
                return child
        elif name == "Fallback" and fallback is None:
            fallback = child
    return fallback


def wsp(drawing: ET.Element) -> tuple[ET.Element, ET.Element] | None:
    """The `wps:wsp` a `w:drawing` holds and the frame it is in, or None when it holds
    something else."""
    for frame in drawing:
        if _local(frame) not in ("inline", "anchor"):
            continue
        data = _child(_child(frame, "graphic"), "graphicData")
        if data is None or data.get("uri") != NS_WPS:
            return None
        found = _child(data, "wsp")
        return (found, frame) if found is not None and found.tag == f"{{{NS_WPS}}}wsp" else None
    return None


def vml(pict: ET.Element) -> ET.Element | None:
    """The first VML shape a `w:pict` holds, or None (a picture, a group, nothing)."""
    for el in pict:
        if el.tag in _VML_SHAPES:
            # A v:shape holding v:imagedata and no text box is a picture, not a shape.
            if _child(el, "imagedata") is not None and _child(el, "textbox") is None:
                return None
            return el
    return None


def from_wsp(el: ET.Element, frame: ET.Element) -> ShapeRead:
    """A DrawingML shape, read from its `wps:wsp` and the frame that places it."""
    notes: list[str] = []
    sp_pr = _child(el, "spPr")
    xfrm = _child(sp_pr, "xfrm")
    style = _child(el, "style")

    # Geometry: a preset the model names, or a rectangle.
    geometry = "rect"
    preset = _child(sp_pr, "prstGeom")
    if preset is not None and preset.get("prst") in shapes.GEOMETRIES:
        geometry = preset.get("prst", "")
    elif preset is not None or _child(sp_pr, "custGeom") is not None:
        notes.append("format-approximated")

    # Size: the frame's extent, else the shape's own, else the default.
    extent, own = _child(frame, "extent"), _child(xfrm, "ext")
    size: list[int | None] = []
    for attr in ("cx", "cy"):
        value = _digits(extent.get(attr, "")) if extent is not None else None
        size.append(_digits(own.get(attr, "")) if value is None and own is not None else value)

    shape = _sized(geometry, size[0], size[1], notes)

    fill = _fill_of(sp_pr)
    if fill is None and _ref_index(style, "fillRef") > 0:
        notes.append("format-approximated")  # a theme fill: not read
    elif fill is False:
        notes.append("format-approximated")  # a gradient, a pattern, a picture
    elif fill:
        shape["fill"] = fill

    ln = _child(sp_pr, "ln")
    if ln is not None:
        outline = _outline_of(ln, notes)
        if outline:
            shape["outline"] = outline
    elif _ref_index(style, "lnRef") <= 0:
        shape["outline"] = {"style": "none"}
    else:
        notes.append("format-approximated")  # a theme line: read as the default outline

    if xfrm is not None:
        for flag in ("flipH", "flipV"):
            if xfrm.get(flag) in ("1", "true"):
                shape[flag] = True
        if xfrm.get("rot", "") not in ("", "0"):
            notes.append("format-approximated")  # rotation: not in the model

    if _local(frame) == "anchor":
        shape["anchor"] = _anchor_of(frame, notes)

    text_box = _child(el, "txbx")
    content = _child(text_box, "txbxContent")
    if text_box is None and _child(el, "linkedTxbx") is not None:
        notes.append("layout-not-preserved")  # a box in a chain: its text is read in the chain's first box
    body_pr = _child(el, "bodyPr")
    if content is not None and body_pr is not None:
        align = {"ctr": "middle", "b": "bottom"}.get(body_pr.get("anchor", ""))
        if align is not None:
            shape["verticalAlign"] = align

    doc_pr = _child(frame, "docPr")
    alt = doc_pr.get("descr", "") if doc_pr is not None else ""
    if alt != "":
        shape["alt"] = alt
    return shape, content, notes


def from_vml(el: ET.Element) -> ShapeRead:
    """A VML shape. VML is read approximately and always says so."""
    notes = ["format-approximated"]
    geometry = _VML_SHAPES[el.tag]
    css = _css(el.get("style", ""))

    if geometry == "line":
        start, end = _point(el.get("from", "")), _point(el.get("to", ""))
        spans = [None if a is None or b is None else abs(b - a) for a, b in zip(start, end)]
    else:
        spans = [_length(css.get("width", "")), _length(css.get("height", ""))]
    emu = [None if pt is None else php_int_round(min(pt, 1e7) * 12700) for pt in spans]
    shape = _sized(geometry, emu[0], emu[1], notes)

    # VML fills white and strokes black by default.
    if ascii_lower(el.get("filled", "")) not in ("f", "false"):
        shape["fill"] = _vml_color(el.get("fillcolor", "")) or "#FFFFFF"
    if ascii_lower(el.get("stroked", "")) in ("f", "false"):
        shape["outline"] = {"style": "none"}
    else:
        outline: dict[str, Any] = {}
        color = _vml_color(el.get("strokecolor", ""))
        if color is not None and color != shapes.DEFAULT_OUTLINE_COLOR:
            outline["color"] = color
        weight = _length(el.get("strokeweight", ""))
        if weight is not None and weight > 0:
            rounded = _round(min(weight, shapes.MAX_OUTLINE_WIDTH))
            if rounded > 0 and rounded != shapes.DEFAULT_OUTLINE_WIDTH:
                outline["width"] = rounded
        if outline:
            shape["outline"] = outline

    if ascii_lower(css.get("position", "")) == "absolute":
        shape["anchor"] = _vml_anchor(el, css, notes)

    content = _child(_child(el, "textbox"), "txbxContent")
    if content is not None and geometry in shapes.LINES:
        del shape["geometry"]
    alt = el.get("alt", "")
    if alt != "":
        shape["alt"] = alt
    return shape, content, notes


def _sized(geometry: str, cx: int | None, cy: int | None, notes: list[str]) -> dict[str, Any]:
    """The start of a shape block: its geometry unless it is the default, and its size --
    two EMU extents as model px, in range, and never 0 on an area shape."""
    shape: dict[str, Any] = {"type": "shape"}
    if geometry != "rect":
        shape["geometry"] = geometry
    out: list[int | float] = []
    for emu, default in ((cx, shapes.DEFAULT_WIDTH_PX), (cy, shapes.DEFAULT_HEIGHT_PX)):
        if emu is None or emu < 0:
            notes.append("layout-not-preserved")
            out.append(default)
            continue
        px = emu / _EMU_PER_PX
        if px > shapes.MAX_EXTENT_PX:
            notes.append("layout-not-preserved")
            px = shapes.MAX_EXTENT_PX
        out.append(_round(px))
    if geometry not in shapes.LINES and 0 in out:
        notes.append("layout-not-preserved")
        out = [value or 1 for value in out]
    elif out == [0, 0]:
        notes.append("layout-not-preserved")
        out[0] = 1
    shape["widthPx"], shape["heightPx"] = out
    return shape


# ─── Position ────────────────────────────────────────────────────────────


def _vml_anchor(el: ET.Element, css: dict[str, str], notes: list[str]) -> dict[str, Any]:
    from_h = {
        "page": "page",
        "margin": "margin",
        "left-margin-area": "margin",
        "right-margin-area": "margin",
        "char": "character",
    }.get(ascii_lower(css.get("mso-position-horizontal-relative", "")), "column")
    from_v = {
        "page": "page",
        "margin": "margin",
        "top-margin-area": "margin",
        "bottom-margin-area": "margin",
        "line": "line",
    }.get(ascii_lower(css.get("mso-position-vertical-relative", "")), "paragraph")

    def axis(name: str, relative: str, align: str, offset: float | None, allowed: tuple[str, ...]) -> dict[str, Any]:
        if align in allowed:
            if not anchors.align_from_paragraph(name, {"relativeTo": relative}):
                return {"relativeTo": relative, "align": align}
            notes.append("layout-not-preserved")  # Word aligns nothing to a paragraph: its offset instead
        limit = anchors.MAX_OFFSET
        return {"relativeTo": relative, "offset": 0 if offset is None else _round(max(-limit, min(limit, offset)))}

    kind = ""
    for child in el:
        if _local(child) == "wrap":
            kind = child.get("type", "")
    if kind in _WRAPS.values():
        wrap = kind
    else:
        wrap = "behind" if re.match(r"-[0-9]", css.get("z-index", "0")) else "inFront"
    return {
        "horizontal": axis(
            "horizontal",
            from_h,
            ascii_lower(css.get("mso-position-horizontal", "")),
            _length(css.get("margin-left", css.get("left", ""))),
            anchors.HORIZONTAL_ALIGN,
        ),
        "vertical": axis(
            "vertical",
            from_v,
            ascii_lower(css.get("mso-position-vertical", "")),
            _length(css.get("margin-top", css.get("top", ""))),
            anchors.VERTICAL_ALIGN,
        ),
        "wrap": wrap,
        "allowOverlap": ascii_lower(el.get(f"{{{_NS_OFFICE}}}allowoverlap", "")) not in ("f", "false"),
    }


def _anchor_of(frame: ET.Element, notes: list[str]) -> dict[str, Any]:
    """An anchored frame's position and wrap, in full."""
    anchor: dict[str, Any] = {}
    if frame.get("simplePos") in ("1", "true"):
        # Positioned by wp:simplePos, from the page's corner.
        pos = _child(frame, "simplePos")
        notes.append("layout-not-preserved")
        for axis, attr in (("horizontal", "x"), ("vertical", "y")):
            anchor[axis] = {"relativeTo": "page", "offset": _offset(pos.get(attr, "") if pos is not None else "", notes)}
    else:
        anchor["horizontal"] = _axis_of(
            frame, "horizontal", "positionH", anchors.HORIZONTAL_FROM, anchors.HORIZONTAL_ALIGN, "column", notes
        )
        anchor["vertical"] = _axis_of(
            frame, "vertical", "positionV", anchors.VERTICAL_FROM, anchors.VERTICAL_ALIGN, "paragraph", notes
        )

    wrap: str | None = None
    for child in frame:
        name = _local(child)
        if name == "wrapNone":
            wrap = "behind" if frame.get("behindDoc") in ("1", "true") else "inFront"
        else:
            wrap = _WRAPS.get(name, wrap)
    if wrap is None:
        notes.append("layout-not-preserved")
    anchor["wrap"] = wrap or "inFront"
    anchor["allowOverlap"] = frame.get("allowOverlap") not in ("0", "false")
    return anchors.full(anchor)


def _axis_of(
    frame: ET.Element, axis: str, tag: str, from_: tuple[str, ...], aligns: tuple[str, ...], default: str, notes: list[str]
) -> dict[str, Any]:
    el = _child(frame, tag)
    if el is None:
        notes.append("layout-not-preserved")
        return {"relativeTo": default, "offset": 0}
    relative = el.get("relativeFrom", "")
    if relative not in from_:
        notes.append("layout-not-preserved")  # leftMargin, insideMargin ...: the page instead
        relative = "page"
    holder: ET.Element | None = el
    alternate = _child(el, "AlternateContent")
    if _child(el, "align") is None and _child(el, "posOffset") is None and alternate is not None:
        holder = branch(alternate)  # Word 2010's percentage offset, and its fallback
    align, offset = _child(holder, "align"), _child(holder, "posOffset")
    value = php_trim("".join(align.itertext())) if align is not None else ""
    if value in aligns:
        if not anchors.align_from_paragraph(axis, {"relativeTo": relative}):
            return {"relativeTo": relative, "align": value}
        notes.append("layout-not-preserved")  # the schema allows it, Word cannot make it: the model refuses it
        return {"relativeTo": relative, "offset": 0}
    if offset is not None:
        return {"relativeTo": relative, "offset": _offset("".join(offset.itertext()), notes)}
    notes.append("layout-not-preserved")
    return {"relativeTo": relative, "offset": 0}


def _offset(value: str, notes: list[str]) -> int | float:
    """An EMU offset as points, clamped to the model's range."""
    emu = _digits(value, signed=True)
    if emu is None:
        notes.append("layout-not-preserved")
        return 0
    pt = emu / anchors.EMU_PER_PT
    if abs(pt) > anchors.MAX_OFFSET:
        notes.append("layout-not-preserved")
        pt = -anchors.MAX_OFFSET if pt < 0 else anchors.MAX_OFFSET
    return _round(pt)


# ─── Paint ───────────────────────────────────────────────────────────────


def _fill_of(sp_pr: ET.Element | None) -> str | bool | None:
    """The fill a `wps:spPr` names: a hex colour, "" for `a:noFill`, None for none named, or
    False for a fill the model cannot hold."""
    for child in sp_pr if sp_pr is not None else ():
        name = _local(child)
        if name == "noFill":
            return ""
        if name == "solidFill":
            return _color(child) or False
        if name in ("gradFill", "pattFill", "blipFill", "grpFill"):
            return False
    return None


def _outline_of(ln: ET.Element, notes: list[str]) -> dict[str, Any]:
    """An `a:ln` as the model's outline, defaults left out, in the model's key order."""
    outline: dict[str, Any] = {}
    color: str | None = None
    for child in ln:
        name = _local(child)
        if name == "noFill":
            return {"style": "none"}
        if name == "solidFill":
            color = _color(child)
            if color is None:
                notes.append("format-approximated")
        elif name in ("gradFill", "pattFill"):
            notes.append("format-approximated")
        elif name == "prstDash":
            dash = child.get("val", "")
            if dash in ("dot", "sysDot"):
                outline["style"] = "dotted"
            elif dash not in ("solid", ""):
                outline["style"] = "dashed"
        elif name in ("headEnd", "tailEnd"):
            kind = child.get("type", "")
            if kind in shapes.LINE_ENDS and kind != "none":
                outline[name] = kind
    if color is not None and color != shapes.DEFAULT_OUTLINE_COLOR:
        outline["color"] = color
    if "w" in ln.attrib:
        w = _digits(ln.get("w", ""))
        if not w:
            notes.append("format-approximated")
        else:
            if w / anchors.EMU_PER_PT > shapes.MAX_OUTLINE_WIDTH:
                notes.append("format-approximated")
            pt = _round(min(w / anchors.EMU_PER_PT, shapes.MAX_OUTLINE_WIDTH))
            if pt != shapes.DEFAULT_OUTLINE_WIDTH and pt > 0:
                outline["width"] = pt
    return {key: outline[key] for key in shapes.OUTLINE_KEYS if key in outline}


def _color(fill: ET.Element) -> str | None:
    """`a:srgbClr` (six hex digits) or the preset black and white, as #RRGGBB; None for any
    other colour."""
    for child in fill:
        value = child.get("val", "")
        if _local(child) == "srgbClr" and _HEX6.fullmatch(value) is not None:
            return "#" + value.upper()
        if _local(child) == "prstClr":
            return {"black": "#000000", "white": "#FFFFFF"}.get(value)
        return None
    return None


def _ref_index(style: ET.Element | None, name: str) -> int:
    ref = _child(style, name)
    return (_digits(ref.get("idx", "")) or 0) if ref is not None else 0


def _vml_color(value: str) -> str | None:
    value = php_trim(value)
    if value.startswith("#") and _HEX6.fullmatch(value, 1) is not None:
        return value.upper()
    if _HEX3.fullmatch(value) is not None:
        return "#" + "".join(c * 2 for c in value[1:]).upper()
    return None


# ─── Values ──────────────────────────────────────────────────────────────


def _css(style: str) -> dict[str, str]:
    """A VML `style` attribute as lower-cased property -> value."""
    out: dict[str, str] = {}
    for declaration in style.split(";", _MAX_CSS)[:_MAX_CSS]:
        name, colon, value = declaration.partition(":")
        if colon:
            out[ascii_lower(php_trim(name))] = php_trim(value)
    return out


def _point(value: str) -> list[float | None]:
    """A VML line's `from` or `to`: two lengths, 0 for one it leaves out."""
    parts = (value if value not in ("", "0") else "0,0").split(",", 2)
    return [_length(part) for part in [*parts, "0"][:2]]


def _length(value: str) -> float | None:
    """A CSS or VML length in points; a bare number is px. None when it is not one."""
    match = _LENGTH.fullmatch(value.strip(_SPACE))
    if match is None:
        return None
    times, over = _UNITS.get((match.group(2) or "").lower(), (0.75, 1))
    return float(match.group(1)) * times / over


def _digits(value: str, signed: bool = False) -> int | None:
    """An integer of at most 15 digits, or None. Never casts anything longer."""
    value = php_trim(value)
    return int(value) if (_SIGNED_DIGITS if signed else _DIGITS).fullmatch(value) is not None else None


def _round(value: float) -> int | float:
    """Two decimals at most, and an integer when it is one."""
    rounded = php_round(value * 100) / 100
    return int(rounded) if rounded == int(rounded) else rounded


def _local(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""


def _child(parent: ET.Element | None, local_name: str) -> ET.Element | None:
    for child in parent if parent is not None else ():
        if _local(child) == local_name:
            return child
    return None
