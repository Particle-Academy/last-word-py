"""`word/styles.xml` as the formatting a paragraph or a run ends up with.

The document defaults, then the table style, then the paragraph style with everything it is
based on, then the character style, then what the paragraph or run says itself.

Properties are flat maps, so a later layer is one overlay on an earlier one. Lengths are twips
and sizes half-points, as in the file; nothing here is a model value yet. The same class reads
the writer's own styles, which is how the reader knows what need not be said.

The part is untrusted: a style is resolved once and without recursion, and a `basedOn` that
comes back to itself ends where it does. PHP `Reader\\StyleSheet`.
"""

from __future__ import annotations

import math
import re
from typing import Any, Container
from xml.etree import ElementTree as ET

from ..helpers.php import finite_number

#: What Word uses when neither the defaults nor a style say.
FONT = "Times New Roman"
SIZE = 20

#: Longest font name taken from a style: one name is repeated on every run it reaches.
_MAX_FONT = 255

_EDGES = ("top", "left", "bottom", "right")
_TABLE_EDGES = (*_EDGES, "insideH", "insideV")

#: The parts of a table a style can set, by `w:tblStylePr` type.
_PARTS = (
    "firstRow", "lastRow", "firstCol", "lastCol", "band1Vert", "band2Vert", "band1Horz", "band2Horz",
    "neCell", "nwCell", "seCell", "swCell",
)

#: Run properties a second style layer flips rather than sets (ECMA-376 17.7.3).
_TOGGLES = ("b", "i", "strike", "smallCaps", "caps", "vanish")

_HEX6 = re.compile(r"[0-9A-Fa-f]{6}")
_HEADING = re.compile(r"heading ([1-9])", re.ASCII | re.IGNORECASE)

#: w:highlight named colors -> hex.
HIGHLIGHT_COLORS: dict[str, str] = {
    "yellow": "#FFFF00",
    "green": "#00FF00",
    "cyan": "#00FFFF",
    "magenta": "#FF00FF",
    "blue": "#0000FF",
    "red": "#FF0000",
    "darkBlue": "#00008B",
    "darkCyan": "#008B8B",
    "darkGreen": "#006400",
    "darkMagenta": "#8B008B",
    "darkRed": "#8B0000",
    "darkYellow": "#808000",
    "darkGray": "#A9A9A9",
    "lightGray": "#D3D3D3",
    "black": "#000000",
    "white": "#FFFFFF",
}


class StyleSheet:
    """Mirrors `LastWord\\Reader\\StyleSheet`."""

    def __init__(self, root: ET.Element, theme: dict[str, str | None] | None = None) -> None:
        # The theme's Latin faces, which a style names as "minor" and "major".
        self._theme = theme or {}
        # By id; `n` stands for a style in the keys of what is kept, as an id may be of any length.
        self._styles: dict[str, dict[str, Any]] = {}
        # Resolved chains, by the style's `n`: its run properties and its paragraph properties.
        self._chains: dict[int, tuple[dict[str, Any], dict[str, Any]]] = {}
        self._base_r: dict[str, Any] = {}
        self._base_p: dict[str, Any] = {}
        self._default_style: str | None = None
        self._default_table: str | None = None
        # Resolved table styles, by the style's `n`.
        self._tables: dict[int, dict[str, Any]] = {}
        self._runs: dict[tuple[int, int, str], dict[str, Any]] = {}
        for node in root:
            name = _local(node)
            style_id = attr(node, "styleId")
            if name == "docDefaults":
                self._base_r = self.r_pr(child(child(node, "rPrDefault"), "rPr"))
                self._base_p = p_pr(child(child(node, "pPrDefault"), "pPr"))
            elif name == "style" and style_id is not None:
                kind = attr(node, "type")
                kind = "paragraph" if kind is None else kind
                known = self._styles.get(style_id)
                self._styles[style_id] = {
                    "n": len(self._styles) + 1 if known is None else known["n"],
                    "type": kind,
                    "name": _val(node, "name") or "",
                    "base": _val(node, "basedOn"),
                    "link": _val(node, "link"),
                    "r": self.r_pr(child(node, "rPr")),
                    "p": p_pr(child(node, "pPr")),
                    "el": node,
                }
                default = attr(node, "default")
                if _on("0" if default is None else default):
                    if kind == "paragraph":
                        self._default_style = style_id
                    elif kind == "table":
                        self._default_table = style_id
        # The one string an id is known by, so that looking a linked style up costs no more when the id is long.
        ids = {style_id: style_id for style_id in self._styles}
        for style in self._styles.values():
            style["link"] = ids.get(style["link"])

    def paragraph_style(self, style_id: str | None) -> str | None:
        """The paragraph style that applies: the one named when it is one, else the default
        (None: there is none)."""
        return style_id if style_id is not None and self._type(style_id) == "paragraph" else self._default_style

    def find(self, kind: str, name: str, style_id: str) -> str | None:
        """The style of a type with this name, whatever its id and its letters' case, else the
        one with this id; None for neither."""
        for key, style in self._styles.items():
            if style["type"] == kind and style["name"].lower() == name:
                return key
        return style_id if self._type(style_id) == kind else None

    def heading_level(self, style_id: str | None) -> int | None:
        """The heading level a style's name gives it ("heading 1", whatever its id), or None."""
        match = _HEADING.fullmatch(self._styles.get(style_id or "", {}).get("name", ""))
        return int(match.group(1)) if match is not None else None

    def paragraph(
        self,
        style_id: str | None,
        table: dict[str, Any],
        direct: dict[str, Any],
        numbering: dict[str, Any] | None = None,
        from_style: bool = False,
    ) -> dict[str, Any]:
        """A paragraph's properties: `numbering` is its list level's own, under what the
        paragraph says and, when the list comes from the style, under that too."""
        style = self._chain(self.paragraph_style(style_id), "paragraph")[1]
        listed = numbering or {}
        if from_style:
            return {**self._base_p, **table, **listed, **style, **direct}
        return {**self._base_p, **table, **style, **listed, **direct}

    def run(
        self,
        paragraph: str | None,
        character: str | None,
        table: dict[str, Any] | None = None,
        key: str = "",
        direct: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """A run's properties. `key` names the table layer, for keeping the answer."""
        under = self.paragraph_style(paragraph)
        # A style named on a run that is a paragraph style stands for the character style linked to it.
        if character is not None and self._type(character) == "paragraph":
            character = self._styles[character]["link"]
        if character is not None and self._type(character) != "character":
            character = None
        at = (self._n(under), self._n(character), key)
        out = self._runs.get(at)
        if out is None:
            layers = [table or {}, self._chain(under, "paragraph")[0], self._chain(character, "character")[0]]
            out = {**self._base_r, **layers[0], **layers[1], **layers[2]}
            for toggle in _TOGGLES:
                on = False
                for layer in layers:
                    on = on != layer.get(toggle, False)
                out[toggle] = on or self._base_r.get(toggle, False)
            self._runs[at] = out
        return {**out, **(direct or {})}

    def table(self, style_id: str | None) -> dict[str, Any]:
        """A table style's layers: `p`, `r`, `shd` for the whole table and under `regions` for
        each part of it that has its own, `borders` as the elements that draw them, `margins`,
        `lines` when a region draws borders, and the rows in one `band`. Each style is
        resolved once, over the kept answer for the one it is based on."""
        if style_id is None or self._type(style_id) != "table":
            style_id = self._default_table or ""
        out: dict[str, Any] = {
            "id": "t0", "p": {}, "r": {}, "shd": None, "regions": {}, "borders": {}, "margins": {}, "lines": False, "band": 1,
        }
        todo: list[dict[str, Any]] = []
        for name in self._ancestry(style_id, "table", self._tables):
            style = self._styles[name]
            known = self._tables.get(style["n"])
            if known is not None:
                out = known
                break
            todo.append(style)
        for style in reversed(todo):
            out = self._table_over(out, style)
            self._tables[style["n"]] = out
        return out

    def _table_over(self, under: dict[str, Any], style: dict[str, Any]) -> dict[str, Any]:
        """One table style over what it is based on. Only the parts and edges Word has are kept,
        so an answer is no larger for what is under it."""
        el = style["el"]
        fill = _fill(child(el, "tcPr"))
        tbl_pr = child(el, "tblPr")
        band = number(_val(tbl_pr, "tblStyleRowBandSize"))
        out: dict[str, Any] = {
            "id": f"t{style['n']}",
            "p": {**under["p"], **style["p"]},
            "r": {**under["r"], **style["r"]},
            "shd": fill if fill is not None else under["shd"],
            "regions": dict(under["regions"]),
            "borders": dict(under["borders"]),
            "margins": {**under["margins"], **margins(child(tbl_pr, "tblCellMar"))},
            "lines": under["lines"],
            "band": max(1, band) if band is not None else under["band"],
        }
        lines = child(tbl_pr, "tblBorders")
        for edge in lines if lines is not None else ():
            side = _local(edge)
            side = {"start": "left", "end": "right"}.get(side, side)
            if side in _TABLE_EDGES:
                out["borders"][side] = edge
        for node in el:
            kind = attr(node, "type")
            if _local(node) != "tblStylePr" or kind is None:
                continue
            tc_pr = child(node, "tcPr")
            out["lines"] = out["lines"] or child(tc_pr, "tcBorders") is not None
            if kind not in _PARTS:
                continue
            was = out["regions"].get(kind, {"p": {}, "r": {}, "shd": None})
            fill = _fill(tc_pr)
            out["regions"][kind] = {
                "p": {**was["p"], **p_pr(child(node, "pPr"))},
                "r": {**was["r"], **self.r_pr(child(node, "rPr"))},
                "shd": fill if fill is not None else was["shd"],
            }
        return out

    def r_pr(self, el: ET.Element | None) -> dict[str, Any]:
        """A `w:rPr` as a flat map."""
        out: dict[str, Any] = {}
        for node in el if el is not None else ():
            name = _local(node)
            val = attr(node, "val")
            if name in ("b", "i", "strike", "smallCaps", "caps", "vanish", "dstrike"):
                out[name] = _on(val)
            elif name in ("outline", "shadow", "emboss", "imprint"):
                out["effect"] = _on(val)
            elif name == "u":
                out["u"] = "none" if val == "0" else "single" if val is None else val
            elif name == "color":
                out["color"] = _hex(val)
            elif name == "highlight":
                out["hl"] = HIGHLIGHT_COLORS.get(val or "", "").lstrip("#")
            elif name == "shd":
                out["shd"] = _hex(attr(node, "fill"))
            elif name == "sz":
                size = number(val)
                if size is not None and size > 0:
                    out["sz"] = size
            elif name in ("spacing", "position", "w"):
                n = number(val)
                if n is not None:
                    out[name] = n
            elif name == "vertAlign":
                out["vertAlign"] = "baseline" if val is None else val
            elif name == "rFonts":
                theme = attr(node, "asciiTheme")
                face = self._theme.get("major" if theme.startswith("major") else "minor") if theme is not None else None
                if face is None:
                    face = attr(node, "ascii")
                if face and len(face) <= _MAX_FONT:
                    out["font"] = face
        return out

    def _type(self, style_id: str) -> str | None:
        style = self._styles.get(style_id)
        return style["type"] if style is not None else None

    def _n(self, style_id: str | None) -> int:
        style = self._styles.get(style_id) if style_id is not None else None
        return style["n"] if style is not None else 0

    def _chain(self, style_id: str | None, kind: str) -> tuple[dict[str, Any], dict[str, Any]]:
        """A style's own chain, flattened: its ancestors under it."""
        out: tuple[dict[str, Any], dict[str, Any]] = ({}, {})
        if style_id is None:
            return out
        todo: list[dict[str, Any]] = []
        for name in self._ancestry(style_id, kind, self._chains):
            style = self._styles[name]
            known = self._chains.get(style["n"])
            if known is not None:
                out = known
                break
            todo.append(style)
        for style in reversed(todo):
            out = ({**out[0], **style["r"]}, {**out[1], **style["p"]})
            self._chains[style["n"]] = out
        return out

    def _ancestry(self, style_id: str, kind: str, known: Container[int] = ()) -> list[str]:
        """A style and what it is based on, nearest first, up to one already resolved, one of
        another kind, one that is missing or one already met."""
        met: dict[str, None] = {}
        at: str | None = style_id
        while at is not None and at not in met and self._type(at) == kind:
            met[at] = None
            if self._styles[at]["n"] in known:
                break
            at = self._styles[at]["base"]
        return list(met)


def p_pr(el: ET.Element | None) -> dict[str, Any]:
    """A `w:pPr` as a flat map; a border edge stays the element that draws it."""
    out: dict[str, Any] = {}
    for node in el if el is not None else ():
        name = _local(node)
        if name == "spacing":
            for key in ("before", "after", "line"):
                n = number(attr(node, key))
                if n is not None:
                    out[key] = n
                    if key == "line":
                        out["lineRule"] = "auto"
                    else:
                        out[key + "Auto"] = False
            rule = attr(node, "lineRule")
            if rule not in (None, "", "0"):
                out["lineRule"] = rule
            for key in ("before", "after"):
                auto = attr(node, key + "Autospacing")
                if auto is not None:
                    out[key + "Auto"] = _on(auto)
        elif name == "ind":
            for side, key in (
                ("left", "left"), ("start", "left"), ("right", "right"), ("end", "right"), ("firstLine", "first"), ("hanging", "first"),
            ):
                n = number(attr(node, side))
                if n is not None:
                    out[key] = -n if side == "hanging" else n
        elif name in ("keepNext", "contextualSpacing", "pageBreakBefore"):
            out[name] = _on(attr(node, "val"))
        elif name == "shd":
            out["shd"] = _hex(attr(node, "fill"))
        elif name == "jc":
            out["jc"] = attr(node, "val") or ""
        elif name == "outlineLvl":
            n = number(attr(node, "val"))
            if n is not None:
                out["outline"] = max(0, min(9, n))
        elif name == "numPr":
            for key in ("numId", "ilvl"):
                n = number(_val(node, key))
                if n is not None:
                    out[key] = n
        elif name == "tabs":
            out["tabs"] = True
        elif name == "pBdr":
            for edge in _EDGES:
                drawn = child(node, edge)
                if drawn is not None:
                    out["edge." + edge] = drawn
    return out


def margins(el: ET.Element | None) -> dict[str, int]:
    """Cell margins in twips by side."""
    out: dict[str, int] = {}
    for name, side in (("top", "top"), ("left", "left"), ("start", "left"), ("bottom", "bottom"), ("end", "right"), ("right", "right")):
        w = number(attr(child(el, name), "w"))
        if w is not None:
            out[side] = w
    return out


def number(value: str | None) -> int | None:
    """An attribute as a whole number, held to a range no document comes near the end of; None
    when it is not one."""
    n = finite_number(value)
    return None if n is None else math.floor(max(-1e7, min(1e7, n)) + 0.5)


def child(parent: ET.Element | None, name: str) -> ET.Element | None:
    for node in parent if parent is not None else ():
        if _local(node) == name:
            return node
    return None


def attr(el: ET.Element | None, name: str) -> str | None:
    """An attribute by local name."""
    if el is not None:
        for key, value in el.attrib.items():
            if key.rpartition("}")[2] == name:
                return value
    return None


def _local(el: ET.Element) -> str:
    return el.tag.rpartition("}")[2] if isinstance(el.tag, str) else ""


def _val(parent: ET.Element | None, name: str) -> str | None:
    """The `w:val` of a named child."""
    return attr(child(parent, name), "val")


def _hex(value: str | None) -> str:
    """A `w:val` or fill as RRGGBB; "" for none, `auto` and anything else."""
    return value.upper() if value is not None and _HEX6.fullmatch(value) is not None else ""


def _fill(el: ET.Element | None) -> str | None:
    """A container's shading; None when it has none, "" when it is clear."""
    shd = child(el, "shd")
    return _hex(attr(shd, "fill")) if shd is not None else None


def _on(val: str | None) -> bool:
    return val is None or val.lower() not in ("0", "false", "none", "off")
