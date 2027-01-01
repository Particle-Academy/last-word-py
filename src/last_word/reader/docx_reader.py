"""DOCX reader -- parses .docx bytes back into the Doc model.

Handles this package's own writer output (lossless round-trip of the semantic
model), both mirrors' output (same metadata slots) AND tolerates Word-authored
files:

  - title from docProps/core.xml (dc:title, the cross-language slot); falls back
    to the pre-0.2.0 Title-styled paragraph
  - code blocks via `lastword:code[:{lang}]` w:sdt content controls (canonical),
    pre-0.2.0 `LastWordCode_{lang}` bookmarks, or bare CodeBlock-styled
    paragraphs; quotes via `lastword:quote` sdt or bare Quote-styled paragraphs
  - headings via pStyle Heading1-9 (clamped to 6) OR outlineLvl
  - run formatting: b / i / u / strike / color / highlight (named colors mapped
    to hex) / run shading fills / InlineCode char style
  - hyperlinks resolved through document.xml.rels
  - numPr lists with ilvl nesting; decimal numFmt -> ordered, unknown numIds
    bucketed as unordered
  - tables (nested blocks in cells), header rows via w:tblHeader
  - images via a:blip r:embed -> data URLs, extents -> widthPx/heightPx
  - page breaks, bottom-border-only paragraphs -> hr
  - footnotes, through the part the `footnotes` relationship names: any ids,
    Word's separators and continuation notices skipped, each reference read as
    `{"text": "", "footnote": {"blocks": [...]}}`
  - unknown constructs degrade to plain paragraphs / get skipped -- the reader
    never throws on strange XML

Elements are matched by **local name only**, so files with unusual namespace
prefixes still parse.

## Two Python-specific safety rules

**A DOCTYPE is refused before parsing.** A .docx never legitimately contains
one, and a document type declaration on untrusted input is the entry point for
entity-expansion attacks (billion laughs, external entity reads).
`xml.etree.ElementTree` will not fetch external entities, but it will happily
expand internal ones, and refusing the construct outright is cheaper and more
honest than trusting a parser flag. A part carrying one is treated as
unparsable.

**The deep walks use explicit stacks, not recursion.** Nested inline wrappers
and descendant searches are driven entirely by attacker-supplied XML, and
Python's ~1000-frame limit is reached far sooner than the peers' stacks would
be. Block containers (nested tables / quotes) still recurse, because the code is
much clearer that way, but they carry an explicit depth cap so a hostile file
degrades instead of raising `RecursionError` -- the reader's contract is that it
never throws on strange input.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import math
import posixpath
import re
from typing import Any, Callable, Iterator
from xml.etree import ElementTree as ET

from ..archive import office_template, part_xml
from ..archive.source_archive import SourceArchive
from ..helpers.chart import DEFAULT_ASPECT
from ..helpers.php import finite_number, is_numeric, php_int, php_int_round, php_round, php_trim
from ..exceptions import TrackedChangesRefused
from ..schema import borders as border_rules
from ..schema import doc_styles, revisions, shapes
from ..schema.schema import Schema
from ..writer import template_section
from ..writer.docx_writer import SDT_TAG_CODE, SDT_TAG_QUOTE, LIST_HANGING, MAX_INDENT, DocxWriter, split_columns
from ..writer.shape_xml import inner_twips
from . import chart_reader, shape_reader, style_sheet
from .docx_comments import DocxComments
from .style_sheet import HIGHLIGHT_COLORS, StyleSheet

_ORDERED_FORMATS = (
    "decimal",
    "decimalZero",
    "lowerLetter",
    "upperLetter",
    "lowerRoman",
    "upperRoman",
    "ordinal",
    "cardinalText",
    "ordinalText",
)

_HEX6_BARE = re.compile(r"^[0-9A-Fa-f]{6}\Z")
_HEADING_STYLE = re.compile(r"^Heading([1-9])\Z")

_SKIPPED_INLINE = frozenset(
    {
        "pPr",
        "proofErr",
        "commentRangeStart",
        "commentRangeEnd",
    }
)


#: Faces that mean `code` rather than a font choice. Word-authored files mark
#: inline code by picking a monospace family and nothing else, so the reader has
#: to recognise the family; the writer's own output is unambiguous.
MONO_FONTS = ("consolas", "courier new", "courier", "menlo", "monaco", "source code pro")

#: The header-cell grey, shared with the writer and both sibling engines.
HEADER_FILL = "E7E7E7"

#: Box edges, in the order every CT_ border and margin type declares them.
BOX_EDGES = ("top", "left", "bottom", "right")

TABLE_EDGES = ("top", "left", "bottom", "right", "insideH", "insideV")

#: Complex fields nested deeper than this are counted, not tracked: the stack is walked
#: for every piece of text.
_MAX_FIELD_DEPTH = 32

#: How much a document may repeat unless the caller says otherwise, in bytes of the model as
#: JSON (`_model_size()`): a header sections change back to, a footnote with more than one mark,
#: a chart drawn more than once. Here they are one object, but whatever writes the model out
#: (as JSON, as a file) writes each of them.
MAX_REPEATED = 20_000_000

#: The deepest `mc:AlternateContent` read as markup inside a paragraph or a run. Past it the
#: markup is read as its text.
_MAX_MC_DEPTH = 8

_NS_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

#: How many tables of contents the reader looks for the end of: each look may walk the document.
_MAX_TOC_SCANS = 20

_TOC_INSTRUCTION = re.compile(r"\s*TOC(?:\s|$)", re.ASCII | re.IGNORECASE)
_TOC_LEVELS = re.compile(r'\\o\s*(?:"\s*)?\d\s*-\s*(\d)', re.ASCII)

#: Marks a bookmark's start or end among the runs, until `_resolve_bookmarks()`.
_BOOKMARK = "\0bookmark"

#: Marks the "\n" run a `w:br w:type="column"` reads as, until its paragraph is split.
_COLUMN_MARK = "\0columnBreak"

#: The key a run's properties carry their styled values under, until they are made into a run.
_STYLED = "\0styled"

#: What a table style brings to a cell, when nothing does.
_NO_CELL_STYLE: dict[str, Any] = {"key": "", "p": {}, "r": {}}

#: The paragraph being read, before there is one: its style and the one it is written with;
#: whether its runs are written bold; for a list item, its level, whether it is the last, and
#: its level's own properties; whether contextual spacing closes the space over or under it.
_NO_PARA: dict[str, Any] = {
    "style": None, "as": "Normal", "bold": False, "item": None, "first": True, "last": True, "numbering": {}, "fromStyle": False,
    "afterSame": False, "beforeSame": False,
}

_TABLE_LOOK = {"firstRow": 0x20, "lastRow": 0x40, "firstColumn": 0x80, "lastColumn": 0x100, "noHBand": 0x200, "noVBand": 0x400}
_HEX_MASK = re.compile(r"[0-9A-Fa-f]{1,8}")

#: The elements that wrap changed runs, and the model kind each one is.
_REVISION_WRAPPERS = {"ins": "insert", "del": "delete", "moveFrom": "moveFrom", "moveTo": "moveTo"}
_MOVE_RANGES = frozenset({"moveFromRangeStart", "moveFromRangeEnd", "moveToRangeStart", "moveToRangeEnd"})

#: WordprocessingML elements that are revisions, by the kind they count as. Moves are
#: counted by passage instead.
_REVISION_KINDS = {
    "ins": "insertions",
    "cellIns": "insertions",
    "del": "deletions",
    "cellDel": "deletions",
    "rPrChange": "formatChanges",
    "pPrChange": "formatChanges",
    "sectPrChange": "formatChanges",
    "tblPrChange": "formatChanges",
    "tblPrExChange": "formatChanges",
    "tblGridChange": "formatChanges",
    "trPrChange": "formatChanges",
    "tcPrChange": "formatChanges",
    "numberingChange": "formatChanges",
    "cellMerge": "formatChanges",
}

#: Revision markup the model has no slot for: a table's, a row's, a cell's, a section's,
#: numbering.
_UNKEPT_REVISIONS = frozenset(
    {
        "cellIns",
        "cellDel",
        "cellMerge",
        "tblPrChange",
        "tblPrExChange",
        "tblGridChange",
        "trPrChange",
        "tcPrChange",
        "sectPrChange",
        "numberingChange",
    }
)

#: Whether a part can hold revision markup at all: most hold none, and skip the parse.
_REVISION_MARKUP = re.compile(
    rb"<(?:[A-Za-z0-9_]+:)?(?:ins|del|cell(?:Ins|Del|Merge)|move(?:From|To)|[A-Za-z]+Change)[ \t\r\n/>]"
)

#: Page sizes in twips, portrait -- mirrors the writer's table.
PAGE_SIZES = {
    "letter": (12240, 15840),
    "legal": (12240, 20160),
    "a4": (11906, 16838),
}


def _points_from(raw: float, per_point: float, digits: int = 3) -> float | int:
    """A raw OOXML measure back into points, kept exact for halves.

    ``php_round``, never the builtin: Python rounds half to even and the two
    peers round half away from zero, which is a silent one-unit disagreement on
    exactly the values a fixture picks.
    """
    scale = 10**digits
    value = php_round(raw / per_point * scale) / scale
    if not math.isfinite(value):
        value = raw / per_point  # too large to scale
    return Schema.tidy_points(value)


#: Called for a formatting value the model does not take, once per value: it is left out.
Lose = Callable[[], None]


def _hex(value: str | None, lose: Lose) -> str | None:
    """A `w:color` or `w:fill` as #RRGGBB; None for none or `auto`, and for anything else,
    which is lost."""
    if value is None or value == "" or value.lower() == "auto":
        return None
    if _HEX6_BARE.match(value) is not None:
        return "#" + value.upper()
    lose()
    return None


def _parse_border_edge(edge: ET.Element | None, lose: Lose) -> dict[str, Any] | None:
    """One border edge back into the model.

    Defaults are NOT surfaced: ``style`` only when it is not ``single``,
    ``color`` only when it is not ``auto``. Otherwise reading a document written
    from a model returns a bigger model than went in, and writing that model
    back produces a different file.
    """
    if edge is None:
        return None
    val = _w_attr(edge, "val") or "single"
    if val in ("nil", "none"):
        return {"style": "none"}
    out: dict[str, Any] = {}
    if val != "single":
        out["style"] = val
    sz = finite_number(_w_attr(edge, "sz"))
    if sz is not None:
        out["width"] = _points_from(sz, 8)
    color = _hex(_w_attr(edge, "color"), lose)
    if color is not None:
        out["color"] = color
    return out


def _parse_borders(container: ET.Element | None, edges: tuple[str, ...], lose: Lose) -> dict[str, Any] | None:
    """A border container back into the model, less each value it does not take: a style no
    border has (thick, wave ...) leaves a single line."""
    if container is None:
        return None
    found: dict[str, Any] = {}
    for edge in edges:
        border = _parse_border_edge(_first_child_by_name(container, edge), lose)
        if border is not None:
            found[edge] = border
    out, dropped = border_rules.clean(found)
    for _ in range(dropped):
        lose()
    return out or None


def _table_look(look: ET.Element | None) -> set[str]:
    """Which parts of its style a table turns on, from the attributes or the older bit mask:
    `firstRow`, `lastRow`, `firstColumn`, `lastColumn`, `hBand`, `vBand`."""
    if look is None:
        return set()
    mask = _w_attr(look, "val") or ""
    bits = int(mask, 16) if _HEX_MASK.fullmatch(mask) is not None else 0
    out: set[str] = set()
    for name, bit in _TABLE_LOOK.items():
        said = _w_attr(look, name)
        on = _toggle_on(said) if said is not None else bits & bit != 0
        part = {"noHBand": "hBand", "noVBand": "vBand"}.get(name, name)
        if on == (part == name):
            out.add(part)
    return out


def _table_part(style: dict[str, Any], look: set[str], row: int, rows: int, col: int, last_col: bool) -> dict[str, Any]:
    """What a table style brings to one cell: the whole table's, then its bands', its columns',
    its rows' and its corner's, each over the one before."""
    first = "firstRow" in look and row == 0
    last = "lastRow" in look and row == rows - 1
    left = "firstColumn" in look and col == 0
    right = "lastColumn" in look and last_col
    names: list[str] = []
    if "vBand" in look and not left and not right:
        names.append("band1Vert" if (col - ("firstColumn" in look)) % 2 == 0 else "band2Vert")
    if "hBand" in look and not first and not last:
        names.append("band1Horz" if (row - ("firstRow" in look)) // style["band"] % 2 == 0 else "band2Horz")
    names += [name for name, on in (("lastCol", right), ("firstCol", left), ("lastRow", last), ("firstRow", first)) if on]
    if first or last:
        names += [name for name, on in (("neCell" if first else "seCell", right), ("nwCell" if first else "swCell", left)) if on]
    out = {"key": style["id"], "p": style["p"], "r": style["r"], "shd": style["shd"] or ""}
    for name in names:
        part = style["regions"].get(name)
        if part is not None:
            out = {
                "key": f"{out['key']}|{name}",
                "p": {**out["p"], **part["p"]},
                "r": {**out["r"], **part["r"]},
                "shd": part["shd"] if part["shd"] is not None else out["shd"],
            }
    return out


def _parse_sides(container: ET.Element | None) -> dict[str, Any] | None:
    """A margin container (``w:tblCellMar``, ``w:tcMar``) back into points."""
    if container is None:
        return None
    out: dict[str, Any] = {}
    for side in BOX_EDGES:
        node = _first_child_by_name(container, side)
        if node is None:
            continue
        w = finite_number(_w_attr(node, "w"))
        if w is not None:
            out[side] = _points_from(w, 20)
    return out or None


def _is_default_table_borders(borders: dict[str, Any]) -> bool:
    """Is this exactly what the writer emits for a table that asked for nothing?

    Not a tolerance and not a heuristic: the writer's defaults are a fixed set,
    and anything differing by one edge or one twip is the author's and must
    survive the read. The default edge is single / 0.5pt / auto, which reads
    back as width alone -- style and colour are both the omitted default.
    """
    return len(borders) == len(TABLE_EDGES) and all(
        borders.get(edge) == {"width": 0.5} for edge in TABLE_EDGES
    )


def _is_default_cell_margins(sides: dict[str, Any]) -> bool:
    return sides == {"top": 3, "left": 5.4, "bottom": 3, "right": 5.4}


def _parse_page(sect_pr: ET.Element | None, lose: Lose) -> dict[str, Any] | None:
    """Section geometry back into the model, defaults omitted. A header or footer distance
    less than none is lost."""
    if sect_pr is None:
        return None
    out: dict[str, Any] = {}

    pg_sz = _first_child_by_name(sect_pr, "pgSz")
    raw_w = _w_attr(pg_sz, "w") if pg_sz is not None else None
    raw_h = _w_attr(pg_sz, "h") if pg_sz is not None else None
    width = php_int(raw_w) if is_numeric(raw_w) else 12240
    height = php_int(raw_h) if is_numeric(raw_h) else 15840
    if pg_sz is not None and _w_attr(pg_sz, "orient") == "landscape":
        out["orientation"] = "landscape"
        width, height = height, width
    for name, (pw, ph) in PAGE_SIZES.items():
        if pw == width and ph == height and name != "letter":
            out["size"] = name

    pg_mar = _first_child_by_name(sect_pr, "pgMar")
    margins: dict[str, Any] = {}
    if pg_mar is not None:
        # Each value only when it differs from what the writer puts there
        # unasked -- 1440 twips a side, 720 to the header and the footer -- so a
        # document read before the distances were read reads the same.
        # Schema.page_margins() fills the defaults back in for a viewer.
        for side in (*BOX_EDGES, "header", "footer"):
            value = finite_number(_w_attr(pg_mar, side))
            distance = side in ("header", "footer")  # from the paper's edge
            if value is None or php_int(value) == (720 if distance else 1440):
                continue
            if distance and value < 0:
                lose()
            else:
                margins[side] = _points_from(value, 20)
    if margins:
        out["margins"] = margins

    return out or None


def _parse_page_decoration(sect_pr: ET.Element, document: ET.Element | None, lose: Lose) -> dict[str, Any]:
    """`w:background` (the page colour) and `w:pgBorders` back into `page.background`
    / `page.border`: inset from the page edge to the outside of the frame, width across
    the whole frame. Defaults (single, 0.5pt, black, 24pt) are not surfaced, as for
    table borders. A frame whose four edges differ is not one this model can hold, so
    it is not read; one that leaves no room inside it, on the narrowest page the model
    has (A4), is lost. PHP `parsePageDecoration()`.
    """
    out: dict[str, Any] = {}
    background = _first_child_by_name(document, "background")
    color = _w_attr(background, "color") if background is not None else None
    if isinstance(color, str) and _HEX6_BARE.match(color) is not None:
        out["background"] = "#" + color.upper()

    borders = _first_child_by_name(sect_pr, "pgBorders")
    if borders is None:
        return out
    edges: list[tuple[str, int, int, str]] = []
    for edge in BOX_EDGES:
        el = _first_child_by_name(borders, edge)
        if el is None:
            return out
        edges.append(
            (
                _w_attr(el, "val") or "",
                php_int(_w_attr(el, "sz")),
                php_int(_w_attr(el, "space")),
                (_w_attr(el, "color") or "").upper(),
            )
        )
    style, sz, space, rule_color = edges[0]
    if any((e[0], e[1], e[3]) != (style, sz, rule_color) for e in edges):
        return out
    if style not in ("single", "double", "dashed", "dotted") or sz < 1:
        return out

    width = (3 if style == "double" else 1) * sz / 8
    if _w_attr(borders, "offsetFrom") == "text":
        pg_mar = _first_child_by_name(sect_pr, "pgMar")
        top = _w_attr(pg_mar, "top") if pg_mar is not None else None
        margin = finite_number(top)
        inset = (1440 if margin is None else margin) / 20 - space - width
    else:
        inset = float(space)
    if 2 * (max(inset, 0) + width) >= 595:
        lose()
        return out

    border: dict[str, Any] = {}
    if style != "single":
        border["style"] = style
    if abs(width - 0.5) > 1e-9:
        border["width"] = _points_from(width, 1, 2)
    if _HEX6_BARE.match(rule_color) is not None and rule_color != "000000":
        border["color"] = "#" + rule_color
    if abs(inset - Schema.PAGE_FRAME_INSET) > 1e-9 and inset >= 0:
        border["inset"] = _points_from(inset, 1, 2)
    out["border"] = border or {"style": "single"}
    return out


def _parse_paragraph_properties(p_pr: ET.Element | None, lose: Lose, rule: str = "auto") -> dict[str, Any]:
    """What a paragraph says itself, back into the model.

    The same set ``paragraph``, ``heading`` and a list item all accept, less ``align``.
    ``rule`` is what a line height with no ``w:lineRule`` is taken as.
    """
    if p_pr is None:
        return {}
    out: dict[str, Any] = {}

    spacing = _first_child_by_name(p_pr, "spacing")
    if spacing is not None:
        for attr, key in (("before", "spaceBefore"), ("after", "spaceAfter")):
            value = finite_number(_w_attr(spacing, attr))
            if value is not None:
                out[key] = _points_from(value, 20)
        line = finite_number(_w_attr(spacing, "line"))
        if line is not None and (_w_attr(spacing, "lineRule") or rule) == "auto":
            line_height = _points_from(line, 240)
            if line_height > 0:
                out["lineHeight"] = line_height
            else:
                lose()

    ind = _first_child_by_name(p_pr, "ind")
    if ind is not None:
        for attr, key in (("left", "indentLeft"), ("right", "indentRight")):
            value = finite_number(_w_attr(ind, attr))
            if value is not None:
                out[key] = _points_from(value, 20)

    keep_next = _first_child_by_name(p_pr, "keepNext")
    if keep_next is not None and _toggle_on(_w_attr(keep_next, "val")):
        out["keepNext"] = True

    shd = _first_child_by_name(p_pr, "shd")
    if shd is not None:
        fill = _hex(_w_attr(shd, "fill"), lose)
        if fill is not None:
            out["shading"] = fill

    borders = _parse_borders(_first_child_by_name(p_pr, "pBdr"), BOX_EDGES, lose)
    if borders is not None:
        out["borders"] = borders

    return out


def _local(tag: Any) -> str:
    """Local name of an ElementTree tag (`{ns}name` -> `name`)."""
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _parse_xml(xml: str | bytes) -> ET.Element | None:
    """Parse a part, or None when it is unparsable or carries a DOCTYPE.

    The DOCTYPE refusal is a security boundary, not tolerance: see the module
    docstring.
    """
    return part_xml.parse(xml, flat_text=True)


#: Each entry of `styles`: what kind of style, its name in Word and the id the writer gives it.
#: The paragraph first, as others follow it.
_STYLE_NAMES = {
    "paragraph": ("paragraph", "normal", "Normal"),
    "title": ("paragraph", "title", "Title"),
    **{f"heading{n}": ("paragraph", f"heading {n}", f"Heading{n}") for n in range(1, 7)},
    "list": ("paragraph", "list paragraph", "ListParagraph"),
    "quote": ("paragraph", "quote", "Quote"),
    "codeBlock": ("paragraph", "code block", "CodeBlock"),
    "inlineCode": ("character", "inline code", "InlineCode"),
    "footnote": ("paragraph", "footnote text", "FootnoteText"),
}

_LIST_LEVELS = ("0", "1", "2", "3", "4", "5")


class _MoveRanges:
    """The move ranges open in one direction: range id -> move name, innermost last. Each
    question costs the same however many are open."""

    def __init__(self) -> None:
        self._open: dict[str, list[str]] = {}
        self._stack: list[tuple[str, list[str]]] = []

    def start(self, range_id: str, name: str) -> None:
        self._open[range_id] = held = [name]  # a reused id moves to the top
        self._stack.append((range_id, held))

    def end(self, range_id: str) -> None:
        self._open.pop(range_id, None)

    def innermost(self) -> str | None:
        while self._stack and self._open.get(self._stack[-1][0]) is not self._stack[-1][1]:
            self._stack.pop()  # ended since
        return self._stack[-1][1][0] if self._stack else None


class DocxReader:
    """Mirrors `LastWord\\Reader\\DocxReader`."""

    def __init__(
        self,
        refuse_tracked_changes: bool = False,
        preserve_tracked_changes: bool = False,
        max_repeated_bytes: int = MAX_REPEATED,
        archive_limits: dict[str, int] | None = None,
    ) -> None:
        self._archive_limits = archive_limits
        self._max_repeated = max_repeated_bytes
        self._refuse_tracked_changes = refuse_tracked_changes
        self._preserve_tracked_changes = preserve_tracked_changes
        # Revision markup found anywhere in the package's word parts, by kind.
        self._tracked: dict[str, int] = {}
        self._reset_revisions()
        # rId -> {"target": str, "external": bool}
        self._rels: dict[str, dict[str, Any]] = {}
        # numId -> ordered? (level-0 numFmt is decimal-ish)
        self._numbering: dict[int, bool] = {}
        # numId -> ilvl -> that level's own paragraph properties.
        self._levels: dict[int, dict[str, dict[str, Any]]] = {}
        # What `_style_border()` has read.
        self._style_borders: dict[ET.Element, tuple[dict[str, Any] | None, int]] = {}
        # How far the writer would indent each level of a list, and hang its number, in twips.
        self._list_step = (720, LIST_HANGING)
        # zip entry name (without leading word/) -> bytes, for media resolution.
        self._media: dict[str, bytes] = {}
        self._core_xml: bytes | None = None
        self._styles_xml: bytes | None = None
        self._theme_xml: bytes | None = None
        self._title: str | None = None
        # header/footer part name (without leading word/) -> XML bytes.
        self._band_parts: dict[str, bytes] = {}
        # ...and each one's OWN relationships, which resolve its pictures and links.
        self._band_rels: dict[str, dict[str, dict[str, Any]]] = {}
        # part name -> the band it reads as, once, None when it reads as nothing; what it
        # could not hold, and the keys that is reported for; and each distinct band, so equal
        # ones are one object and sections compare theirs by identity.
        self._band_cache: dict[str, dict[str, Any] | None] = {}
        self._band_notes: dict[str, list[dict[str, Any]]] = {}
        self._band_noted: set[tuple[str, str]] = set()
        self._bands: dict[bytes, dict[str, Any]] = {}
        # True while a header or footer's blocks are read.
        self._in_band = False
        # The distinct pictures read from headers and footers so far, and their bytes.
        self._band_images: set[bytes] = set()
        self._band_media_bytes = 0
        # The charts dropped from the header or footer being read, each reported already.
        self._band_charts_lost = 0
        # `w:evenAndOddHeaders` in word/settings.xml: even pages have their own bands.
        self._even_and_odd_headers = False
        # chart part name (without leading word/) -> XML bytes.
        self._chart_parts: dict[str, bytes] = {}
        # The section's text column in twips, read before any block so a chart
        # that spans it -- the writer's default -- reads back without a size.
        self._content_width = 9360
        # How many columns the section being read has.
        self._section_columns = 1
        # The document's review comments, or None without a comments part.
        self._comments: DocxComments | None = None
        # Body bookmarks read so far: their names, lower-cased, and their `w:id`s.
        self._bookmarks_seen: set[str] = set()
        self._bookmark_ids: set[str] = set()
        self._toc_count = 0
        self._toc_scans = 0
        self._source_kind = office_template.DOCUMENT
        # The document's footnotes, by `w:id`, from the part its `footnotes`
        # relationship names: its own `w:footnote` elements (separators and
        # continuation notices are not footnotes).
        self._footnote_nodes: dict[str, ET.Element] = {}
        self._footnotes_root: ET.Element | None = None
        # The footnotes part's OWN relationships, which resolve its links and images.
        self._footnote_rels: dict[str, dict[str, Any]] = {}
        # A footnote's blocks once read, by id: a footnote referenced twice is read once.
        self._footnote_cache: dict[str, list[dict[str, Any]]] = {}
        # ...and what its later references hold: one list, its tracked changes accepted.
        self._footnote_again: dict[tuple[str, bool], list[dict[str, Any]]] = {}
        # A chart part's block content and a picture's data URL, by part, once each.
        self._charts: dict[str, dict[str, Any] | None] = {}
        # Bytes repeated so far, against the read's limit, and what each repeated thing weighs.
        self._repeated = 0
        self._weights: dict[tuple[str, str], int] = {}
        # The part each header or footer key last showed.
        self._bands_shown: dict[str, str] = {}
        # The footnote being read; whether that is for a text box in another footnote; and
        # the ones such a box has already placed.
        self._open_note: str | None = None
        self._in_nested_note = False
        self._nested_notes: set[str] = set()
        # Whether the footnote being read has a box that refers to another, and the ones that
        # do: a nested one is read without what it refers to, so theirs is a second reading.
        self._nested_seen = False
        self._nesting_notes: set[str] = set()
        self._pictures: dict[str, str] = {}
        # ...and the digest of each of those data URLs, by its `id()`: they live as long as this.
        self._picture_digests: dict[int, str] = {}
        self._digests: dict[str, bytes] = {}
        self._reset_notes()
        # True while a footnote's blocks are read: a reference inside one is ignored.
        self._in_footnote = False
        self._reset_shapes()
        self._reset_styles()

    def _reset_styles(self) -> None:
        # The file's styles; None without a styles part, and then nothing but direct
        # formatting is read.
        self._sheet: StyleSheet | None = None
        # The styles the writer would give this document: a value that comes from the file's
        # is surfaced where it differs.
        self._own: StyleSheet | None = None
        # The document's own default face: text in it is not code, whatever the face.
        self._default_font = style_sheet.FONT
        # The style the writer gives a plain paragraph where one is being read.
        self._plain_as = "Normal"
        # True for the paragraphs directly in a header row's cell, which the writer makes bold.
        self._cell_bold = False
        # What the table style brings to the cell being read.
        self._cell_style = _NO_CELL_STYLE
        # The paragraph being read, as its styles are resolved.
        self._para = _NO_PARA
        # Kinds of formatting that paragraph loses, each reported once for it.
        self._para_lost: dict[str, None] = {}
        # The paragraph or table either side of each one in the parts read, past markup that
        # is neither: an element does not know its neighbours.
        self._siblings: dict[ET.Element, tuple[ET.Element | None, ET.Element | None]] = {}

    def _reset_notes(self) -> None:
        # What the document holds that the model does not: places, kinds and counts, never
        # text. And the first note of each kind at each place, for `_note_once()`.
        self._notes: list[dict[str, Any]] = []
        self._noted: dict[tuple[str, str], dict[str, Any]] = {}
        # Values lost while a change's old formatting is read: the change's loss, not the
        # document's. None anywhere else.
        self._lost: int | None = None

    def _reset_shapes(self) -> None:
        # True while a text box's blocks are read.
        self._in_text_box = False
        # Shapes read into the model so far: past the cap a shape is read as its text.
        self._shape_count = 0
        # How deep the `mc:AlternateContent` being read is nested, in paragraphs and runs.
        self._mc_depth = 0
        # Where a shape report goes: `/blocks`, or the header or footer being read.
        self._shape_where = "/blocks"
        # The blocks of footnotes a text box referenced, to follow the box.
        self._box_spill: list[dict[str, Any]] = []

    def _reset_revisions(self) -> None:
        # The insertion (or moved-here passage) and the deletion (or moved-away one) a run
        # is being read inside, each `(kind, entry)`, and its own formatting change.
        self._rev_arrival: tuple[str, dict[str, Any]] | None = None
        self._rev_departure: tuple[str, dict[str, Any]] | None = None
        self._run_format: dict[str, Any] | None = None
        # The move ranges open here, by direction: range id -> move name, innermost last.
        self._open_moves = {"from": _MoveRanges(), "to": _MoveRanges()}
        # Temporary revision ids, one per element: `revisions.from_read()` renumbers them.
        self._rev_seq = 0
        # Revision markup in the body and footnotes not kept as it was.
        self._rev_unkept = 0
        # The temporary ids of revisions taken off a field with no text.
        self._emptied: set[str] = set()
        # In a read that accepts every change: a paragraph read so far carries its deleted
        # mark, so the blocks must be accepted before they are the model.
        self._mark_carried = False

    # ─── Public ──────────────────────────────────────────────────────────

    def read(self, data: bytes) -> dict[str, Any]:
        """Parse DOCX bytes into the Doc model.

        What sits in several places of the file is one object in the model: a header two
        sections return to, a chart drawn twice, a footnote referred to twice. A caller that
        changes one in place changes it everywhere.
        """
        self._in_footnote = False
        self._footnote_cache = {}
        self._footnote_again = {}
        self._charts = {}
        self._repeated = 0
        self._weights = {}
        self._bands_shown = {}
        self._open_note = None
        self._in_nested_note = False
        self._nested_notes = set()
        self._nested_seen = False
        self._nesting_notes = set()
        self._pictures = {}
        self._picture_digests = {}
        self._digests = {}
        self._in_band = False
        self._band_cache = {}
        self._band_notes = {}
        self._band_noted = set()
        self._bands = {}
        self._reset_notes()
        self._band_images = set()
        self._band_media_bytes = 0
        self._band_charts_lost = 0
        self._bookmarks_seen = set()
        self._bookmark_ids = set()
        self._toc_count = 0
        self._toc_scans = 0
        self._reset_revisions()
        self._reset_shapes()
        self._reset_styles()
        document_xml = self._open_archive(data)
        if self._refuse_tracked_changes and any(self._tracked.values()):
            raise TrackedChangesRefused(*self._tracked.values())

        root = _parse_xml(document_xml)
        if root is None:
            raise RuntimeError("Could not parse word/document.xml.")

        body = _first_child_by_name(root, "body")
        if body is not None and self._comments is not None:
            self._comments.index(body)  # every range, before any block is read
        defaults = self._load_styles()
        self._index_siblings(root)
        self._index_siblings(self._footnotes_root)

        # Canonical title slot: docProps/core.xml dc:title. When absent, the
        # pre-0.2.0 legacy slot -- the first top-level Title-styled paragraph --
        # is consumed instead (see _parse_block_container).
        self._title = self._parse_core_title()
        # Top-level `page` is the first section, and every later one a break holding
        # what differs from the page before it.
        sections, dropped = _sections_of(self, body) if body is not None else ([None], 0)
        self._section_plan = []
        self._section_cursor = 0
        self._section_targets = {}
        page = self._page_of(sections[0], root)
        dropped += _fit_columns(page)
        columns = (page or {}).get("columns")
        self._content_width = Schema.column_text_twips(columns, _content_width_of(sections[0]))
        self._section_columns = Schema.column_count(columns)
        self._plan_sections(sections, page or {})
        dropped += _dropped_by_first_section(sections[0])
        blocks = self._parse_block_container(body, True) if body is not None else []

        doc: dict[str, Any] = {}
        if self._title is not None and self._title != "":
            doc["title"] = self._title
        # meta.author (PHP 0.16.0): dc:creator, beside the title it shares a part with.
        author = self._parse_core_element("creator")
        if author is not None:
            doc["meta"] = {"author": author}

        # Section geometry and document defaults are surfaced ONLY when they
        # differ from what the writer produces unasked, for the same reason
        # table options are: a Letter portrait page at one-inch margins is what
        # every document written before `page` existed contains.
        if page is not None:
            doc["page"] = page
        doc.update(defaults)

        if dropped > 0:
            self._note_once("/page", "layout-not-preserved", dropped)
        if self._preserve_tracked_changes and any(self._tracked.values()):
            blocks = self._keep_revisions(blocks, root)
        elif self._mark_carried:
            # Accepting a deleted paragraph mark joins it to the next paragraph, as Word does.
            blocks = revisions.accepted_blocks(blocks)
        doc["blocks"] = blocks
        if self._comments is not None:
            doc["blocks"], comments, lost = self._comments.finish(blocks)
            if comments:
                doc["comments"] = comments
            for note in lost:
                self._report(note)
        if self._notes:
            doc["unrepresented"] = self._notes
        # Counts only, and only when there are any: a document with no revisions reads
        # exactly as it did before the signal existed.
        if any(self._tracked.values()):
            doc["trackedChanges"] = {"present": True, **self._tracked}
        # A .dotx reads exactly like its .docx twin, and says so.
        if self._source_kind == office_template.TEMPLATE:
            doc["sourceKind"] = office_template.TEMPLATE
        return doc

    def _page_of(self, sect_pr: ET.Element | None, document: ET.Element | None = None) -> dict[str, Any] | None:
        """A section as a page object: its geometry, its bands (through what it inherits)
        and its decoration, in the order the schema lists them. `document` is given for
        the first section only: the page colour is the document's."""
        if sect_pr is None:
            return None

        def lose() -> None:
            self._note_once("/page", "layout-not-preserved")

        page = _parse_page(sect_pr, lose) or {}
        page.update(self._parse_bands(sect_pr))
        page.update(_parse_page_decoration(sect_pr, document, lose))
        columns, _ = _parse_columns(sect_pr)
        if columns is not None:
            page["columns"] = columns
        return page or None

    def _plan_sections(self, sections: list[ET.Element | None], first: dict[str, Any]) -> None:
        """What ending each section does to the blocks. `w:type` says how a section
        STARTS, so the break between sections k-1 and k is decided by section k's type;
        absent is nextPage. A continuous one of the same size and orientation is a break
        `{start: "continuous"}` that changes only the columns; anything else it changes
        is reported, and the next section is compared with the page the model actually
        has. Mirrors PHP `DocxReader::planSections()`.
        """
        current = first
        for sect_pr in sections[1:]:
            # Its own reports, placed when the section's break is (`_end_section()`).
            outer = self._notes, self._noted
            self._notes, self._noted = [], {}
            before = self._bands_shown.copy(), self._repeated
            following = self._page_of(sect_pr) or {}
            notes = self._notes
            self._notes, self._noted = outer
            known_paper = _paper_known(sect_pr)
            change = _page_change(current, following, known_paper)
            reshaped = "orientation" in change or "size" in change
            type_el = _first_child_by_name(sect_pr, "type") if sect_pr is not None else None
            section_type = _w_attr(type_el, "val") if type_el is not None else None

            dropped = _parse_columns(sect_pr)[1]
            together = section_type == "continuous" and not reshaped
            if together:
                # On the same page: the columns change, and nothing else can. The page goes
                # on showing the bands it had, so nothing was repeated.
                self._bands_shown, self._repeated = before
                dropped += 1 if any(key != "columns" for key in change) else 0
                kept = {key: value for key, value in current.items() if key != "columns"}
                if "columns" in following:
                    kept["columns"] = following["columns"]
                following = kept
            else:
                dropped += 0 if section_type in (None, "nextPage", "continuous") else 1
                if not known_paper:
                    following = {key: value for key, value in following.items() if key != "size"}
                    if "size" in current:
                        following["size"] = current["size"]
            # The page the model has can be narrower than the section's own.
            dropped += _fit_columns(following)
            change = _page_change(current, following, known_paper)
            if together:
                change = {"start": "continuous", **({"columns": change["columns"]} if "columns" in change else {})}
            current = following
            dropped += 1 if _restarts(sect_pr, True) else 0
            dropped += 0 if known_paper else 1
            self._section_plan.append(
                {
                    "break": change,
                    "width": Schema.column_text_twips(current.get("columns"), _content_width_of(sect_pr)),
                    "columns": Schema.column_count(current.get("columns")),
                    "dropped": dropped,
                    "notes": notes,
                }
            )

    def _end_section(self, blocks: list[dict[str, Any]]) -> None:
        """The section the top-level walk has just passed the end of."""
        if self._section_cursor >= len(self._section_plan):
            return
        plan = self._section_plan[self._section_cursor]
        self._section_cursor += 1
        self._content_width = plan["width"]
        self._section_columns = plan["columns"]
        at = f"/blocks/{len(blocks)}"
        for note in plan["notes"]:
            self._report({**note, "where": at + note["where"]})
        if plan["dropped"] > 0:
            self._report({"where": at, "kind": "layout-not-preserved", "count": plan["dropped"]})
        blocks.append({"type": "pageBreak", "page": plan["break"]})

    def _note_once(self, where: str, kind: str, count: int = 1) -> None:
        """More of `kind` at `where`: one entry a pair, counted. Never document text."""
        note = self._noted.get((where, kind))
        if note is not None:
            note["count"] += count
        else:
            self._report({"where": where, "kind": kind, "count": count})

    def _report(self, note: dict[str, Any]) -> None:
        """A note of its own, whatever else was noted at its place."""
        self._notes.append(note)
        self._noted.setdefault((note["where"], note["kind"]), note)

    def _lose(self) -> None:
        """A formatting value the model does not take (an unknown border style, a size of 0):
        left out, and counted."""
        if self._lost is not None:
            self._lost += 1
        else:
            self._note_once(self._shape_where, "format-approximated")

    def _style_border(self, edge: ET.Element | None) -> dict[str, Any] | None:
        """`_parse_border_edge()` for an edge a style draws, which many blocks may have: read
        once, and what it loses is told for each."""
        if edge is None:
            return None
        known = self._style_borders.get(edge)
        if known is None:
            lost: list[None] = []
            known = self._style_borders[edge] = (_parse_border_edge(edge, lambda: lost.append(None)), len(lost))
        border, count = known
        for _ in range(count):
            self._lose()
        return None if border is None else dict(border)

    def _parse_bands(self, sect_pr: ET.Element) -> dict[str, dict[str, Any]]:
        """The section's headers and footers, by model key, in `Schema.PAGE_BANDS` order.

        `header` / `footer` from the DEFAULT references, and (PHP 0.16.0)
        `firstHeader` / `firstFooter` from the FIRST ones while `w:titlePg` is
        on, `evenHeader` / `evenFooter` from the EVEN ones while settings turn on
        `w:evenAndOddHeaders`. A switch that is off makes its references nothing,
        as in Word. A variant naming the same part as the default is not
        repeated; one with no part, or an empty part, while the default has
        content, is `{"blocks": []}`: that page shows no header in Word, and the
        model says so. Mirrors PHP `DocxReader::parseBands()`.
        """
        title_pg_el = _first_child_by_name(sect_pr, "titlePg")
        title_pg = title_pg_el is not None and _toggle_on(_w_attr(title_pg_el, "val"))
        # A reference a section leaves out is inherited from the section before.
        for kind in ("header", "footer"):
            for ref_type in ("default", "first", "even"):
                own_target = self._band_target(sect_pr, kind, ref_type)
                if own_target is not None:
                    self._section_targets.setdefault(kind, {})[ref_type] = own_target
        found: dict[str, dict[str, Any]] = {}
        for kind in ("header", "footer"):
            default = self._section_targets.get(kind, {}).get("default")
            band = self._band_part_once(default, kind) if default is not None else None
            if band is not None:
                found[kind] = band
            for variant_type, on in (("first", title_pg), ("even", self._even_and_odd_headers)):
                if not on:
                    continue
                key = variant_type + kind.capitalize()
                target = self._section_targets.get(kind, {}).get(variant_type)
                if target is not None and target == default:
                    self._bands_shown.pop(key, None)
                    continue
                variant = self._band_part_once(target, key) if target is not None else None
                if variant is None and band is not None:
                    variant = self._one_band({"blocks": []})
                if variant is not None:
                    found[key] = variant
        return {key: found[key] for key in Schema.PAGE_BANDS if key in found}

    def _band_target(self, sect_pr: ET.Element, kind: str, ref_type: str) -> str | None:
        """The part name (`header1.xml`) a reference of this type names, or None.

        The last reference of a type wins, as it always has for the default; a
        reference with no type is the default. PHP `bandTarget()`.
        """
        name: str | None = None
        for node in list(sect_pr):
            node_type = _w_attr(node, "type")
            if _local(node.tag) == f"{kind}Reference" and (node_type if node_type is not None else "default") == ref_type:
                target = self._rels.get(_w_attr(node, "id") or "", {}).get("target")
                name = target.replace("\\", "/").lstrip("/") if isinstance(target, str) else None
        return name

    def _band_part_once(self, name: str, key: str) -> dict[str, Any] | None:
        """`_parse_band_part()`, once per part: sections and keys share parts, and what a part
        could not hold is reported once for each key it is shown under. A change back to a part
        already shown repeats it: past the read's limit the page keeps the band it has (a first
        page, which inherits none, has none), and that is reported. One that is merely inherited
        costs nothing. PHP `bandPartOnce()`."""
        inherits = key not in ("firstHeader", "firstFooter")
        shown = self._bands_shown.get(key) if inherits else None
        if name not in self._band_cache:
            outer = self._notes, self._noted
            self._notes, self._noted = [], {}
            band = self._parse_band_part(name, key)
            self._band_notes[name], (self._notes, self._noted) = self._notes, outer
            self._band_cache[name] = None if band is None else self._one_band(band)
        else:
            band = self._band_cache[name]
            if band is not None and shown != name and not self._repeats(("band", name), band):
                self._note_once(f"/page/{key}", "layout-not-preserved")
                return self._band_cache[shown] if shown is not None else None
        if (name, key) not in self._band_noted:
            self._band_noted.add((name, key))
            for note in self._band_notes[name]:
                self._report({**note, "where": f"/page/{key}"})
        self._bands_shown[key] = name
        return self._band_cache[name]

    def _one_band(self, band: dict[str, Any]) -> dict[str, Any]:
        """The one object that stands for this band and every band equal to it. A picture is
        told by its digest, taken once for each part: its data may be megabytes."""
        out: list[str] = []
        stack: list[Any] = [band]
        while stack:
            value = stack.pop()
            if isinstance(value, dict):
                out.append(f"{{{len(value)}")
                for key in sorted(value):
                    inner = value[key]
                    picture = self._picture_digests.get(id(inner)) if key == "src" and value.get("type") == "image" else None
                    # As an object no value of the model is: a picture never equals a text.
                    stack.append(inner if picture is None else {"": picture})
                    stack.append(key)
            elif isinstance(value, list):
                out.append(f"[{len(value)}")
                stack.extend(value)
            else:
                out.append(json.dumps(value))
        return self._bands.setdefault(hashlib.sha256("\n".join(out).encode()).digest(), band)

    def _parse_band_part(self, name: str, key: str) -> dict[str, Any] | None:
        """One header or footer part as a band, or None. What one line can hold -- a
        single paragraph of text, nothing else -- is `{left, center, right}`; anything
        richer is `{blocks}`, unless the part is over the size a header may be. `key` is
        the model key it is read for, where what it cannot hold is reported.
        PHP `parseBandPart()`."""
        part = self._band_parts.get(name)
        if part is None:
            return None
        root = _parse_xml(part)
        if root is None:
            return None
        images, extra = _band_overflow(root)
        if (images > 0 or extra > 0) and len(part) <= template_section.PART_LIMIT:
            return self._parse_blocks_band(root, name, key, images)
        self._note_band(key, images, extra)
        p = _first_child_by_name(root, "p")
        if p is None:
            return None
        self._para = {**_NO_PARA, "style": _style_id_of(p)}

        pieces: list[list[str]] = [[]]
        first_run: ET.Element | None = None
        field: list[str] | bool | None = None  # inside a complex field: its instruction so far
        # An explicit stack, as the module's other deep walks: nesting is
        # attacker-supplied. Children are pushed reversed to keep document order.
        stack: list[ET.Element] = list(p)[::-1]
        while stack:
            child = stack.pop()
            name = _local(child.tag)
            if name == "fldSimple":
                token = _field_token(_w_attr(child, "instr") or "")
                if token != "":
                    pieces[-1].append(token)
                else:
                    # Not a token: its cached result is the text (PHP 0.16.0).
                    stack.extend(list(child)[::-1])
            elif name == "r":
                if first_run is None:
                    first_run = child
                stack.extend(list(child)[::-1])
            elif name == "fldChar":
                kind_ = _w_attr(child, "fldCharType")
                if kind_ == "begin":
                    field = []
                elif kind_ == "separate" and isinstance(field, list):
                    token = _field_token("".join(field))
                    pieces[-1].append(token)
                    # A token's cached result ("1", the author) is skipped; any
                    # other field's is its text, as in PHP's blocks band.
                    field = False if token != "" else None
                elif kind_ == "end":
                    field = None
            elif name == "instrText" and isinstance(field, list):
                field.append(_text_content(child))
            elif field is None and name == "t":
                pieces[-1].append(_text_content(child))
            elif field is None and name == "tab":
                pieces.append([])
            elif name in ("hyperlink", "smartTag"):
                stack.extend(list(child)[::-1])
            elif name == "AlternateContent":
                # One branch, never both; one the reader cannot choose is read as its first
                # choice, and reported; an empty one loses nothing.
                branch = shape_reader.branch(child)
                if branch is None:
                    branch = _first_child_by_name(child, "Choice")
                    if branch is not None:
                        self._note_once(f"/page/{key}", "shape")
                if branch is not None:
                    stack.extend(list(branch)[::-1])

        segments = ["".join(piece) for piece in pieces]
        if len(segments) == 1:
            align = self._align_of(_first_child_by_name(p, "pPr"))
            slots = {align if align in ("center", "right") else "left": segments[0]}
        elif len(segments) == 2:
            slots = {"left": segments[0], "right": segments[1]}
        else:
            slots = {"left": segments[0], "center": segments[1], "right": " ".join(segments[2:])}

        band: dict[str, Any] = {k: slots[k] for k in ("left", "center", "right") if slots.get(k, "") != ""}
        if not band:
            return None

        r_pr = _first_child_by_name(first_run, "rPr") if first_run is not None else None
        look = self._run_style(r_pr)
        if look is not None:
            styled = look[0]
            if styled.get("sz", style_sheet.SIZE) != 18:
                band["size"] = styled.get("sz", style_sheet.SIZE) / 2
            if styled.get("color") != "6B7280":
                band["color"] = "#" + (styled.get("color") or "000000")
            if (
                any(styled.get(flag) for flag in ("b", "i", "caps", "smallCaps"))
                or styled.get("u", "none") != "none"
                or styled.get("font", style_sheet.FONT) != self._default_font
            ):
                self._note_once(f"/page/{key}", "run-style-dropped")  # a line of text, a size and a colour: nothing else
            return band
        sz = finite_number(_w_attr(_first_child_by_name(r_pr, "sz"), "val"))
        if sz is not None and php_int(sz) != 18 and php_int(sz) > 0:
            band["size"] = php_int(sz) / 2
        color = (_w_attr(_first_child_by_name(r_pr, "color"), "val") or "").upper()
        if _HEX6_BARE_RE.match(color) and color != "6B7280":
            band["color"] = "#" + color
        return band

    def _parse_blocks_band(self, root: ET.Element, name: str, key: str, pictures: int) -> dict[str, Any] | None:
        """A header or footer as `{blocks: [...]}`, read by the body's own block reader
        against the part's OWN relationships. What even blocks cannot hold is reported:
        pictures that became no image block as `image`, charts as `chart`. A page break
        is dropped: it means nothing in a running header. PHP `parseBlocksBand()`."""
        rels, self._rels = self._rels, self._band_rels.get(name, {})
        self._in_band = True
        self._band_charts_lost = 0
        self._index_siblings(root)
        self._shape_where = f"/page/{key}"
        try:
            blocks = self._parse_block_container(root)
        finally:
            self._rels = rels
            self._in_band = False
            self._shape_where = "/blocks"
        blocks, kept, charts = _band_blocks_only(blocks)
        self._note_band(key, max(0, pictures - kept - charts - self._band_charts_lost), 0, charts)
        return {"blocks": blocks} if blocks else None

    def _note_band(self, key: str, images: int, blocks: int, charts: int = 0) -> None:
        """Record what a header or footer held that the model could not."""
        for kind, count in (("image", images), ("nested-block", blocks), ("chart", charts)):
            if count > 0:
                self._report({"where": f"/page/{key}", "kind": kind, "count": count})

    def _band_field(self, node: ET.Element, state: dict[str, Any]) -> str:
        """One piece of a complex field in a header or footer's blocks: a field that is a
        token comes back as it, its cached result skipped; any other keeps its cached
        result as text. `state["field"]` is None outside one, its instruction so far, or
        False while a result is skipped. PHP `bandField()`."""
        if _local(node.tag) == "instrText":
            if isinstance(state["field"], list):
                state["field"].append(_text_content(node))
            return ""
        kind = _w_attr(node, "fldCharType")
        if kind == "begin":
            state["field"] = []
        elif kind == "separate" and isinstance(state["field"], list):
            token = _field_token("".join(state["field"]))
            state["field"] = False if token != "" else None
            return token
        elif kind == "end":
            state["field"] = None
        return ""

    # ─── Styles ──────────────────────────────────────────────────────────

    def _load_styles(self) -> dict[str, Any]:
        """The file's styles, and the styles the writer would give a document with the same
        defaults. Returns those defaults, `defaultFont` and `defaultSize`: what a paragraph with
        no style of its own is set in, where that is not what the writer uses unasked; and
        `styles`, the same for each style the model has."""
        root = _parse_xml(self._styles_xml) if self._styles_xml is not None else None
        if root is None:
            return {}
        self._sheet = StyleSheet(root, self._theme_fonts())
        body = self._sheet.run(None, None)
        self._default_font = body.get("font", style_sheet.FONT)
        size = body.get("sz", style_sheet.SIZE)
        out: dict[str, Any] = {}
        if self._default_font != "Calibri":
            out["defaultFont"] = self._default_font
        if size != 22:
            out["defaultSize"] = _points_from(size, 2)
        styles = self._file_styles(self._sheet, out)
        if styles:
            out["styles"] = styles
        step = doc_styles.units("indentLeft", doc_styles.effective(out)["list"]["indentLeft"])
        self._list_step = (step, min(LIST_HANGING, step))
        own = _parse_xml(DocxWriter.own_styles(out))
        assert own is not None
        self._own = StyleSheet(own)
        return out

    def _file_styles(self, sheet: StyleSheet, defaults: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """The document's `styles`: the size and spacing of each style the file defines and the
        model has, where it is not the default. Said once here, a value is not repeated on the
        blocks. One the model does not take (a line of an exact height, a space past Word's own
        limit) is left to the blocks to say. PHP `fileStyles()`."""
        out: dict[str, dict[str, Any]] = {}
        for style, (kind, name, style_id) in _STYLE_NAMES.items():
            found = None if style == "paragraph" else sheet.find(kind, name, style_id)
            if found is None and style != "paragraph":
                continue
            character = kind == "character"
            p = {} if character else sheet.paragraph(found, {}, {})
            r = sheet.run(None, found) if character else sheet.run(found, None)
            look: dict[str, int | None] = {
                "size": r.get("sz", style_sheet.SIZE),
                "spaceBefore": None if p.get("beforeAuto") else p.get("before", 0),
                "spaceAfter": None if p.get("afterAuto") else p.get("after", 0),
                "lineHeight": p.get("line", 240) if p.get("lineRule", "auto") == "auto" else None,
                "indentLeft": p.get("left", 0),
                "indentRight": p.get("right", 0),
            }
            if style == "list":
                look["indentLeft"] = self._file_list_step()
                if p.get("contextualSpacing", False):
                    look["spaceBefore"] = look["spaceAfter"] = 0  # items that touch, as the writer's do
            was = doc_styles.effective({**defaults, "styles": out})[style]
            said = {}
            for prop in doc_styles.DEFAULTS[style]:
                units = look[prop]
                if units is None or units == doc_styles.units(prop, was[prop]):
                    continue
                value = _points_from(units, {"size": 2, "lineHeight": 240}.get(prop, 20))
                if doc_styles.allowed(prop, value):
                    said[prop] = value
            if said:
                out[style] = said
        # In the order the writer's table has them, whichever was read first.
        return {style: out[style] for style in doc_styles.DEFAULTS if style in out}

    def _file_list_step(self) -> int | None:
        """How far each level of the file's lists is indented past the one above it, when they
        all agree; else None."""
        step: int | None = None
        for levels in self._levels.values():
            for key, p in levels.items():
                level = int(key) + 1
                left = p.get("left", 0)
                if step is None:
                    step = left if level == 1 else int(left / level)
                if left != min(MAX_INDENT, step * level):
                    return None
        return step

    def _theme_fonts(self) -> dict[str, str | None]:
        """The Latin faces of the document's theme, which a style names as "minor" and "major"."""
        root = _parse_xml(self._theme_xml) if self._theme_xml is not None else None
        scheme = _first_descendant_by_name(root, "fontScheme") if root is not None else None
        return {
            which: _w_attr(_first_child_by_name(_first_child_by_name(scheme, which + "Font"), "latin"), "typeface") or None
            for which in ("minor", "major")
        }

    def _index_siblings(self, root: ET.Element | None) -> None:
        if root is None or self._sheet is None:
            return
        for parent in root.iter():
            before: ET.Element | None = None
            for node in parent:
                if _local(node.tag) not in ("p", "tbl", "sdt", "customXml"):
                    continue
                self._siblings[node] = (before, None)
                if before is not None:
                    self._siblings[before] = (self._siblings[before][0], node)
                before = node

    def _enter(self, as_: str, bold: bool = False, cell: dict[str, Any] | None = None) -> Callable[[], None]:
        """Into blocks the writer sets as `as_` (a footnote, a quote, a cell); the answer leaves
        them again."""
        was = self._plain_as, self._cell_bold, self._cell_style, self._para, self._para_lost
        self._plain_as, self._cell_bold, self._cell_style, self._para_lost = as_, bold, cell or _NO_CELL_STYLE, {}

        def leave() -> None:
            self._plain_as, self._cell_bold, self._cell_style, self._para, self._para_lost = was

        return leave

    def _enter_paragraph(
        self, p: ET.Element, num_pr: tuple[int, int] | None, outline: int | None, inside_quote: bool, plain: bool
    ) -> tuple[dict[str, Any], int | None, tuple[int, int] | None]:
        """What a paragraph's style makes it: a heading by its name or its outline level (9 is
        body text), a list item by its numbering. And the style the writer will give it, kept in
        `_para` while its runs are read. `num_pr` and `outline` are what it says itself."""
        style = _style_id_of(p)
        direct = style_sheet.p_pr(_first_child_by_name(p, "pPr"))
        sheet = self._sheet
        look = sheet.paragraph(style, self._cell_style["p"], direct) if sheet is not None else {}

        heading = _HEADING_STYLE.match(style or "")
        if heading is not None:
            level: int | None = int(heading.group(1))
        else:
            level = sheet.heading_level(style) if outline is None and sheet is not None else None
            outline = look.get("outline") if outline is None else outline
            if level is None and outline is not None and outline < 9:
                level = max(1, outline + 1)
        level = min(level, 6) if level is not None else None

        from_style = False
        if num_pr is None and sheet is not None and "numId" not in direct and look.get("numId", 0) > 0:
            if level is not None:
                self._para_lost["layout-not-preserved"] = None  # a numbered heading: the number is not in the model
            elif look["numId"] in self._numbering and style != "CodeBlock":
                num_pr = (max(0, min(5, look.get("ilvl", 0))), look["numId"])
                from_style = True

        if plain:
            as_ = self._plain_as
        elif num_pr is not None:
            as_ = "ListParagraph"
        elif style == "Quote" and not inside_quote:
            as_ = "Quote"
        else:
            as_ = f"Heading{level}" if level is not None else self._plain_as
        before, after = self._siblings.get(p, (None, None))
        close = look.get("contextualSpacing", False)
        self._para = {
            "style": style,
            "as": as_,
            "bold": self._cell_bold and as_ in (self._plain_as, f"Heading{level}"),
            "item": num_pr[0] if num_pr is not None else None,
            "first": not self._is_item(before),
            "last": not self._is_item(after),
            "numbering": self._levels.get(num_pr[1], {}).get(str(num_pr[0]), {}) if num_pr is not None else {},
            "fromStyle": from_style,
            "afterSame": close and self._same_style(style, before),
            "beforeSame": close and self._same_style(style, after),
        }
        return look, level, num_pr

    def _same_style(self, style: str | None, other: ET.Element | None) -> bool:
        """Whether a neighbour is a paragraph of the same style."""
        if other is None or self._sheet is None or _local(other.tag) != "p":
            return False
        return self._sheet.paragraph_style(_style_id_of(other)) == self._sheet.paragraph_style(style)

    def _is_item(self, other: ET.Element | None) -> bool:
        """Whether a neighbour is a list item, so that the writer sets the two against each other."""
        if other is None or self._sheet is None or _local(other.tag) != "p":
            return False
        look = self._sheet.paragraph(_style_id_of(other), {}, style_sheet.p_pr(_first_child_by_name(other, "pPr")))
        return bool(look.get("numId", 0) > 0)

    def _paragraph_style(self, p_pr: ET.Element | None) -> dict[str, Any]:
        """The paragraph being read, as its style and its place in a list set it."""
        assert self._sheet is not None
        para = self._para
        return self._sheet.paragraph(para["style"], self._cell_style["p"], style_sheet.p_pr(p_pr), para["numbering"], para["fromStyle"])

    def _align_of(self, p_pr: ET.Element | None) -> str | None:
        """A paragraph's alignment, its style's when it has none of its own; None for left."""
        jc = _first_child_by_name(p_pr, "jc")
        if jc is not None or self._sheet is None:
            return _ALIGNMENTS.get(_w_attr(jc, "val") or "")
        return _ALIGNMENTS.get(self._paragraph_style(p_pr).get("jc", ""))

    def _paragraph_properties(self, p_pr: ET.Element | None) -> dict[str, Any]:
        """A paragraph's own properties, plus what its style gives it where the writer's own
        style would not. A value the paragraph states itself is kept as it is, except a space
        that contextual spacing closes. `align` is `_align_of()`'s."""
        props = _parse_paragraph_properties(p_pr, self._lose, "auto" if self._sheet is not None else "")
        if self._sheet is None or self._own is None:
            return props
        para, item = self._para, self._para["item"]
        look = self._paragraph_style(p_pr)
        was = self._own.paragraph(para["as"], {}, {})
        approximated = False

        # Space either side. Between two paragraphs of a style with contextual spacing there is
        # none; HTML's automatic spacing is 14pt, and none in a list.
        space: dict[str, int] = {}
        for side, key, same in (("before", "spaceBefore", "afterSame"), ("after", "spaceAfter", "beforeSame")):
            space[side] = look.get(side, 0)
            if look.get(side + "Auto", False):
                space[side] = 280 if item is None else 0
                approximated = True
                props.pop(key, None)
            if para[same]:
                space[side] = 0
                props.pop(key, None)
        # The writer's list items touch, and one that says either space has both.
        touch = item is not None and was.get("contextualSpacing", False) and "spaceBefore" not in props and "spaceAfter" not in props
        unasked = (was.get("before", 0) if para["first"] else 0, was["after"] if para["last"] else 0)
        if not touch or (space["before"], space["after"]) != unasked:
            if "spaceBefore" not in props and space["before"] != was.get("before", 0):
                props["spaceBefore"] = _points_from(space["before"], 20)
            if "spaceAfter" not in props and (space["after"] != was["after"] or touch and "spaceBefore" not in props):
                props["spaceAfter"] = _points_from(space["after"], 20)

        if "lineHeight" not in props:
            line, rule = look.get("line", 240), look.get("lineRule", "auto")
            if rule != "auto":
                # A height in points: the multiple of the text's own line that comes to it.
                under = self._sheet.run(para["style"], None, self._cell_style["r"], self._cell_style["key"])
                single = under.get("sz", style_sheet.SIZE) * 12
                line = 240 if rule == "atLeast" and line <= single else php_int_round(line * 240 / single)
                approximated = approximated or line != 240
            if line > 0 and line != was["line"]:
                props["lineHeight"] = _points_from(line, 240)

        left = was.get("left", 0) if item is None else min(MAX_INDENT, self._list_step[0] * (item + 1))
        if "indentLeft" not in props and look.get("left", 0) != left and (item is None or "left" in look):
            props["indentLeft"] = _points_from(look.get("left", 0), 20)
        if "indentRight" not in props and look.get("right", 0) != was.get("right", 0):
            props["indentRight"] = _points_from(look.get("right", 0), 20)
        first = look.get("first", 0)
        approximated = approximated or first != 0 and (item is None or first != -self._list_step[1])

        keeps = look.get("keepNext", False)
        if keeps != was.get("keepNext", False):
            props["keepNext"] = keeps
        if "shading" not in props and look.get("shd"):
            props["shading"] = "#" + look["shd"]
        borders = dict(props.get("borders", {}))
        for edge in BOX_EDGES:
            if edge not in borders:
                drawn = self._style_border(look.get("edge." + edge))
                if drawn is not None and drawn.get("style") != "none":
                    borders[edge] = self._sound_borders({edge: drawn})[edge]
        if borders:
            props["borders"] = borders

        if approximated and self._lost is None:
            self._para_lost["layout-not-preserved"] = None
        order = ("spaceBefore", "spaceAfter", "lineHeight", "indentLeft", "indentRight", "keepNext", "shading", "borders")
        return {key: props[key] for key in order if key in props}

    def _sound_borders(self, found: dict[str, Any]) -> dict[str, Any]:
        """Borders less each value the model does not take."""
        out, dropped = border_rules.clean(found)
        for _ in range(dropped):
            self._lose()
        return out

    def _run_style(self, r_pr: ET.Element | None) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """What a run is set in once its styles are counted, and what of that it says itself.
        None without a styles part."""
        if self._sheet is None:
            return None
        direct = self._sheet.r_pr(r_pr)
        named = _w_attr(_first_child_by_name(r_pr, "rStyle"), "val")
        return self._sheet.run(self._para["style"], named, self._cell_style["r"], self._cell_style["key"], direct), direct

    def _styled_run(
        self, props: dict[str, Any], look: tuple[dict[str, Any], dict[str, Any]] | None, link: str | None, text: str = ""
    ) -> dict[str, Any]:
        """A run's own properties, plus what its styles give it where the writer's own styles
        would not. A value the run states itself is kept as it is; a flag is False only where
        the writer's style would turn it on."""
        props = {key: value for key, value in props.items() if key != _STYLED}
        if look is None or self._own is None:
            return {key: value for key, value in props.items() if value is not False}
        styled, direct = look

        font = styled.get("font", style_sheet.FONT)
        if "font" in props and props["font"] != direct.get("font"):
            del props["font"]  # the theme's face, not the one written beside it
        if not props.get("code") and "font" not in props and font != self._default_font and font.lower() in MONO_FONTS:
            props["code"] = True
        code = bool(props.get("code"))
        was = self._own.run(self._para["as"], "InlineCode" if code else "Hyperlink" if link else None)

        for flag, key in (("bold", "b"), ("italic", "i"), ("underline", "u"), ("strike", "strike"), ("smallCaps", "smallCaps")):
            on = styled.get("u", "none") != "none" if key == "u" else styled.get(key, False)
            unasked = was.get("u", "none") != "none" if key == "u" else was.get(key, False)
            # A header cell's text is bold in the file as well, so it says so either way.
            forced = flag == "bold" and self._para["bold"]
            if on and (not unasked or forced or props.get(flag)):
                props[flag] = True
            elif not on and (unasked or forced):
                props[flag] = False
            else:
                props.pop(flag, None)
        if "color" not in props and styled.get("color", "") != was.get("color", ""):
            props["color"] = "#" + (styled.get("color") or "000000")
        if "highlight" not in props and "hl" not in direct and "shd" not in direct:
            fill = styled.get("hl") or styled.get("shd") or ""
            if fill != "" and fill != was.get("shd", ""):
                props["highlight"] = "#" + fill
        size = styled.get("sz", style_sheet.SIZE)
        if "size" not in props and size != was["sz"]:
            props["size"] = _points_from(size, 2)
        if not code and "font" not in props and font != was["font"]:
            props["font"] = font
        if "letterSpacing" not in props and styled.get("spacing", 0) != 0:
            props["letterSpacing"] = _points_from(styled["spacing"], 20)

        if (
            self._lost is None
            and php_trim(text) != ""
            and (
                any(styled.get(key) for key in ("caps", "vanish", "dstrike", "effect"))
                or styled.get("u", "none") not in ("none", "single")
                or styled.get("vertAlign", "baseline") != "baseline"
                or styled.get("position", 0) != 0
                or styled.get("w", 100) != 100
            )
        ):
            self._para_lost["run-style-dropped"] = None
        return props

    # ─── Archive ─────────────────────────────────────────────────────────

    def _open_archive(self, data: bytes) -> bytes:
        """Pull the parts we need out of the zip and return document.xml.

        Read only verified payloads: archive validation (`SourceArchive`, the
        same bounds and reason codes as PHP and Node) precedes XML parsing, so a
        zip bomb, an unsafe member name or a lying header is refused with
        `ArchiveRefused` before anything is inflated past its declared size.
        """
        archive = SourceArchive.open(data, self._archive_limits)
        self._source_kind = office_template.kind(archive)

        document_xml = archive.read("word/document.xml")
        if document_xml is None:
            raise RuntimeError("No word/document.xml part — not a DOCX file.")

        rels_xml = archive.read("word/_rels/document.xml.rels")
        self._rels = self._parse_rels(rels_xml) if rels_xml is not None else {}
        self._load_footnotes(archive, rels_xml)
        self._comments = DocxComments.load(archive, rels_xml)

        numbering_xml = archive.read("word/numbering.xml")
        self._levels = {}
        self._numbering = (
            self._parse_numbering(numbering_xml) if numbering_xml is not None else {}
        )

        self._core_xml = archive.read("docProps/core.xml")
        # w:evenAndOddHeaders lives in the settings part the document's
        # `settings` relationship names (PHP 0.16.0).
        settings_target = _rel_target_of_type(rels_xml, "settings") if rels_xml is not None else None
        settings_xml = (
            archive.read("word/" + settings_target.replace("\\", "/").lstrip("/"))
            if settings_target is not None
            else None
        )
        self._even_and_odd_headers = settings_xml is not None and _settings_even_and_odd(settings_xml)
        self._styles_xml = archive.read("word/styles.xml")
        theme = _rel_target_of_type(rels_xml, "theme") if self._styles_xml is not None and rels_xml is not None else None
        self._theme_xml = (
            archive.read(theme.lstrip("/") if theme.startswith("/") else "word/" + theme.replace("\\", "/")) if theme is not None else None
        )

        self._media = {}
        self._band_parts = {}
        self._band_rels = {}
        self._chart_parts = {}
        self._tracked = {"insertions": 0, "deletions": 0, "moves": 0, "formatChanges": 0}
        for name in archive.names():
            if _WORD_PART_RE.match(name):
                self._count_tracked_changes(archive.read(name) or b"")
            band_rels = _BAND_RELS_RE.match(name)
            if band_rels is not None:
                # A DOCTYPE leaves the part with no relationships, so nothing resolves.
                self._band_rels[band_rels.group(1)] = self._parse_rels(archive.read(name) or b"")
            if _CHART_PART_RE.match(name):
                self._chart_parts[name[len("word/") :]] = archive.read(name)  # type: ignore[assignment]
            if name.startswith("word/media/"):
                self._media[name[len("word/") :]] = archive.raw(name)  # type: ignore[assignment]
            if _BAND_PART_RE.match(name):
                self._band_parts[name[len("word/") :]] = archive.read(name)  # type: ignore[assignment]

        return document_xml

    def _load_footnotes(self, archive: SourceArchive, rels_xml: bytes | None) -> None:
        """The footnotes part the document's `footnotes` relationship names, and its own relationships.

        Sized by the archive's own limits, as document.xml is (a long legal
        document's footnotes outgrow a header's cap); a part declaring a DOCTYPE
        is not read, and its references then read as nothing. Mirrors PHP
        `loadFootnotes()`.
        """
        self._footnote_nodes = {}
        self._footnote_rels = {}
        self._footnotes_root = None
        target = _rel_target_of_type(rels_xml, "footnotes") if rels_xml is not None else None
        if target is None:
            return
        name = "word/" + target.replace("\\", "/").lstrip("/")
        if target.startswith("/"):
            name = target.lstrip("/")
        xml = archive.read(name)
        if xml is None:
            return
        root = _parse_xml(xml)
        if root is None:
            return
        self._footnotes_root = root
        for node in list(root):
            if _local(node.tag) == "footnote" and _w_attr(node, "type") in (None, "normal"):
                footnote_id = _w_attr(node, "id")
                if footnote_id is not None and footnote_id not in self._footnote_nodes:
                    self._footnote_nodes[footnote_id] = node

        part_rels = archive.read("word/_rels/" + posixpath.basename(name) + ".rels")
        self._footnote_rels = (
            self._parse_rels(part_rels)
            if part_rels is not None
            else {}
        )

    def _footnote_run(self, footnote_id: str) -> dict[str, Any] | None:
        """The model run for a `w:footnoteReference`: `{text: "", footnote: {blocks}}`.

        Its blocks are read by the body's own block reader against the
        footnotes part's relationships. None -- nothing in the model -- for a
        reference in a header, a footer or another footnote (Word allows none), for an
        id with no footnote, and for a footnote with no content. The first reference has the
        footnote as it is in the file, every later one the same accepted blocks.
        """
        if self._in_band or self._in_footnote or footnote_id not in self._footnote_nodes:
            return None
        if footnote_id in self._footnote_cache:
            blocks = self._footnote_once_more(footnote_id, self._footnote_cache[footnote_id])
        else:
            self._nested_seen = False
            blocks = self._footnote_cache[footnote_id] = self._read_footnote(footnote_id)
            if footnote_id in self._nesting_notes:
                # A text box in another footnote has shown it already.
                blocks = self._footnote_once_more(footnote_id, blocks)
            elif self._nested_seen:
                self._nesting_notes.add(footnote_id)
        return None if blocks == [] else {"text": "", "footnote": {"blocks": blocks}}

    def _footnote_once_more(
        self, footnote_id: str, once: list[dict[str, Any]], nested: bool = False
    ) -> list[dict[str, Any]]:
        """The blocks of a footnote already shown, with its changes accepted: the first mark
        has them. None of them past what the read may repeat, which is reported."""
        key = (footnote_id, nested)
        if key not in self._footnote_again:
            self._footnote_again[key] = revisions.accepted_blocks(once)
            if self._preserve_tracked_changes:
                self._rev_unkept += len(revisions.ids(once))
        blocks = self._footnote_again[key]
        if blocks and not self._repeats(("nested footnote" if nested else "footnote", footnote_id), blocks):
            self._note_once(self._shape_where, "structure-not-recovered")
            return []
        return blocks

    def _take_repeated_bytes(self, size: int) -> bool:
        if size > self._max_repeated - self._repeated:
            return False
        self._repeated += size
        return True

    def _repeats(self, what: tuple[str, str], copy: Any) -> bool:
        """Whether this may be shown once more: it is counted when it may, by the size of its
        copy in the model. PHP `repeats()`."""
        if what not in self._weights:
            self._weights[what] = _model_size(copy)
        if self._repeated + self._weights[what] > self._max_repeated:
            return False
        self._repeated += self._weights[what]
        return True

    def _footnote_from_box(self, footnote_id: str) -> list[dict[str, Any]]:
        """The blocks of a footnote a text box refers to: they go after the box, which cannot
        hold the footnote. A box inside a footnote places another footnote's text once in the
        document, and nothing that one refers to in turn, so notes that refer to each other
        neither loop nor multiply. PHP `footnoteFromBox()`."""
        if not self._in_footnote:
            self._in_text_box = False
            try:
                note = self._footnote_run(footnote_id)
            finally:
                self._in_text_box = True
            return note["footnote"]["blocks"] if note is not None else []
        self._nested_seen = self._nested_seen or footnote_id in self._footnote_nodes
        if (
            self._in_nested_note
            or footnote_id == self._open_note
            or footnote_id not in self._footnote_nodes
            or footnote_id in self._nested_notes
        ):
            return []
        self._nested_notes.add(footnote_id)
        shown = footnote_id in self._footnote_cache
        if shown and footnote_id not in self._nesting_notes:
            return self._footnote_once_more(footnote_id, self._footnote_cache[footnote_id])
        self._in_nested_note, self._nested_seen = True, False
        try:
            blocks = self._read_footnote(footnote_id)
        finally:
            self._in_nested_note, nests, self._nested_seen = False, self._nested_seen, True
        if shown:
            return self._footnote_once_more(footnote_id, blocks, True)
        if nests:
            self._nesting_notes.add(footnote_id)
        else:
            self._footnote_cache[footnote_id] = blocks
        return blocks

    def _read_footnote(self, footnote_id: str) -> list[dict[str, Any]]:
        """A footnote's blocks: a story of its own. The revision its mark sits in, the body's
        open move ranges and the text box around the mark are not its own."""
        story = ("_rels", "_rev_arrival", "_rev_departure", "_run_format", "_open_moves", "_in_footnote", "_in_text_box", "_box_spill", "_open_note")
        saved = [(name, getattr(self, name)) for name in story]
        self._rels = self._footnote_rels
        self._rev_arrival = self._rev_departure = self._run_format = None
        self._open_moves = {"from": _MoveRanges(), "to": _MoveRanges()}
        self._in_footnote, self._in_text_box, self._box_spill, self._open_note = True, False, [], footnote_id
        leave = self._enter("FootnoteText")
        try:
            return self._without_refused_in_footnote(self._parse_block_container(self._footnote_nodes[footnote_id]))
        finally:
            for name, value in saved:
                setattr(self, name, value)
            leave()

    def _without_refused_in_footnote(self, blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """A footnote's blocks without what a footnote cannot hold, at any depth (a page
        break, a chart): each counted."""
        out: list[dict[str, Any]] = []
        for block in blocks:
            if block["type"] in Schema.FOOTNOTE_REFUSED_TYPES:
                self._note_once(self._shape_where, "chart" if block["type"] == "chart" else "layout-not-preserved")
                continue
            if block["type"] == "quote":
                block["blocks"] = self._without_refused_in_footnote(block["blocks"])
            for row in block["rows"] if block["type"] == "table" else ():
                for cell in row["cells"]:
                    cell["blocks"] = self._without_refused_in_footnote(cell["blocks"])
            out.append(block)
        return out

    # ─── Tracked changes ─────────────────────────────────────────────────

    def _count_tracked_changes(self, xml: bytes) -> None:
        """Add one part's revision markup to the counts. A move is one passage however many
        runs it spans: counted by the names that tie its source and destination ranges
        together, or, in a file without range markers, by the larger of its source and
        destination element counts. PHP `countTrackedChanges()`."""
        names: set[str] = set()
        moved = {"moveFrom": 0, "moveTo": 0}
        for el, _, _ in _revision_nodes(_revision_root(xml)):
            local = _local(el.tag)
            if local in _REVISION_KINDS:
                self._tracked[_REVISION_KINDS[local]] += 1
            elif local in ("moveFromRangeStart", "moveToRangeStart"):
                names.add(_w_attr(el, "name") or "")
            elif local in moved:
                moved[local] += 1
        self._tracked["moves"] += len(names) if names else max(moved.values())

    def _keep_revisions(self, blocks: list[Any], root: ET.Element) -> list[Any]:
        """What was read with its revisions, brought inside the model's rules, and a note of
        what could not be kept."""
        for part in (root, self._footnotes_root):
            for el, parent, grand in _revision_nodes(part):
                local = _local(el.tag)
                if (
                    local in _UNKEPT_REVISIONS
                    or (parent == "trPr" and local in ("ins", "del"))
                    or (local == "rPrChange" and parent == "rPr" and grand == "pPr")
                ):
                    self._rev_unkept += 1
        if self._emptied:
            carried = revisions.ids(blocks)
            self._rev_unkept += sum(1 for name in self._emptied if name not in carried)
        blocks, changed = revisions.from_read(blocks, {id(again) for again in self._footnote_again.values()})
        self._rev_unkept += changed
        if self._rev_unkept > 0:
            self._report({"where": "/blocks", "kind": "tracked-change", "count": self._rev_unkept})
        in_bands = sum(
            1
            for xml in self._band_parts.values()
            for el, _, _ in _revision_nodes(_revision_root(xml))
            if _local(el.tag) in _REVISION_KINDS or _local(el.tag) in ("moveFrom", "moveTo")
        )
        if in_bands > 0:
            # A header or footer is read as the default read reads it: accepted.
            self._report({"where": "/page", "kind": "tracked-change", "count": in_bands})
        return blocks

    def _preserving(self) -> bool:
        """Whether revisions are read into the model here: asked for, and not in a header,
        a footer or a text box."""
        return self._preserve_tracked_changes and not self._in_band and not self._in_text_box

    def _revision_entry(self, el: ET.Element) -> dict[str, Any]:
        """A revision entry from an element's attributes: a temporary id, the author cleaned
        to the alphabet the model allows, and the date when it is a valid one. Anything
        changed is counted."""
        raw = _w_attr(el, "author") or ""
        author = revisions.clean_author(raw)
        if author != raw or author == "":
            self._rev_unkept += 1
        self._rev_seq += 1
        entry: dict[str, Any] = {"id": f"t{self._rev_seq}", "author": author or revisions.UNKNOWN_AUTHOR}
        date = _w_attr(el, "date")
        if revisions.is_date(date):
            entry["date"] = date
        elif date is not None:
            self._rev_unkept += 1
        return entry

    def _enter_revision(self, node: ET.Element) -> Callable[[Any], None] | None:
        """Read what follows as inside a w:ins, w:del, w:moveFrom or w:moveTo; returns what
        ends it. A second insertion inside an insertion (or deletion inside a deletion) has
        no slot: the outer one is kept, the inner counted, its text read."""
        kind = _REVISION_WRAPPERS[_local(node.tag)]
        arrival = kind in ("insert", "moveTo")
        if (self._rev_arrival if arrival else self._rev_departure) is not None:
            self._rev_unkept += 1
            return None
        entry = self._revision_entry(node)
        if kind in ("moveFrom", "moveTo"):
            name = self._open_moves["from" if kind == "moveFrom" else "to"].innermost()
            if name is not None:
                entry["name"] = name
        if arrival:
            self._rev_arrival = (kind, entry)
        else:
            self._rev_departure = (kind, entry)

        def leave(_: Any) -> None:
            if arrival:
                self._rev_arrival = None
            else:
                self._rev_departure = None

        return leave

    def _move_range(self, node: ET.Element) -> None:
        """A move range's start or end: which name a moveFrom or moveTo inside it belongs to."""
        name = _local(node.tag)
        open_ranges = self._open_moves["from" if name.startswith("moveFrom") else "to"]
        range_id = _w_attr(node, "id") or ""
        if name.endswith("Start"):
            open_ranges.start(range_id, _w_attr(node, "name") or "")
        else:
            open_ranges.end(range_id)

    def _with_revision(self, run: dict[str, Any], with_format: bool = True) -> dict[str, Any]:
        """A run with the revision it is read inside and, unless it is a footnote mark, its
        w:r's formatting change."""
        if not self._preserving():
            return run
        rev: dict[str, Any] = dict(slot for slot in (self._rev_arrival, self._rev_departure) if slot is not None)
        if with_format and self._run_format is not None:
            rev["format"] = self._run_format
        return {**run, "revision": rev} if rev else run

    def _format_entry(self, r_pr: ET.Element | None, link: str | None) -> dict[str, Any] | None:
        """A w:rPr's w:rPrChange as a format entry, `from` holding the old properties as
        model run keys."""
        change = _first_child_by_name(r_pr, "rPrChange")
        if change is None:
            return None
        old = _first_child_by_name(change, "rPr")
        outer, self._lost = self._lost, 0
        props = self._styled_run(self._parse_run_properties(old) if old is not None else {}, self._run_style(old), link)
        lost, self._lost = self._lost, outer
        from_ = {key: props[key] for key in revisions.RUN_FORMAT_KEYS if key in props}
        return {**self._revision_entry(change), "from": self._sound_from(from_, lost)}

    def _sound_from(self, old: dict[str, Any], lost: int) -> dict[str, Any]:
        """Old formatting without what a change's `from` does not take (a negative indent, a
        font name with control characters). One change is counted when any went, here or as it
        was read (`lost`)."""
        sound = {key: value for key, value in old.items() if revisions.from_value_ok(key, value)}
        if len(sound) < len(old) or lost > 0:
            self._rev_unkept += 1
        return sound

    def _paragraph_revision(self, p_pr: ET.Element | None, style: str | None) -> dict[str, Any] | None:
        """A paragraph's own revision: its mark's insertion or deletion and its w:pPrChange.
        A moved mark has no slot and reads as an insertion or a deletion; a style or
        numbering change has none either and is counted."""
        if p_pr is None or not self._preserving():
            return None
        rev: dict[str, Any] = {}
        mark = _first_child_by_name(p_pr, "rPr")
        for local, kind in (("ins", "insert"), ("moveTo", "insert"), ("del", "delete"), ("moveFrom", "delete")):
            el = _first_child_by_name(mark, local)
            if el is None:
                continue
            if kind in rev or local in ("moveTo", "moveFrom"):
                self._rev_unkept += 1
            if kind not in rev:
                rev[kind] = self._revision_entry(el)
        change = _first_child_by_name(p_pr, "pPrChange")
        if change is not None:
            old = _first_child_by_name(change, "pPr")
            old_style = _w_attr(_first_child_by_name(old, "pStyle"), "val")
            if old_style != style or (_first_child_by_name(old, "numPr") is None) != (_first_child_by_name(p_pr, "numPr") is None):
                self._rev_unkept += 1  # a style or list change: the model keeps the paragraph as it is now
            entry = self._revision_entry(change)
            align = self._align_of(old)
            outer, self._lost = self._lost, 0
            props = self._paragraph_properties(old)
            lost, self._lost = self._lost, outer
            entry["from"] = self._sound_from({**({"align": align} if align is not None else {}), **props}, lost)
            rev["format"] = entry
        return rev or None

    def _flattened(self, p: dict[str, Any]) -> list[dict[str, Any]]:
        """Runs for a place the model holds as plain text (a code block, the title): every
        revision accepted there, and counted."""
        if not self._preserve_tracked_changes:
            return p["runs"]
        carrier = {"type": "paragraph", "runs": p["runs"]}
        if p["revision"] is not None:
            carrier["revision"] = p["revision"]
        self._rev_unkept += revisions.accept_blocks([carrier])[1][0]
        return revisions.accept_runs(p["runs"])

    def _parse_core_title(self) -> str | None:
        """dc:title from docProps/core.xml -- None when missing or empty."""
        return self._parse_core_element("title")

    def _parse_core_element(self, local_name: str) -> str | None:
        """One Dublin Core element's text from docProps/core.xml (`title`,
        `creator`) -- None when the part is missing, unparsable, declares a
        DOCTYPE, or the element is absent or empty. PHP `parseCoreElement()`."""
        if self._core_xml is None:
            return None
        root = _parse_xml(self._core_xml)
        if root is None:
            return None
        element = _first_child_by_name(root, local_name)
        if element is None:
            return None
        content = _text_content(element)
        return None if content == "" else content

    @staticmethod
    def _parse_rels(xml: bytes) -> dict[str, dict[str, Any]]:
        root = _parse_xml(xml)
        if root is None:
            return {}
        rels: dict[str, dict[str, Any]] = {}
        for node in list(root):
            if _local(node.tag) != "Relationship":
                continue
            rel_id = node.get("Id", "")
            if rel_id != "":
                rels[rel_id] = {
                    "target": node.get("Target", ""),
                    "external": node.get("TargetMode", "").lower() == "external",
                }
        return rels

    def _parse_numbering(self, xml: bytes) -> dict[int, bool]:
        """numbering.xml -> numId => ordered bool, from the level-0 numFmt of
        the referenced abstract numbering. Unknown numIds read as unordered. Each
        level's own paragraph properties go to `_levels`."""
        root = _parse_xml(xml)
        if root is None:
            return {}

        abstract_ordered: dict[str, bool] = {}
        abstract_levels: dict[str, dict[str, dict[str, Any]]] = {}
        for node in list(root):
            if _local(node.tag) != "abstractNum":
                continue
            abstract_id = _w_attr(node, "abstractNumId")
            is_ordered: bool | None = None
            levels: dict[str, dict[str, Any]] = {}
            for lvl in list(node):
                if _local(lvl.tag) != "lvl":
                    continue
                ilvl = _w_attr(lvl, "ilvl") or ""
                if ilvl == "0" and is_ordered is None:
                    fmt = _first_child_by_name(lvl, "numFmt")
                    is_ordered = fmt is not None and _w_attr(fmt, "val") in _ORDERED_FORMATS
                if ilvl in _LIST_LEVELS and ilvl not in levels:
                    levels[ilvl] = style_sheet.p_pr(_first_child_by_name(lvl, "pPr"))
            if abstract_id is not None:
                abstract_ordered[abstract_id] = is_ordered or False
                abstract_levels[abstract_id] = levels

        mapping: dict[int, bool] = {}
        for node in list(root):
            if _local(node.tag) != "num":
                continue
            num_id = _w_attr(node, "numId")
            ref = _first_child_by_name(node, "abstractNumId")
            abstract_id = _w_attr(ref, "val") if ref is not None else None
            if num_id is not None:
                mapping[_int_of(num_id)] = abstract_ordered.get(abstract_id or "", False)
                self._levels[_int_of(num_id)] = abstract_levels.get(abstract_id or "", {})
        return mapping

    # ─── Block-level parsing ─────────────────────────────────────────────

    def _parse_block_container(
        self,
        container: ET.Element,
        top_level: bool = False,
        inside_quote: bool = False,
    ) -> list[dict[str, Any]]:
        """Walk a block container (w:body, w:tc, w:sdtContent, …) into model
        blocks, grouping consecutive list / code / quote paragraphs.

        `inside_quote` marks content already wrapped by a `lastword:quote` sdt,
        so its Quote-styled paragraphs read as plain paragraphs instead of
        nesting another quote. Recursion is bounded by the part's own nesting limit.
        """
        blocks: list[dict[str, Any]] = []
        pending_list: list[dict[str, Any]] = []
        pending_code: list[str] = []
        pending_code_language: str | None = None
        pending_quote: list[dict[str, Any]] = []

        def flush_list() -> None:
            nonlocal pending_list
            if self._preserve_tracked_changes:
                pending_list = _without_emptied_items(pending_list)
            if pending_list:
                blocks.append(_assemble_list(pending_list))
                pending_list = []

        def flush_code() -> None:
            nonlocal pending_code, pending_code_language
            if pending_code:
                block: dict[str, Any] = {"type": "code"}
                if pending_code_language is not None:
                    block["language"] = pending_code_language
                block["text"] = "\n".join(pending_code)
                blocks.append(block)
                pending_code = []
                pending_code_language = None

        def flush_quote() -> None:
            nonlocal pending_quote
            if pending_quote:
                blocks.append({"type": "quote", "blocks": pending_quote})
                pending_quote = []

        def flush_all() -> None:
            flush_list()
            flush_code()
            flush_quote()

        section_ended = False
        # Inside a table of contents: the child index of the paragraph that ends it and
        # the end itself. Its paragraphs are Word's cached entries, which the toc block
        # regenerates, so they are skipped.
        toc_until: tuple[int, ET.Element] | None = None
        children = self._block_children(container)
        for index, node in enumerate(children):
            if section_ended:
                flush_all()
                self._end_section(blocks)
                section_ended = False
            if (
                top_level
                and _local(node.tag) == "p"
                and _first_child_by_name(_first_child_by_name(node, "pPr"), "sectPr") is not None
            ):
                section_ended = True  # after this paragraph, whatever it turns out to hold
            name = _local(node.tag)
            if toc_until is not None:
                if index < toc_until[0]:
                    continue
                # The paragraph the TOC ends in: what follows the end is the document's.
                tail = self._paragraph_part(node, toc_until[1], False)
                toc_until = None
                blocks.extend(tail)
                continue
            if name == "p" and not self._in_band and not self._in_footnote:
                toc = _toc_start(node)
                if toc is not None:
                    # A TOC becomes a toc block only where the model can hold one -- top
                    # level, within the cap -- and only when its end is found. Anything
                    # else reads as its text.
                    levels, begin = toc
                    close = None
                    if top_level and self._toc_count < Schema.MAX_TOCS:
                        if self._toc_scans < _MAX_TOC_SCANS:
                            close = _toc_close(children, index, begin)
                        self._toc_scans += 1
                    if close is None:
                        self._note_once("/blocks", "structure-not-recovered")
                    else:
                        flush_all()
                        blocks.extend(self._paragraph_part(node, begin, True))
                        blocks.append({"type": "toc", **({"levels": levels} if levels != Schema.TOC_LEVELS_DEFAULT else {})})
                        self._toc_count += 1
                        if close[0] == index:
                            blocks.extend(self._paragraph_part(node, close[1], False))
                        else:
                            toc_until = close
                        continue
            if name in _MOVE_RANGES:
                if self._preserving():
                    self._move_range(node)  # a range marker between paragraphs
                continue
            if name == "tbl":
                flush_all()
                blocks.append(self._parse_table(node, inside_quote))
                continue
            if name == "sdt":
                # Only lastword-tagged sdts surface here (_block_children
                # flattens the rest) -- the canonical code / quote carriers.
                flush_all()
                blocks.extend(self._parse_tagged_sdt(node))
                continue
            if name == "AlternateContent":
                # A choice the reader does not understand, with no fallback: its text.
                flush_all()
                blocks.extend(self._text_of_markup(node))
                continue
            if name != "p":
                continue  # unknown body-level construct -- skip

            p = self._parse_paragraph_node(node, inside_quote)
            # A column break is a block only where the model can hold one: a body
            # paragraph or heading at the top level, in a section it reads with columns.
            # Anywhere else it stays the newline it reads as, so the words either side
            # stay apart, and each break is reported.
            split = (
                p["segments"] is not None
                and top_level
                and self._section_columns > 1
                and p["numPr"] is None
                and p["style"] != "CodeBlock"
                and not (p["style"] == "Quote" and not inside_quote)
                and not (p["style"] == "Title" and self._title is None)
            )
            if p["segments"] is not None and not split:
                for _ in range(len(p["segments"]) - 1):
                    self._note_once("/blocks", "layout-not-preserved")

            # Header/footer only: a picture before the paragraph's text -- a logo
            # beside an address -- goes first.
            if p["leading"]:
                flush_all()
                blocks.extend(p["leading"])

            if p["breakBefore"] and (p["numPr"] is not None or p["style"] == "CodeBlock" or p["style"] == "Quote" and not inside_quote):
                self._note_once(self._shape_where, "layout-not-preserved")  # nothing breaks inside a list, code or a quote

            # Lists group before style handling -- numPr wins.
            if p["numPr"] is not None:
                flush_code()
                flush_quote()
                ilvl, num_id = p["numPr"]
                ordered = self._numbering.get(num_id, False)
                # A change of orderedness at the top level starts a new list.
                if pending_list and ilvl == 0 and pending_list[0]["ordered"] != ordered:
                    flush_list()
                own = {**({"align": p["align"]} if p["align"] is not None else {}), **p["props"]}
                item = {"ilvl": ilvl, "ordered": ordered, "runs": p["runs"], "props": own}
                mark = {k: v for k, v in (p["revision"] or {}).items() if k in revisions.ITEM_KINDS}
                if mark and self._preserving() and not revisions.has_text(p):
                    self._rev_unkept += len(mark)  # an empty item's mark is accepted
                    if "delete" in mark and not p["runs"]:
                        item["gone"] = True
                elif mark:
                    item["revision"] = mark
                pending_list.append(item)
                if p["revision"] is not None and "format" in p["revision"]:
                    self._rev_unkept += 1  # a list item has no paragraph formatting to change
                continue

            if p["style"] == "CodeBlock":
                flush_list()
                flush_quote()
                if not pending_code and p["codeLanguage"] is not None:
                    pending_code_language = p["codeLanguage"]
                # Soft line breaks inside a single code paragraph are lines too.
                text = "".join(r["text"] for r in self._flattened(p))
                pending_code.extend(text.split("\n"))
                continue

            if p["style"] == "Quote" and not inside_quote:
                flush_list()
                flush_code()
                para: dict[str, Any] = {"type": "paragraph", "runs": p["runs"]}
                if p["align"] is not None:
                    para["align"] = p["align"]
                para.update(p["props"])
                if p["revision"] is not None and (not self._preserving() or revisions.has_text(p)):
                    para["revision"] = p["revision"]
                elif p["revision"] is not None:
                    self._rev_unkept += len(p["revision"])
                    if "delete" in p["revision"] and not p["runs"]:
                        continue  # an empty paragraph accepted away
                pending_quote.append(para)
                continue

            flush_all()

            if top_level and p["style"] == "Title" and self._title is None:
                self._title = _plain_text(self._flattened(p))
                if self._sheet is not None:
                    self._note_once(self._shape_where, "layout-not-preserved")  # the title is kept, but no longer stands on the page
                continue

            # Images render as their own blocks; text in the same paragraph
            # (unusual, but legal) still becomes a paragraph first.
            has_text = _plain_text(p["runs"]) != ""
            # A paragraph with a picture is the picture, unless something in it shows.
            has_runs = has_text or _has_note(p["runs"]) or bool(p["runs"]) and not p["images"]

            revision: dict[str, Any] = {}
            if p["revision"] is not None:
                # A read that accepts every change joins the paragraph by its mark, whatever its runs are.
                shows = revisions.has_text(p) if self._preserving() else bool(p["runs"])
                if has_runs and shows:
                    revision = {"revision": p["revision"]}
                else:
                    self._rev_unkept += len(p["revision"])  # a paragraph the model does not keep: no text

            level = p["level"]
            if p["breakBefore"]:
                # A page break block, where the model takes one and there is not one already.
                if not top_level or self._in_band or self._in_footnote or self._in_text_box:
                    self._note_once(self._shape_where, "layout-not-preserved")
                elif blocks and blocks[-1]["type"] != "pageBreak" and (has_text or p["images"]):
                    blocks.append({"type": "pageBreak"})

            if split:
                # The paragraph between breaks, each break a block. The paragraph mark ends
                # the last piece, so its revision goes there; its pictures and any page
                # break follow, as for a paragraph that does not split.
                last = {"runs": p["segments"][-1]}
                marked = p["revision"] is not None and (revisions.has_text(last) if self._preserving() else bool(last["runs"]))
                if p["revision"] is not None and not marked:
                    self._rev_unkept += len(p["revision"])
                for k, segment in enumerate(p["segments"]):
                    if k > 0:
                        blocks.append({"type": "columnBreak"})
                    if not segment:
                        continue
                    piece: dict[str, Any] = (
                        {"type": "heading", "level": level, "runs": segment}
                        if level is not None and _plain_text(segment) != ""
                        else {"type": "paragraph", "runs": segment}
                    )
                    if p["align"] is not None:
                        piece["align"] = p["align"]
                    piece.update(copy.deepcopy(p["props"]) if k > 0 else p["props"])
                    if k == len(p["segments"]) - 1 and marked:
                        piece["revision"] = p["revision"]
                    blocks.append(piece)
                blocks.extend(p["images"])
                if p["pageBreak"]:
                    blocks.append({"type": "pageBreak"})
                continue

            if p["pageBreak"] and not has_text and not p["images"] and not _has_note(p["runs"]):
                blocks.append({"type": "pageBreak"})
                continue

            if level is not None and has_text:
                heading: dict[str, Any] = {
                    "type": "heading",
                    "level": level,
                    "runs": p["runs"],
                }
                if p["align"] is not None:
                    heading["align"] = p["align"]
                heading.update(p["props"])
                heading.update(revision)
                blocks.append(heading)
            elif has_runs:
                para = {"type": "paragraph", "runs": p["runs"]}
                if p["align"] is not None:
                    para["align"] = p["align"]
                para.update(p["props"])
                para.update(revision)
                blocks.append(para)
            elif not has_text and not p["images"] and p["bottomBorder"]:
                blocks.append({"type": "hr"})
            elif not p["images"] and "delete" not in (p["revision"] or {}) and _mark_deleted_before(blocks):
                # An empty paragraph is read as nothing, except where the one before it has a
                # deleted mark: accepting that joins it to THIS paragraph, which is where the
                # joined text ends. Dropped, the join would run on into the next one.
                para = {"type": "paragraph", "runs": []} if level is None else {"type": "heading", "level": level, "runs": []}
                if p["align"] is not None:
                    para["align"] = p["align"]
                para.update(p["props"])
                if not self._preserve_tracked_changes:
                    para[revisions.JOIN_TARGET] = True
                blocks.append(para)

            blocks.extend(p["images"])

            if p["pageBreak"]:
                blocks.append({"type": "pageBreak"})

        flush_all()
        if section_ended:
            self._end_section(blocks)

        return blocks

    def _paragraph_part(self, p: ET.Element, at: ET.Element, before: bool) -> list[dict[str, Any]]:
        """What a paragraph holds before (or after) the element `at` -- what stands beside a
        TOC -- as the blocks it reads as: a paragraph when there is text or anything without
        text that has a run (a comment's point, a bookmark), then its pictures.
        PHP `paragraphPart()`."""
        cut = self._cut_at(p, at, before)
        if cut is None:
            return []
        read = self._parse_paragraph_node(cut, plain=True)
        if _plain_text(read["runs"]) == "" and not _has_note(read["runs"]) and (read["images"] or not read["runs"]):
            return read["images"]
        para: dict[str, Any] = {"type": "paragraph", "runs": read["runs"]}
        if read["align"] is not None:
            para["align"] = read["align"]
        return [{**para, **read["props"]}, *read["images"]]

    def _cut_at(self, p: ET.Element, at: ET.Element, before: bool) -> ET.Element | None:
        """The part of a paragraph before (or after) `at`, whatever elements `at` is inside of:
        each of those is cut too, and keeps its properties, but a simple field with no text on
        this side is left out: it would be a second field. The rest are the paragraph's own
        elements, so what is known about them (a run's comments) still holds."""
        path = _path_to(p, at)
        if path is None:
            return None
        out: ET.Element | None = None
        inside: list[ET.Element] = []
        for k in range(len(path) - 2, -1, -1):
            whole, through = path[k], path[k + 1]
            part = ET.Element(whole.tag, dict(whole.attrib))
            passed = False
            for child in whole:
                if child is through:
                    passed = True
                    part.extend(inside)
                elif passed != before or _local(child.tag) in ("pPr", "rPr"):
                    part.append(child)
            if self._comments is not None:
                self._comments.part_of(part, whole)
            bare = _local(whole.tag) == "fldSimple" and not any(_local(el.tag) == "t" and el.text for el in part.iter())
            inside = [child for child in part if _local(child.tag) not in ("pPr", "rPr")] if bare else [part]
            out = part
        return out

    def _block_children(self, container: ET.Element) -> list[ET.Element]:
        """Children of a block container, descending into w:customXml and
        unknown w:sdt wrappers so wrapped content degrades instead of vanishing.

        Sdts carrying a `lastword:` tag (the canonical code / quote metadata
        slots) are returned as-is for `_parse_tagged_sdt()`.
        """
        out: list[ET.Element] = []
        # Explicit stack rather than recursion: this nesting is attacker-supplied.
        # Depth-first, in document order -- identical to the peers' recursion.
        stack: list[Any] = [iter(list(container))]
        while stack:
            node = next(stack[-1], None)
            if node is None:
                stack.pop()
                continue
            name = _local(node.tag)
            if name in ("p", "tbl") or name in _MOVE_RANGES:
                out.append(node)
            elif name == "sdt":
                if self._lastword_sdt_tag(node) is not None:
                    out.append(node)
                    continue
                content = _first_child_by_name(node, "sdtContent")
                if content is not None:
                    stack.append(iter(list(content)))
            elif name == "customXml":
                stack.append(iter(list(node)))
            elif name == "AlternateContent":
                # No depth cap between blocks: the part's nesting limit already bounds this
                # walk, and a cap here would drop the paragraphs under it.
                branch = shape_reader.branch(node)
                if branch is None:
                    out.append(node)  # read as its text
                else:
                    stack.append(iter(list(branch)))
            # sectPr, bookmarkStart, proofErr, altChunk, … -- skipped
        return out

    @staticmethod
    def _lastword_sdt_tag(sdt: ET.Element) -> str | None:
        """The sdt's w:tag when it is one of ours (`lastword:code[:{lang}]` or
        `lastword:quote`); None for foreign / untagged sdts."""
        sdt_pr = _first_child_by_name(sdt, "sdtPr")
        tag_node = _first_child_by_name(sdt_pr, "tag") if sdt_pr is not None else None
        tag = _w_attr(tag_node, "val") if tag_node is not None else None
        if tag is None:
            return None
        is_code = tag == SDT_TAG_CODE or tag.startswith(SDT_TAG_CODE + ":")
        if is_code or tag == SDT_TAG_QUOTE:
            return tag
        return None

    def _parse_tagged_sdt(self, sdt: ET.Element) -> list[dict[str, Any]]:
        """A `lastword:`-tagged sdt -> the code or quote block it carries."""
        tag = self._lastword_sdt_tag(sdt)
        content = _first_child_by_name(sdt, "sdtContent")
        if tag is None or content is None:
            return []

        if tag == SDT_TAG_QUOTE:
            leave = self._enter("Quote", cell=self._cell_style)
            try:
                return [{"type": "quote", "blocks": self._parse_block_container(content, False, True)}]
            finally:
                leave()

        # Code: one line per direct w:p child; language from the tag suffix.
        lines: list[str] = []
        for node in list(content):
            if _local(node.tag) == "p":
                lines.append(_plain_text(self._parse_paragraph_node(node)["runs"]))

        block: dict[str, Any] = {"type": "code"}
        prefix = SDT_TAG_CODE + ":"
        if tag.startswith(prefix) and len(tag) > len(prefix):
            block["language"] = tag[len(prefix) :]
        block["text"] = "\n".join(lines)
        return [block]

    def _parse_paragraph_node(self, p: ET.Element, inside_quote: bool = False, plain: bool = False) -> dict[str, Any]:
        """`plain`: only what is left of a paragraph round something else is wanted, as an
        ordinary one."""
        style: str | None = None
        outline_lvl: int | None = None
        num_pr: tuple[int, int] | None = None
        bottom_border = False
        code_language: str | None = None

        p_pr = _first_child_by_name(p, "pPr")
        if p_pr is not None:
            style_node = _first_child_by_name(p_pr, "pStyle")
            if style_node is not None:
                style = _w_attr(style_node, "val")
            outline = _first_child_by_name(p_pr, "outlineLvl")
            if outline is not None:
                value = _w_attr(outline, "val")
                if value is not None and is_numeric(value):
                    outline_lvl = _int_of(value)
            num_pr_node = _first_child_by_name(p_pr, "numPr")
            if num_pr_node is not None:
                ilvl_node = _first_child_by_name(num_pr_node, "ilvl")
                num_id_node = _first_child_by_name(num_pr_node, "numId")
                num_id = (
                    _int_of(_w_attr(num_id_node, "val") or "0")
                    if num_id_node is not None
                    else 0
                )
                if num_id > 0:
                    ilvl = (
                        _int_of(_w_attr(ilvl_node, "val") or "0")
                        if ilvl_node is not None
                        else 0
                    )
                    num_pr = (max(0, min(5, ilvl)), num_id)
            p_bdr = _first_child_by_name(p_pr, "pBdr")
            if p_bdr is not None and _first_child_by_name(p_bdr, "bottom") is not None:
                bottom_border = True

        look, level, num_pr = self._enter_paragraph(p, num_pr, outline_lvl, inside_quote, plain)
        align = self._align_of(p_pr)

        # Pre-0.2.0 code-language bookmark convention (`LastWordCode_{lang}`) --
        # kept for back-compat; the canonical slot is the sdt tag.
        for child in list(p):
            if _local(child.tag) == "bookmarkStart":
                name = _w_attr(child, "name") or ""
                if name.startswith("LastWordCode_"):
                    code_language = name[len("LastWordCode_") :]

        # `leading`: pictures met before any of the paragraph's text, which a header or
        # footer puts first. `field`: see `_band_field()`.
        # `fields`: the complex fields open in body text, outermost first. Field markup
        # that does not balance inside the paragraph is not tracked at all: the paragraph
        # reads as its text, and says so.
        fields_off = not self._in_band and not _fields_balance(p)
        if fields_off:
            self._note_once("/blocks", "structure-not-recovered")
        state: dict[str, Any] = {
            "pageBreak": False,
            "images": [],
            "leading": [],
            "seenText": False,
            "field": None,
            "fields": [],
            "fieldOverflow": 0,
            "fieldsOff": fields_off,
        }
        revision = self._paragraph_revision(p_pr, style)
        if not self._preserve_tracked_changes and not self._in_band and not self._in_text_box and _mark_deleted(p_pr):
            # The default read accepts a deleted paragraph mark too: carried this far, then
            # joined to the next paragraph once the document is read.
            revision = {"delete": {"id": "accepted", "author": revisions.UNKNOWN_AUTHOR}}
            self._mark_carried = True
        runs = self._parse_inline_container(p, None, state)
        # A field still capturing at the paragraph's end: its text, as text.
        runs.extend({"text": "".join(f["text"])} for f in state["fields"] if f["token"] is not None and f["text"])
        runs = _resolve_bookmarks(runs)
        props = self._paragraph_properties(p_pr)
        text = _plain_text(runs)
        if look.get("tabs") and "\t" in text:
            self._para_lost["layout-not-preserved"] = None  # tab stops: Word's own are used
        if php_trim(text) != "":
            for kind in self._para_lost:
                self._note_once(self._shape_where, kind)
        self._para_lost = {}

        # The runs between column breaks, for a paragraph that splits there; and the runs
        # with each break a newline, for one that cannot.
        segments: list[list[dict[str, Any]]] = [[]]
        for run in runs:
            if run.pop(_COLUMN_MARK, False):
                segments.append([])
            else:
                segments[-1].append(run)

        return {
            "revision": revision,
            "style": style,
            "align": align,
            "props": props,
            "level": level,
            "breakBefore": look.get("pageBreakBefore", False),
            "numPr": num_pr,
            "bottomBorder": bottom_border,
            "pageBreak": state["pageBreak"],
            "codeLanguage": code_language,
            "segments": [_merge_runs(s) for s in segments] if len(segments) > 1 else None,
            "runs": _merge_runs(runs),
            "images": state["images"],
            "leading": state["leading"],
        }

    # ─── Inline parsing ──────────────────────────────────────────────────

    def _parse_inline_container(
        self, container: ET.Element, link: str | None, state: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """Parse a paragraph-like element's inline content into runs.

        Descends through hyperlinks, ins, fldSimple, smartTag and any other
        unknown inline wrapper so their text degrades instead of dropping. Uses
        an explicit stack: wrapper nesting is attacker-supplied.
        """
        runs: list[dict[str, Any]] = []
        # Each frame: what is left to read, its link, where its runs go, and what to do
        # with them once they are all read (a field makes one run of its own).
        stack: list[tuple[Any, str | None, list[dict[str, Any]], Any]] = [(iter(list(container)), link, runs, None)]

        while stack:
            iterator, current_link, out, done = stack[-1]
            node = next(iterator, None)
            if node is None:
                stack.pop()
                if done is not None:
                    done(out)
                continue
            name = _local(node.tag)
            if name == "r":
                # A list: one w:r holding text AND a footnote reference
                # (another producer's spelling) is two runs in the model.
                out.extend(self._parse_run(node, current_link, state))
            elif name == "fldSimple" and self._in_band and _field_token(_w_attr(node, "instr") or "") != "":

                def token_run(
                    inner: list[dict[str, Any]], out: list[dict[str, Any]] = out, token: str = _field_token(_w_attr(node, "instr") or "")
                ) -> None:
                    # The field's token as text, in its cached result's formatting.
                    first = dict(inner[0]) if inner else {}
                    first.pop(_COLUMN_MARK, None)
                    out.append({**first, "text": token})
                    state["seenText"] = True

                stack.append((iter(list(node)), current_link, [], token_run))
            elif name == "fldSimple" and _field_token(_w_attr(node, "instr") or "") != "":

                def field_run(
                    inner: list[dict[str, Any]], out: list[dict[str, Any]] = out, token: str = _field_token(_w_attr(node, "instr") or "")
                ) -> None:
                    # In body text an allow-listed field is a field run, its cached result
                    # the text; any other keeps its text.
                    out.extend(self._simple_field(inner, token))
                    state["seenText"] = True

                stack.append((iter(list(node)), current_link, [], field_run))
            elif name in ("bookmarkStart", "bookmarkEnd"):
                out.extend(self._bookmark_marker(node))
            elif name == "hyperlink":
                rid = _w_attr(node, "id")
                target = self._rels.get(rid, {}).get("target") if rid is not None else None
                anchor = _w_attr(node, "anchor")
                if target is None and anchor is not None and anchor != "":
                    target = "#" + anchor
                stack.append((iter(list(node)), target if target is not None else current_link, out, None))
            elif name in _REVISION_WRAPPERS and self._preserving():
                stack.append((iter(list(node)), current_link, out, self._enter_revision(node)))
            elif name in ("del", "moveFrom"):
                out.extend(self._bookmarks_in(node))  # removed text's bookmarks stay as points
            elif name in _MOVE_RANGES:
                if self._preserving():
                    self._move_range(node)
            elif name in _SKIPPED_INLINE:
                continue
            elif name == "AlternateContent":
                # One branch, never both: the fallback is the same content again.
                branch = shape_reader.branch(node) if self._mc_depth < _MAX_MC_DEPTH else None
                if branch is None:
                    state["images"].extend(self._text_of_markup(node))
                else:
                    self._mc_depth += 1
                    stack.append((iter(list(branch)), current_link, out, self._leave_branch))
            else:
                # ins, moveTo, fldSimple, smartTag, sdt(run-level), … -- descend.
                stack.append((iter(list(node)), current_link, out, None))

        return runs

    def _bookmark_marker(self, node: ET.Element) -> list[dict[str, Any]]:
        """A supported body bookmark marker, including only known ends."""
        if self._in_band or self._in_footnote or self._in_text_box:
            return []
        bookmark_id = _w_attr(node, "id") or ""
        if _local(node.tag) == "bookmarkEnd":
            # A hidden bookmark's end must not close a user bookmark's range.
            return [{_BOOKMARK: "end", "id": bookmark_id}] if bookmark_id in self._bookmark_ids else []
        name = _w_attr(node, "name") or ""
        if bookmark_id in self._bookmark_ids or not self._accept_bookmark(name):
            return []
        self._bookmark_ids.add(bookmark_id)
        return [{_BOOKMARK: "start", "id": bookmark_id, "name": name}]

    def _bookmarks_in(self, container: ET.Element) -> list[dict[str, Any]]:
        """Markers in removed text, in order; never enter a run's drawing/text box."""
        markers: list[dict[str, Any]] = []
        stack = [iter(container)]
        while stack:
            node = next(stack[-1], None)
            if node is None:
                stack.pop()
            elif _local(node.tag) == "r":
                continue
            elif _local(node.tag) in ("bookmarkStart", "bookmarkEnd"):
                markers.extend(self._bookmark_marker(node))
            else:
                stack.append(iter(node))
        return markers

    def _simple_field(self, inner: list[dict[str, Any]], token: str) -> list[dict[str, Any]]:
        """A body `w:fldSimple` as the field run its result is, with the first run's formatting
        and every run's comments; then what a field cannot hold, as runs of their own (a
        footnote mark). Text deleted from the result is dropped and counted, unless the whole
        result is deleted: it must never read as live. PHP `simpleField()`."""
        shown = [run for run in inner if _BOOKMARK not in run and "footnote" not in run]
        after = [run for run in inner if "footnote" in run]
        result: list[dict[str, Any]] = []
        gone: dict[str, dict[str, Any]] = {}
        arrivals: set[str] = set()
        for run in shown:
            rev = run.get("revision", {})
            departure = rev.get("delete") or rev.get("moveFrom")
            if departure is not None:
                gone[departure["id"]] = run
                continue
            result.append(run)
            arrivals.add((rev.get("insert") or rev.get("moveTo") or {}).get("id", ""))
        if not result and gone:
            return [*(run for run in shown if "revision" in run), *after]  # deleted runs, no longer a field
        self._rev_unkept += len(gone)
        run = dict(result[0]) if result else self._with_revision({"text": ""}, False)
        run.pop(_COLUMN_MARK, None)
        run["text"] = "".join(piece["text"] for piece in result)
        comments = dict.fromkeys(name for piece in result for name in piece.get("comments", ()))
        if len(arrivals) > 1:  # only part of the result was inserted
            run["revision"] = {k: v for k, v in run.get("revision", {}).items() if k not in ("insert", "moveTo")}
            self._rev_unkept += len(arrivals - {""})
        return [self._field_of(run, comments, token), *after]

    def _field_of(self, run: dict[str, Any], comments: dict[str, None], token: str) -> dict[str, Any]:
        """A field's run. With no text there is nothing for a revision to be about: it is
        accepted, and counted if nothing else carries it (`_keep_revisions()`)."""
        rev = run.pop("revision", {})
        if comments:
            run["comments"] = list(comments)
        run.setdefault("field", token)  # a field whose whole result is another is that one
        if rev and run["text"] != "":
            run["revision"] = rev
        else:
            self._emptied.update(entry["id"] for entry in rev.values())
        return run

    def _complex_field(self, done: dict[str, Any], props: dict[str, Any], link: str | None, r: ET.Element) -> dict[str, Any]:
        """A complex field that has ended, as its run: its result, with the comments of every
        piece of it. Text deleted from the result is dropped and counted, unless there is
        nothing else: then the run is the deletion. PHP `fieldRun()`."""
        text, deleted = "".join(done["text"]), "".join(done["deleted"])
        gone = self._rev_departure is not None and text == ""
        run = self._run_from(deleted if gone else text, props if done["props"] is None else done["props"], link, r)
        if not gone and (deleted != "" or self._rev_departure is not None):
            self._rev_unkept += 1
            run["revision"] = {k: v for k, v in run.get("revision", {}).items() if k not in ("delete", "moveFrom")}
        comments = {**dict.fromkeys(run.pop("comments", ())), **done["comments"]}
        return self._field_of(run, comments, done["token"])

    def _leave_branch(self, _: Any) -> None:
        self._mc_depth -= 1

    def _run_children(self, r: ET.Element, state: dict[str, Any], depth: int = 0) -> list[ET.Element]:
        """A run's children as the reader takes them: each `mc:AlternateContent` replaced by
        the children of the one branch it reads, nested ones too. Past `_MAX_MC_DEPTH` the
        markup is read as its text, into `images`."""
        out: list[ET.Element] = []
        for node in r:
            if _local(node.tag) != "AlternateContent":
                out.append(node)
                continue
            branch = shape_reader.branch(node) if self._mc_depth + depth < _MAX_MC_DEPTH else None
            if branch is None:
                state["images"].extend(self._text_of_markup(node))
            else:
                out.extend(self._run_children(branch, state, depth + 1))
        return out

    def _text_of_markup(self, alternate: ET.Element) -> list[dict[str, Any]]:
        """Markup the reader will not interpret, as the text in it: one paragraph per `w:p`
        that holds text, in document order, from one branch only (the fallback when there is
        one). Reported as a `shape` the model did not keep, unless it holds nothing at all."""
        if len(alternate) > 0:
            self._note_once(self._shape_where, "shape")
        texts: dict[int, list[str]] = {}
        stack: list[tuple[ET.Element, int]] = [(alternate, 0)]
        while stack:
            node, paragraph = stack.pop()
            if _local(node.tag) == "AlternateContent":
                fallbacks = [child for child in node if _local(child.tag) == "Fallback"]
                stack.extend((child, paragraph) for child in fallbacks[-1:] or list(node)[:1])
                continue
            if node.tag == _NS_W + "t":
                texts.setdefault(paragraph, []).append(_text_content(node))
                continue
            if node.tag == _NS_W + "p":
                paragraph = id(node)
            stack.extend((child, paragraph) for child in reversed(node))
        found = ["".join(pieces) for pieces in texts.values()]
        return [{"type": "paragraph", "runs": [{"text": text}]} for text in found if text != ""]

    def _read_shape(self, shape: dict[str, Any], content: ET.Element | None, notes: list[str]) -> list[dict[str, Any]]:
        """A shape the reader met, as the blocks it becomes where it is: the shape (its text
        box read as blocks), then whatever its box could not hold. Where the model holds no
        shape -- inside another text box, in a footnote, past the cap -- it is its text
        alone, and reported. PHP `readShape()`."""
        holds = not self._in_text_box and not self._in_footnote and self._shape_count < shapes.MAX_SHAPES
        # What this box spills is its own, kept apart from what the box around it has.
        outer, self._box_spill = self._box_spill, []
        blocks = self._read_text_box(content, shape) if content is not None else []
        spill, self._box_spill = self._box_spill, outer
        if not holds:
            self._note_once(self._shape_where, "shape")
            if not self._in_text_box:
                return [*blocks, *spill]
            outer.extend(spill)  # follows the outer box
            return blocks
        self._shape_count += 1
        for kind in dict.fromkeys(notes):
            self._note_once(self._shape_where, kind)
        if content is not None:
            if shape.get("geometry") in shapes.LINES:
                del shape["geometry"]  # a line holds no text: a box that does
                self._note_once(self._shape_where, "format-approximated")
            if shape["widthPx"] == 0 or shape["heightPx"] == 0:
                # Only a line may be 0 across, and this is no longer one.
                shape["widthPx"], shape["heightPx"] = shape["widthPx"] or 1, shape["heightPx"] or 1
                self._note_once(self._shape_where, "layout-not-preserved")
            shape["blocks"], over = shapes.fit(blocks)
            if over:
                self._note_once(self._shape_where, "layout-not-preserved")  # what the box could not hold follows it
            spill = [*over, *spill]
        return [shape, *spill]

    def _read_text_box(self, content: ET.Element, shape: dict[str, Any]) -> list[dict[str, Any]]:
        """A text box's `w:txbxContent` as blocks: a story of its own, its tables against the
        box's inner width, with no bookmark, comment, footnote or tracked change kept in it
        (a tracked change is accepted). A shape inside it is read as its text."""
        saved = self._in_text_box, self._content_width, self._rev_arrival, self._rev_departure, self._run_format
        if self._preserve_tracked_changes and not self._in_text_box:
            # Accepted: a text box carries none.
            counted = {_NS_W + name for name in (*_REVISION_KINDS, "moveFrom", "moveTo")}
            self._rev_unkept += sum(1 for el in content.iter() if el.tag in counted)
        self._in_text_box = True
        self._content_width = inner_twips(shape)
        self._rev_arrival = self._rev_departure = self._run_format = None
        leave = self._enter("Normal")
        try:
            blocks = self._parse_block_container(content)
        finally:
            leave()
            self._in_text_box, self._content_width, self._rev_arrival, self._rev_departure, self._run_format = saved
        return shapes.flatten_list(blocks)

    def _accept_bookmark(self, name: str) -> bool:
        """Whether a body bookmark of this name is read: a name the model takes (Word's
        hidden `_` ones are not), not the reserved code-language prefix, not a second of
        the same name ignoring case, and within the document's cap."""
        if (
            not Schema.is_bookmark_name(name)
            or name.startswith(Schema.BOOKMARK_RESERVED_PREFIX)
            or name.lower() in self._bookmarks_seen
            or len(self._bookmarks_seen) >= Schema.MAX_BOOKMARKS
        ):
            return False
        self._bookmarks_seen.add(name.lower())
        return True

    def _parse_run(
        self, r: ET.Element, link: str | None, state: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """One w:r as model runs.

        Usually one, none when it carries no text, and a footnote run where it
        holds a `w:footnoteReference` (with the text either side of it as runs
        of their own).
        """
        props: dict[str, Any] = {}
        r_pr = _first_child_by_name(r, "rPr")
        if r_pr is not None:
            props = self._parse_run_properties(r_pr)
        props[_STYLED] = self._run_style(r_pr)
        self._run_format = self._format_entry(r_pr, link) if self._preserving() else None
        deleted = self._rev_departure is not None

        out: list[dict[str, Any]] = []
        text: list[str] = []

        def flush() -> None:
            if any(text):
                state["seenText"] = True
                out.append(self._run_from("".join(text), props, link, r))
            text.clear()

        for node in self._run_children(r, state):
            name = _local(node.tag)
            if self._in_band and name in ("fldChar", "instrText"):
                text.append(self._band_field(node, state))
            elif name in ("fldChar", "instrText"):
                if state["fieldsOff"]:
                    continue
                done = _body_field(node, state)
                if done is not None:
                    flush()
                    if done["token"] is not None:
                        out.append(self._complex_field(done, props, link, r))
                        state["seenText"] = True
            elif name == "t" or name == "delText" and deleted:
                capture = None if self._in_band else _body_field_capture(state)
                if capture is False:
                    continue  # an instruction's own text, not the document's
                if capture is not None:
                    capture["deleted" if deleted else "text"].append(_text_content(node))
                    capture["comments"].update(dict.fromkeys(self._comment_ids(r) or ()))
                    if capture["props"] is None:
                        capture["props"] = props
                    continue
                if state["field"] is not None:
                    continue  # the cached result of a field already read as its token
                piece = _text_content(node)
                # The space Word puts between a footnote's own mark and its
                # text is the mark's, not the text's.
                if state.get("afterMark", False) and piece != "":
                    if piece[0] == " ":
                        piece = piece[1:]
                    state["afterMark"] = False
                text.append(piece)
            elif name == "footnoteRef":
                # A footnote's own number, inside footnotes.xml: Word draws it.
                state["afterMark"] = True
            elif name == "footnoteReference" and self._in_text_box:
                # A text box holds no footnote: its text goes after the box.
                after = self._footnote_from_box(_w_attr(node, "id") or "")
                if after:
                    self._box_spill.extend(after)
                    self._note_once(self._shape_where, "nested-block")
            elif name == "footnoteReference":
                note = self._footnote_run(_w_attr(node, "id") or "")
                if note is not None:
                    flush()
                    ids = self._comment_ids(r)
                    out.append(self._with_revision({**note, "comments": ids} if ids is not None else note, False))
            elif name == "commentReference":
                # A point comment: one whose range kept no text, or had none.
                ids = self._comments.point_at(node) if self._comments is not None and not self._in_text_box else None
                if ids is not None:
                    flush()
                    out.append({"text": "", "comments": ids})
            elif name == "br":
                if deleted and _w_attr(node, "type") in ("page", "column"):
                    self._rev_unkept += 1  # a deleted page or column break: not made live
                elif _w_attr(node, "type") == "page" and self._in_text_box:
                    self._note_once(self._shape_where, "layout-not-preserved")  # a text box has no pages to break
                elif _w_attr(node, "type") == "page":
                    state["pageBreak"] = True
                elif _w_attr(node, "type") == "column":
                    # A run of its own, so the paragraph can split there.
                    flush()
                    out.append({**self._run_from("\n", props, link, r), _COLUMN_MARK: True})
                else:
                    text.append("\n")
            elif name == "tab":
                if state.get("afterMark", False):
                    state["afterMark"] = False  # a tab after the mark is the mark's too
                    continue
                text.append("\t")
            elif name == "drawing" and deleted:
                self._rev_unkept += 1  # a deleted picture: not made live
            elif name == "pict":
                vml = None if self._in_band else shape_reader.vml(node)
                if vml is not None and deleted:
                    self._rev_unkept += 1
                elif vml is not None:
                    state["images"].extend(self._read_shape(*shape_reader.from_vml(vml)))
            elif name == "drawing":
                wsp = None if self._in_band else shape_reader.wsp(node)
                if wsp is not None:
                    state["images"].extend(self._read_shape(*shape_reader.from_wsp(*wsp)))
                    continue
                image = self._parse_drawing(node)
                if self._in_text_box and image is not None and image["type"] == "chart":
                    self._note_once(self._shape_where, "chart")  # a text box holds no chart
                    continue
                if image is not None:
                    leads = self._in_band and not state["seenText"] and not any(text)
                    state["leading" if leads else "images"].append(image)
            # RULING PENDING: documents.md §1.2 rules for Node's `w:cr` -> "\n".
            # The shipped PHP engine does not handle it, so a Word file with a
            # carriage return loses the break; this port follows PHP.

        flush()
        return out

    def _comment_ids(self, r: ET.Element) -> list[str] | None:
        """The comments a body run read from `r` is in the range of."""
        if self._comments is None or self._in_band or self._in_footnote or self._in_text_box:
            return None
        return self._comments.ids_for(r)

    def _run_from(self, text: str, props: dict[str, Any], link: str | None, r: ET.Element) -> dict[str, Any]:
        """A model run from text and its run properties, read from `r`."""
        props = self._styled_run(props, props.get(_STYLED), link, text)
        run: dict[str, Any] = {"text": text}
        for flag in ("bold", "italic", "underline", "strike", "code", "smallCaps"):
            if flag in props:
                run[flag] = props[flag]
        if link is not None and link != "":
            run["link"] = link
        # Every non-boolean run property, listed once. A key missing from here
        # is read out of the XML and then dropped on the floor -- which is
        # exactly how `size`, `font` and `letterSpacing` were invisible on the
        # way back before this list grew.
        for key in ("color", "highlight", "size", "font", "letterSpacing"):
            if key in props:
                run[key] = props[key]
        ids = self._comment_ids(r)
        if ids is not None:
            run["comments"] = ids
        return self._with_revision(run)

    def _parse_run_properties(self, r_pr: ET.Element) -> dict[str, Any]:
        # RULING PENDING: documents.md §1.2 rules for Node's wider,
        # case-insensitive style matching (`SourceCode`, `IntenseQuote`,
        # `Heading1` case-insensitively). The shipped PHP engine matches
        # exactly; this port follows it.
        props: dict[str, Any] = {}
        for node in list(r_pr):
            val = _w_attr(node, "val")
            name = _local(node.tag)
            if name == "b":
                props["bold"] = _toggle_on(val)
            elif name == "i":
                props["italic"] = _toggle_on(val)
            elif name == "strike":
                props["strike"] = _toggle_on(val)
            elif name == "u":
                props["underline"] = val != "none" and val != "0"
            elif name == "color":
                color = _hex(val, self._lose)
                if color is not None:
                    props["color"] = color
            elif name == "highlight":
                if isinstance(val, str) and val in HIGHLIGHT_COLORS:
                    props["highlight"] = HIGHLIGHT_COLORS[val]
            elif name == "shd":
                fill = _hex(_w_attr(node, "fill"), self._lose)
                if fill is not None:
                    props["highlight"] = fill
            elif name == "rStyle":
                if val == "InlineCode":
                    props["code"] = True
            elif name == "smallCaps":
                if _toggle_on(val):
                    props["smallCaps"] = True
            elif name == "sz":
                number = finite_number(val)
                size = 1 if number is None else _points_from(number, 2)
                if size <= 0:
                    self._lose()
                elif number is not None:
                    props["size"] = size
            elif name == "spacing":
                # Tracking of zero is the writer's "absent", so a zero here
                # would be a property nobody asked for.
                number = finite_number(val)
                if number:
                    props["letterSpacing"] = _points_from(number, 20)
            elif name == "rFonts":
                ascii_font = _w_attr(node, "ascii")
                if isinstance(ascii_font, str) and ascii_font != "":
                    props["font"] = ascii_font

        # A `code` run's Consolas came FROM `code`, so surfacing it as `font`
        # too would hand back a bigger model than went in -- and the next write
        # would then differ from the one just read.
        if isinstance(props.get("font"), str) and props["font"].lower() in MONO_FONTS:
            props["code"] = True
            del props["font"]

        # The InlineCode style's own shading is presentation, not a highlight.
        if props.get("code") and props.get("highlight", "").upper() == "#F2F2F2":
            del props["highlight"]

        return props

    # ─── Tables ──────────────────────────────────────────────────────────

    def _parse_table(
        self, tbl: ET.Element, inside_quote: bool = False
    ) -> dict[str, Any]:
        """A table back into the model.

        Two things make this the hardest read in the package. First, the writer
        emits borders, cell margins and a ``w:tcW`` for every cell whether or
        not the model asked -- so anything it would have produced anyway is NOT
        surfaced, or every document written before these options existed would
        come back carrying options nobody set. Second, the file contains the
        ``w:vMerge`` continuation cells the writer synthesised, and they have to
        be dropped and turned back into a ``rowSpan`` on the cell above.
        """
        tbl_pr = _first_child_by_name(tbl, "tblPr")
        table: dict[str, Any] = {"type": "table"}

        grid: list[int] = []
        tbl_grid = _first_child_by_name(tbl, "tblGrid")
        if tbl_grid is not None:
            for col_node in list(tbl_grid):
                if _local(col_node.tag) == "gridCol":
                    raw = _w_attr(col_node, "w")
                    grid.append(php_int(raw) if is_numeric(raw) else 0)

        # What the table's style gives it. A table style is read for what the model holds:
        # borders, cell margins, and by part of the table (the header row, the first column,
        # the bands) shading and text. Lines a part draws are not.
        style: dict[str, Any] | None = None
        look: set[str] = set()
        if self._sheet is not None:
            style = self._sheet.table(_w_attr(_first_child_by_name(tbl_pr, "tblStyle"), "val"))
            look = _table_look(_first_child_by_name(tbl_pr, "tblLook"))
        approximated = style is not None and style["lines"] and bool(look)

        if tbl_pr is not None:
            tbl_w = _first_child_by_name(tbl_pr, "tblW")
            if tbl_w is not None and _w_attr(tbl_w, "type") == "pct":
                w = finite_number(_w_attr(tbl_w, "w"))
                width = 100 if w is None else _points_from(w, 50, 2)
                if not 0 < width <= 100:
                    self._lose()  # wider than the text, or nothing
                elif w is not None:
                    table["width"] = width
            jc = _first_child_by_name(tbl_pr, "jc")
            if jc is not None and _w_attr(jc, "val") in ("center", "right"):
                table["align"] = _w_attr(jc, "val")
        own_borders, own_margins = _first_child_by_name(tbl_pr, "tblBorders"), _first_child_by_name(tbl_pr, "tblCellMar")
        if style is None:
            borders = _parse_borders(own_borders, TABLE_EDGES, self._lose)
            padding = _parse_sides(own_margins)
        else:
            drawn: dict[str, Any] = {}
            for edge in TABLE_EDGES:
                node = _first_child_by_name(own_borders, edge)
                border = self._style_border(style["borders"].get(edge)) if node is None else _parse_border_edge(node, self._lose)
                if border is not None:
                    drawn[edge] = border
            # No lines at all is something the writer has to be told.
            borders = self._sound_borders(drawn) or {"top": {"style": "none"}}
            margins = {**dict.fromkeys(BOX_EDGES, 0), **style["margins"], **style_sheet.margins(own_margins)}
            padding = {side: _points_from(w, 20) for side, w in margins.items()}
        if borders is not None and not _is_default_table_borders(borders):
            table["borders"] = borders
        if padding is not None and not _is_default_cell_margins(padding):
            table["cellPadding"] = padding

        # Weights are only surfaced when the grid is NOT what an equal split
        # would have produced -- compared against the split the writer computes,
        # not tested for exact equality, so a three-column table whose width
        # does not divide by three is still recognised as equal.
        total = sum(grid)
        if any(w < 0 for w in grid):
            self._lose()
        elif grid and total > 0 and grid != split_columns(total, len(grid)):
            table["widths"] = [_points_from(w * 10000 / total, 100, 2) for w in grid]

        # Pass 1: read every emitted cell, keeping its grid column and merge
        # state.
        laid: list[list[dict[str, Any]]] = []
        headers: list[bool] = []
        row_count = sum(1 for node in tbl if _local(node.tag) == "tr")
        for node in list(tbl):
            if _local(node.tag) != "tr":
                continue
            tr_pr = _first_child_by_name(node, "trPr")
            header = tr_pr is not None and _first_child_by_name(tr_pr, "tblHeader") is not None
            headers.append(header)

            slots: list[dict[str, Any]] = []
            col = 0
            for tc in list(node):
                if _local(tc.tag) != "tc":
                    continue
                tc_pr = _first_child_by_name(tc, "tcPr")
                span = 1
                v_merge: str | None = None
                if tc_pr is not None:
                    grid_span = _first_child_by_name(tc_pr, "gridSpan")
                    if grid_span is not None:
                        span = Schema.col_span(_w_attr(grid_span, "val"))
                    v_merge_node = _first_child_by_name(tc_pr, "vMerge")
                    if v_merge_node is not None:
                        v_merge = _w_attr(v_merge_node, "val") or "continue"

                cell: dict[str, Any] | None = None
                if v_merge != "continue":
                    part: dict[str, Any] | None = None
                    if style is not None:
                        part = _table_part(style, look, len(laid), row_count, col, col + span >= max(1, len(grid)))
                    leave = self._enter("Normal", header, part)
                    try:
                        cell = {"blocks": self._parse_block_container(tc, False, inside_quote)}
                    finally:
                        leave()
                    shd = _first_child_by_name(tc_pr, "shd")
                    fill = _hex(_w_attr(shd, "fill"), self._lose) if shd is not None else None
                    if shd is None and part is not None and part["shd"] != "":
                        fill = "#" + part["shd"]
                    # A header row's grey came FROM `header`, so it is
                    # attributable and not surfaced. Any other fill is the
                    # author's.
                    if fill is not None and not (header and fill == "#" + HEADER_FILL):
                        cell["shading"] = fill
                    approximated = approximated or header and fill is None and style is not None  # the writer makes it grey
                    if tc_pr is not None:
                        cell_borders = _parse_borders(
                            _first_child_by_name(tc_pr, "tcBorders"), BOX_EDGES, self._lose
                        )
                        if cell_borders is not None:
                            cell["borders"] = cell_borders
                        cell_padding = _parse_sides(_first_child_by_name(tc_pr, "tcMar"))
                        if cell_padding is not None:
                            cell["padding"] = cell_padding
                        v_align = _first_child_by_name(tc_pr, "vAlign")
                        if v_align is not None and _w_attr(v_align, "val") in (
                            "top",
                            "center",
                            "bottom",
                        ):
                            cell["valign"] = _w_attr(v_align, "val")
                    if span > 1:
                        cell["colSpan"] = span

                slots.append({"col": col, "span": span, "vMerge": v_merge, "cell": cell})
                col += span
            laid.append(slots)

        if approximated:
            self._lose()

        # Pass 2: fold each run of continuations back into the cell that
        # started it. The next restart in a column ends the run, so this is linear.
        carried_on = [{slot["col"] for slot in line if slot["vMerge"] == "continue"} for line in laid]
        for r, line in enumerate(laid):
            for slot in line:
                if slot["vMerge"] != "restart" or slot["cell"] is None:
                    continue
                covered = 1
                for below in range(r + 1, len(laid)):
                    if slot["col"] not in carried_on[below]:
                        break
                    covered += 1
                if covered > 1:
                    slot["cell"]["rowSpan"] = covered

        rows: list[dict[str, Any]] = []
        for r, line in enumerate(laid):
            row: dict[str, Any] = {}
            if headers[r]:
                row["header"] = True
            row["cells"] = [s["cell"] for s in line if s["cell"] is not None]
            rows.append(row)

        table["rows"] = rows
        return table

    # ─── Images ──────────────────────────────────────────────────────────

    def _parse_drawing(self, drawing: ET.Element) -> dict[str, Any] | None:
        blip = _first_descendant_by_name(drawing, "blip")
        if blip is None:
            return self._parse_chart_drawing(drawing)
        # In a header or footer only an EMBEDDED picture is read: a linked one is a URL,
        # and nothing here ever fetches.
        if self._in_band:
            rid = _w_attr(blip, "embed")
            if rid is not None and self._rels.get(rid, {}).get("external", True):
                return None
        else:
            rid = _w_attr(blip, "embed") or _w_attr(blip, "link")
        target = self._rels.get(rid, {}).get("target") if rid is not None else None
        if target is None:
            return None
        target = target.lstrip("/")
        target = target.removeprefix("word/")
        raw = self._media.get(target)
        if raw is None:
            return None

        ext = target.rsplit(".", 1)[-1].lower() if "." in target else ""
        mime = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg"}.get(ext)
        if mime is None:
            return None  # gif/emf/… -- outside the model, degrade by dropping
        # A header or footer is where a customer's letterhead lives: its pictures' bytes
        # must start the way the extension says, under a cap each and one across them.
        if self._in_band:
            if (
                not template_section.looks_like(ext, raw)
                or len(raw) > template_section.MEDIA_LIMIT
                or not self._band_image_fits(target, raw)
            ):
                return None

        if target not in self._pictures:
            self._pictures[target] = f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")
            self._picture_digests[id(self._pictures[target])] = hashlib.sha256(self._pictures[target].encode()).hexdigest()
        image: dict[str, Any] = {"type": "image", "src": self._pictures[target]}

        extent = _first_descendant_by_name(drawing, "extent")
        if extent is not None:
            cx, cy = _emu(extent.get("cx", "0")), _emu(extent.get("cy", "0"))
            if cx > 0:
                image["widthPx"] = max(1, php_int_round(cx / 9525))
            if cy > 0:
                image["heightPx"] = max(1, php_int_round(cy / 9525))

        doc_pr = _first_descendant_by_name(drawing, "docPr")
        descr = doc_pr.get("descr") if doc_pr is not None else None
        if isinstance(descr, str) and descr != "":
            image["alt"] = descr

        return image

    def _parse_chart_drawing(self, drawing: ET.Element) -> dict[str, Any] | None:
        """A drawing holding a chart, back as a chart block. Mirrors PHP `parseChartDrawing()`.

        None for any drawing that is not a chart this package can model -- the
        drawing is skipped, the read carries on. A chart it cannot model is reported.
        """
        graphic_data = _first_descendant_by_name(drawing, "graphicData")
        if graphic_data is None or graphic_data.get("uri") not in (chart_reader.NS_C, chart_reader.NS_CX):
            return None
        block = self._chart_block(drawing, graphic_data)
        if block is None:
            self._note_once(self._shape_where, "chart")
            self._band_charts_lost += 1
        return block

    def _band_image_fits(self, target: str, raw: bytes) -> bool:
        """Whether a header or footer picture is within the limit on all of them together,
        where each distinct one counts once."""
        if target not in self._digests:
            self._digests[target] = hashlib.sha256(raw).digest()
        digest = self._digests[target]
        if digest not in self._band_images:
            if self._band_media_bytes + len(raw) > template_section.MEDIA_TOTAL_LIMIT:
                return False
            self._band_images.add(digest)
            self._band_media_bytes += len(raw)
        return True

    def _chart_block(self, drawing: ET.Element, graphic_data: ET.Element) -> dict[str, Any] | None:
        """A chart drawing as a chart block, or None for one outside the model and for one
        shown again past what the read may repeat."""
        chart = _first_child_by_name(graphic_data, "chart") if graphic_data.get("uri") == chart_reader.NS_C else None
        rid = _w_attr(chart, "id")
        target = self._rels.get(rid, {}).get("target") if rid is not None else None
        if target is None:
            return None
        target = target.lstrip("/").removeprefix("word/")
        raw = self._chart_parts.get(target)
        if raw is None:
            return None
        again = target in self._charts
        if not again:
            self._charts[target] = chart_reader.read(raw, self._take_repeated_bytes)
        read = self._charts[target]
        if read is None:
            return None
        # A header, a footnote or a text box holds no chart: nothing of it is shown there.
        shown = not (self._in_band or self._in_footnote or self._in_text_box)
        copy = {"type": "chart", **{key: value for key, value in read.items() if value is not None}}
        if again and shown and not self._repeats(("chart", target), copy):
            return None

        block: dict[str, Any] = {"type": "chart", "option": read["option"]}

        # The size, unless it is exactly what the writer gives a chart that
        # names none: the text column, DEFAULT_ASPECT as tall.
        extent = _first_descendant_by_name(drawing, "extent")
        cx = _emu(extent.get("cx", "0")) if extent is not None else 0
        cy = _emu(extent.get("cy", "0")) if extent is not None else 0
        column = self._content_width * 635
        if cx > 0 and cy > 0 and not (cx == column and cy == php_int_round(column * DEFAULT_ASPECT)):
            block["widthPx"] = max(1, php_int_round(cx / 9525))
            block["heightPx"] = max(1, php_int_round(cy / 9525))
        if read["numberFormat"] is not None:
            block["numberFormat"] = read["numberFormat"]
        doc_pr = _first_descendant_by_name(drawing, "docPr")
        descr = doc_pr.get("descr") if doc_pr is not None else None
        if isinstance(descr, str) and descr != "":
            block["alt"] = descr

        return block


def _mark_deleted_before(blocks: list[dict[str, Any]]) -> bool:
    """Whether the last block ends in a paragraph whose mark is deleted: it joins the
    paragraph after it once the change is accepted. PHP `markDeletedBefore()`."""
    last = blocks[-1] if blocks else {}
    if last.get("type") == "list":
        last = last["items"][-1]
        if "children" in last:
            return False  # keeps its place: `revisions.accept_blocks()`
    return "delete" in last.get("revision", {})


def _model_size(copy: Any) -> int:
    """The UTF-8 bytes of a part of the model as compact JSON, the data of its pictures left
    out: a picture shown again is the same bytes."""
    total = 0
    stack = [copy]
    while stack:
        value = stack.pop()
        if isinstance(value, dict):
            total += 1 + max(1, 2 * len(value))  # the braces, a colon each and the commas
            picture = value.get("type") == "image"
            for key, inner in value.items():
                total += _json_size(key)
                stack.append("" if picture and key == "src" else inner)
        elif isinstance(value, list):
            total += 1 + max(1, len(value))
            stack.extend(value)
        else:
            total += _json_size(value)
    return total


def _json_size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8", "surrogatepass"))


def _without_emptied_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A list's items without the empty ones whose mark was deleted, unless another item is
    nested in one. PHP `withoutEmptyDeletedItems()`."""
    kept: list[dict[str, Any]] = []
    for item, after in zip(items, [*items[1:], None]):
        if not item.pop("gone", False) or (after is not None and after["ilvl"] > item["ilvl"]):
            kept.append(item)
    return kept


def _sections_of(reader: DocxReader, body: ET.Element) -> tuple[list[ET.Element | None], int]:
    """The body's sections in order, each by the `w:sectPr` describing it, the body's
    own last; and how many sit inside a code or quote block, which are not read.
    PHP `DocxReader::sections()`."""
    sections: list[ET.Element | None] = []
    nested = 0
    for node in reader._block_children(body):
        local = _local(node.tag)
        if local == "p":
            sect_pr = _first_child_by_name(_first_child_by_name(node, "pPr"), "sectPr")
            if sect_pr is not None:
                sections.append(sect_pr)
        elif local == "sdt":
            content = _first_child_by_name(node, "sdtContent")
            nested += _sections_in(content) if content is not None else 0
    sections.append(_first_child_by_name(body, "sectPr"))
    return sections, nested


def _sections_in(root: ET.Element) -> int:
    """Section breaks at any block level under a node. A walk: this nesting is attacker-supplied."""
    count = 0
    stack = [root]
    while stack:
        for node in list(stack.pop()):
            local = _local(node.tag)
            if local == "p":
                if _first_child_by_name(_first_child_by_name(node, "pPr"), "sectPr") is not None:
                    count += 1
            elif local == "customXml":
                stack.append(node)
            elif local == "sdt":
                content = _first_child_by_name(node, "sdtContent")
                if content is not None:
                    stack.append(content)
    return count


def _page_change(before: dict[str, Any], after: dict[str, Any], known_paper: bool) -> dict[str, Any]:
    """What a section changes from the page before it. PHP `pageChange()`: a side is
    compared with defaults filled in; a band a section no longer shows is
    `{"blocks": []}`; the first-page bands are never inherited, so never compared. Equal
    bands are one object (`DocxReader._one_band()`), so asking which it is costs nothing."""
    out: dict[str, Any] = {}
    if before.get("orientation", "portrait") != after.get("orientation", "portrait"):
        out["orientation"] = after.get("orientation", "portrait")
    if known_paper and before.get("size", "letter") != after.get("size", "letter"):
        out["size"] = after.get("size", "letter")
    margins: dict[str, Any] = {}
    was = before.get("margins", {})
    now = after.get("margins", {})
    for side in (*BOX_EDGES, "header", "footer"):
        default = 36 if side in ("header", "footer") else 72
        value = now.get(side, default)
        if float(was.get(side, default)) != float(value):
            margins[side] = value
    if margins:
        out["margins"] = margins
    for key in Schema.PAGE_BANDS:
        previous = None if key in ("firstHeader", "firstFooter") else before.get(key)
        band = after.get(key)
        if band is not None and band is not previous:
            out[key] = band
        elif band is None and previous is not None and previous.get("blocks") != []:
            out[key] = {"blocks": []}
    if after.get("border") != before.get("border"):
        out["border"] = after.get("border") or {"style": "none"}
    if after.get("columns", {"count": 1}) != before.get("columns", {"count": 1}):
        out["columns"] = after.get("columns", {"count": 1})
    return out


def _fit_columns(page: dict[str, Any] | None) -> int:
    """A page's columns made to fit the page as the model holds it, which is not always the
    file's: a paper size with no name here, or margins a continuous section cannot change,
    are not kept. 1 when they had to change, else 0."""
    if page is None or "columns" not in page:
        return 0
    fitted = Schema.fit_columns(page["columns"], Schema.text_twips({"page": page}))
    if fitted == page["columns"]:
        return 0
    if Schema.column_count(fitted) > 1:
        page["columns"] = fitted
    else:
        del page["columns"]
    return 1


def _dropped_by_first_section(sect_pr: ET.Element | None) -> int:
    """What the first section asks for that the model cannot hold."""
    return _parse_columns(sect_pr)[1] + (1 if _restarts(sect_pr, False) else 0) + (0 if _paper_known(sect_pr) else 1)


def _twips_attr(value: str | None) -> int | None:
    """A twips attribute as an int, or None when it is not a whole number of at most nine digits."""
    if value is None or len(value) > 64 or re.fullmatch(r"\s*-?\d{1,9}\s*", value, re.ASCII) is None:
        return None
    return int(value)


def _parse_columns(sect_pr: ET.Element | None) -> tuple[dict[str, Any] | None, int]:
    """A section's `w:cols` (ISO/IEC 29500-1 17.6.4) as the model's `columns`, or None
    for one column, and whether a setting had to change to get there (0 or 1).

    Unequal columns are the `w:col` children unless `w:equalWidth` is on; Word writes
    them with no `w:num`. What the model cannot hold degrades, never by dropping text: a
    count past the most is clamped; unusable widths make the columns equal; a bad gap is
    the default; and columns that do not fit become the nearest that do. At most
    `MAX_COLUMNS` + 1 `w:col` are looked at: the children are attacker-supplied.
    PHP `parseColumns()`."""
    cols = _first_child_by_name(sect_pr, "cols") if sect_pr is not None else None
    if cols is None:
        return None, 0
    degraded = False
    children: list[ET.Element] = []
    too_many = False
    for node in cols:
        if _local(node.tag) == "col":
            if len(children) == Schema.MAX_COLUMNS:
                too_many = True
                break
            children.append(node)
    equal_attr = _w_attr(cols, "equalWidth")
    equal = not children or (equal_attr is not None and _toggle_on(equal_attr))

    num = _w_attr(cols, "num")
    if num is None:
        count = 1 if equal else len(children)
    elif re.fullmatch(r"\s*-?\d+\s*", num, re.ASCII) is None:
        degraded = True
        count = 1
    else:
        count = php_int(num.strip())
        if count < 1:
            degraded = True
            count = 1
    if too_many and not equal:
        degraded = True
        equal = True
        if num is None:
            count = 1
    if count > Schema.MAX_COLUMNS:
        degraded = True
        count = Schema.MAX_COLUMNS

    columns: dict[str, Any] = {"count": count}
    if not equal and len(children) != count:
        degraded = True  # fewer w:col than w:num: equal columns at w:num
        equal = True
    if not equal and count > 1:
        widths: list[float | int] = []
        gaps: list[float | int] = []
        for i, col in enumerate(children):
            w = _twips_attr(_w_attr(col, "w"))
            raw_gap = _w_attr(col, "space")
            gap = 0 if raw_gap is None else _twips_attr(raw_gap)
            if w is None or w < 1 or (i < count - 1 and (gap is None or gap < 0)):
                widths = []
                break
            widths.append(Schema.tidy_points(w / 20))
            if i < count - 1 and gap is not None:
                gaps.append(Schema.tidy_points(gap / 20))
        if not widths or min(widths) < Schema.MIN_COLUMN_WIDTH:
            degraded = True
            equal = True
        else:
            columns["widths"] = widths
            if len(set(gaps)) != 1:
                columns["spaces"] = gaps
            elif gaps[0] != Schema.COLUMN_SPACE_DEFAULT:
                columns["space"] = gaps[0]
    if equal and count > 1:
        space_attr = _w_attr(cols, "space")
        space = 720 if space_attr is None else _twips_attr(space_attr)
        if space is None or space < 0:
            degraded = True
            space = 720
        if space != 720:
            columns["space"] = Schema.tidy_points(space / 20)
    separator = _w_attr(cols, "sep")
    if count > 1 and separator is not None and _toggle_on(separator):
        columns["separator"] = True
    if count > 1:
        fitted = Schema.fit_columns(columns, _content_width_of(sect_pr))
        if fitted != columns:
            degraded = True
            columns = fitted
    return (columns if Schema.column_count(columns) > 1 else None), 1 if degraded else 0


def _restarts(sect_pr: ET.Element | None, later: bool) -> bool:
    """`w:pgNumType w:start`: a first section starting at 1 changes nothing; any later start is a restart."""
    num_type = _first_child_by_name(sect_pr, "pgNumType") if sect_pr is not None else None
    start = _w_attr(num_type, "start") if num_type is not None else None
    return is_numeric(start) and (later or php_int(start) != 1)


def _paper_known(sect_pr: ET.Element | None) -> bool:
    """Whether the section's paper is one the model names. No `w:pgSz` is the default, so it is."""
    pg_sz = _first_child_by_name(sect_pr, "pgSz") if sect_pr is not None else None
    if pg_sz is None:
        return True
    raw_w = _w_attr(pg_sz, "w")
    raw_h = _w_attr(pg_sz, "h")
    width = php_int(raw_w) if is_numeric(raw_w) else 12240
    height = php_int(raw_h) if is_numeric(raw_h) else 15840
    if _w_attr(pg_sz, "orient") == "landscape":
        width, height = height, width
    return any(pw == width and ph == height for pw, ph in PAGE_SIZES.values())


def _content_width_of(sect_pr: ET.Element | None) -> int:
    """Twips between the margins: page width less left and right. Mirrors PHP `contentWidthOf()`."""
    if sect_pr is None:
        return 9360

    def twips(el: ET.Element | None, name: str, default: int) -> int:
        value = _w_attr(el, name)
        return php_int(value) if value is not None and is_numeric(value) else default

    width = twips(_first_child_by_name(sect_pr, "pgSz"), "w", 12240)
    pg_mar = _first_child_by_name(sect_pr, "pgMar")
    return max(1, width - twips(pg_mar, "left", 1440) - twips(pg_mar, "right", 1440))


_CHART_PART_RE = re.compile(r"^word/charts/[^/]+\.xml\Z")


# ─── Lists ───────────────────────────────────────────────────────────────


#: `w:jc` values with a model alignment; left is the absence of one.
_ALIGNMENTS = {"center": "center", "right": "right", "end": "right", "both": "justify", "distribute": "justify"}


def _revision_root(xml: bytes) -> ET.Element | None:
    """A part's root when it can hold revision markup, else None."""
    return _parse_xml(xml) if _REVISION_MARKUP.search(xml) is not None else None


def _revision_nodes(root: ET.Element | None) -> Iterator[tuple[ET.Element, str, str]]:
    """Every WordprocessingML element under a part's root, in document order, with its
    parent's and grandparent's local names."""
    stack = [(root, "", "")] if root is not None else []
    while stack:
        el, parent, grand = stack.pop()
        if isinstance(el.tag, str) and "wordprocessingml" in el.tag.rpartition("}")[0]:
            yield el, parent, grand
        name = _local(el.tag)
        stack.extend((child, name, parent) for child in reversed(el))


def _mark_deleted(p_pr: ET.Element | None) -> bool:
    """Whether a paragraph's mark is deleted, or moved away."""
    mark = _first_child_by_name(p_pr, "rPr")
    return any(_first_child_by_name(mark, name) is not None for name in ("del", "moveFrom"))


def _assemble_list(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Assemble a flat run of numbered paragraphs into the nested list model."""
    block: dict[str, Any] = {"type": "list"}
    if entries[0]["ordered"]:
        block["ordered"] = True
    items: list[dict[str, Any]] = []
    block["items"] = items

    # Stack of references into the growing tree, one per depth.
    stack: list[list[dict[str, Any]]] = [items]

    for entry in entries:
        depth = min(entry["ilvl"], len(stack))  # clamp level jumps
        while len(stack) - 1 > depth:
            stack.pop()
        parent = stack[-1]
        if depth > len(stack) - 1:
            # Deeper than current: attach to the last item's children.
            if parent:
                last = parent[-1]
                if "children" not in last:
                    last["children"] = []
                stack.append(last["children"])
                parent = stack[-1]
            # …unless there is no parent item yet, in which case stay put.
        parent.append({"runs": entry["runs"], **entry["props"], **({"revision": entry["revision"]} if "revision" in entry else {})})

    return block


# ─── DOM helpers ─────────────────────────────────────────────────────────


def _band_overflow(root: ET.Element) -> tuple[int, int]:
    """What the one-line band cannot hold from a header or footer part: its pictures
    (`w:drawing`, VML `w:pict`, `w:object`), and every block after the first paragraph
    that carries text or is a table. Both zero: it is a band. PHP `bandOverflow()`."""
    images = 0
    stack = [root]
    while stack:
        for node in stack.pop():
            name = _local(node.tag)
            if name == "Fallback":
                continue  # the same picture again
            if name in ("drawing", "pict", "object"):
                images += 1
            stack.append(node)
    blocks = 0
    first = True
    for node in root:
        name = _local(node.tag)
        if name == "p":
            if not first and php_trim(_text_content(node)) != "":
                blocks += 1
            first = False
        elif name in ("tbl", "sdt", "AlternateContent"):  # what may hold blocks
            blocks += 1
    return images, blocks


def _band_blocks_only(blocks: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int, int]:
    """Blocks without what a band refuses, at any depth, the images kept and the charts dropped."""
    out: list[dict[str, Any]] = []
    images = charts = 0

    def inner(nested: list[dict[str, Any]]) -> list[dict[str, Any]]:
        nonlocal images, charts
        kept, more_images, more_charts = _band_blocks_only(nested)
        images += more_images
        charts += more_charts
        return kept

    for block in blocks:
        kind = block["type"]
        if kind == "chart":
            charts += 1
            continue
        if kind in Schema.BAND_REFUSED_TYPES:
            continue
        if kind == "image":
            images += 1
        elif kind == "quote":
            block["blocks"] = inner(block["blocks"])
        elif kind == "table":
            for row in block["rows"]:
                for cell in row["cells"]:
                    cell["blocks"] = inner(cell["blocks"])
        out.append(block)
    return out, images, charts


_WORD_PART_RE = re.compile(r"^word/[^/]+[.]xml\Z")
_BAND_PART_RE = re.compile(r"^word/(header|footer)\d*\.xml\Z")
_BAND_RELS_RE = re.compile(r"^word/_rels/((?:header|footer)\d*\.xml)\.rels\Z")
_HEX6_BARE_RE = re.compile(r"^[0-9A-F]{6}\Z")


def _field_token(instr: str) -> str:
    """A field instruction as a band token (`Schema.field_token_of()`): PAGE {page},
    NUMPAGES {pages}, SECTIONPAGES {sectionpages}, `DATE \\@ "d MMMM yyyy"`
    {date:d MMMM yyyy} ... and '' for any other field."""
    return Schema.field_token_of(instr) or ""


# ─── Fields, tables of contents and bookmarks ────────────────────────────


def _toc_levels(instr: str) -> int:
    """`\\o "1-n"` gives the levels, clamped to 1-6; without one they are the default."""
    match = _TOC_LEVELS.search(instr)
    return max(1, min(Schema.MAX_HEADING_LEVEL, int(match.group(1)))) if match is not None else Schema.TOC_LEVELS_DEFAULT


def _toc_start(p: ET.Element) -> tuple[int, ET.Element] | None:
    """Where a paragraph starts a table of contents: its levels and the field's begin (or
    the `w:fldSimple`, whole in itself), or None when it holds none. PHP `tocStart()`."""
    opened: ET.Element | None = None
    instr: list[str] = []
    for el in p.iter():
        name = _local(el.tag)
        if name == "fldSimple":
            simple = _w_attr(el, "instr") or ""
            if _TOC_INSTRUCTION.match(simple) is not None:
                return _toc_levels(simple), el
        elif name == "fldChar":
            if _w_attr(el, "fldCharType") == "begin":
                opened, instr = el, []
            elif opened is not None and _TOC_INSTRUCTION.match("".join(instr)) is not None:
                return _toc_levels("".join(instr)), opened
            else:
                opened = None
        elif name == "instrText" and opened is not None:
            instr.append(_text_content(el))
    return None


def _toc_close(children: list[ET.Element], start: int, begin: ET.Element) -> tuple[int, ET.Element] | None:
    """Where the TOC that `begin` opens ends: the index of the container child holding its
    end, and the end, or None when the container ends first. PHP `tocClose()`."""
    if _local(begin.tag) == "fldSimple":
        return start, begin
    depth = 0
    counting = False
    for i in range(start, len(children)):
        for el in children[i].iter():
            if _local(el.tag) != "fldChar":
                continue
            counting = counting or el is begin
            if not counting:
                continue
            kind = _w_attr(el, "fldCharType")
            if kind == "begin":
                depth += 1
            elif kind == "end":
                depth -= 1
                if depth == 0:
                    return i, el
    return None


def _path_to(root: ET.Element, at: ET.Element) -> list[ET.Element] | None:
    """The elements from `root` down to `at`, both included."""
    path = [root]
    stack = [iter(root)]
    while stack:
        child = next(stack[-1], None)
        if child is None:
            stack.pop()
            path.pop()
            continue
        path.append(child)
        if child is at:
            return path
        stack.append(iter(child))
    return None


def _has_note(runs: list[dict[str, Any]]) -> bool:
    return any("footnote" in run for run in runs)


def _fields_balance(p: ET.Element) -> bool:
    """Whether every complex field in the paragraph begins and ends in it."""
    depth = 0
    for el in p.iter():
        if _local(el.tag) == "fldChar":
            kind = _w_attr(el, "fldCharType")
            depth += (kind == "begin") - (kind == "end")
            if depth < 0:
                return False
    return depth == 0


def _body_field(node: ET.Element, state: dict[str, Any]) -> dict[str, Any] | None:
    """One piece of a complex field in body text. Fields nest, so they are a stack.

    An allow-listed one (`Schema.field_token_of()`) not inside another is captured: its
    cached result becomes a run with `field`, and is returned when its end arrives
    (`token` None for anything else that ends, which signals the text before it to be
    flushed). Any other field keeps its cached result as text, and a field inside
    another's instruction (an IF's PAGE) is the instruction's, never text. None while
    nothing ends. PHP `bodyField()`."""
    fields: list[dict[str, Any]] = state["fields"]
    top = fields[-1] if fields else None
    if _local(node.tag) == "instrText":
        if top is not None and not top["separated"]:
            top["instr"].append(_text_content(node))
        return None
    kind = _w_attr(node, "fldCharType")
    if kind == "begin":
        if len(fields) >= _MAX_FIELD_DEPTH:
            state["fieldOverflow"] += 1
        else:
            fields.append({"instr": [], "separated": False, "token": None, "text": [], "deleted": [], "comments": {}, "props": None})
        return None
    if state["fieldOverflow"] > 0:
        state["fieldOverflow"] -= kind == "end"
        return None
    if top is None:
        return None
    if kind == "separate":
        if top["separated"]:
            return None  # its instruction has been read
        top["separated"] = True
        token = _field_token("".join(top["instr"]))
        if token != "" and all(f["separated"] and f["token"] is None for f in fields[:-1]):
            top["token"] = token
    elif kind == "end":
        fields.pop()
        if top["token"] is not None or not fields:
            return top
    return None


def _body_field_capture(state: dict[str, Any]) -> dict[str, Any] | bool | None:
    """Where body text goes while fields are open: False when it is an instruction's (some
    open field has not reached its result), the capturing field when one is, and None
    when it is plain text."""
    capture = None
    for field in state["fields"]:
        if not field["separated"]:
            return False
        if capture is None and field["token"] is not None:
            capture = field
    return capture


def _resolve_bookmarks(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Bookmark markers back into runs: a bookmark whose start and end hold exactly one run
    of text (after merging) is that run's `bookmark`; any other -- one spanning
    differently formatted runs, or ending in a later paragraph -- is a point,
    `{"text": "", "bookmark": name}`, where it starts. PHP `resolveBookmarks()`."""
    markers = [i for i, run in enumerate(runs) if _BOOKMARK in run]
    if not markers:
        return runs
    ends: dict[str, int] = {}
    for i in markers:
        if runs[i][_BOOKMARK] == "end":
            ends.setdefault(runs[i]["id"], i)
    # The marker after each one: a bookmark attaches only when the next marker is its own
    # end, so the runs between are looked at once.
    following = dict(zip(markers, markers[1:]))
    out: list[dict[str, Any]] = []
    i = 0
    while i < len(runs):
        run = runs[i]
        i += 1
        kind = run.get(_BOOKMARK)
        if kind is None:
            out.append(run)
        if kind != "start":
            continue
        end = ends.get(run["id"])
        if end is not None and following.get(i - 1) == end:
            merged = _merge_runs(runs[i:end])
            if len(merged) == 1 and merged[0]["text"] != "" and not merged[0].keys() & {"footnote", "field", "bookmark"}:
                out.append({**merged[0], "bookmark": run["name"]})
                i = end + 1
                continue
        out.append({"text": "", "bookmark": run["name"]})
    return out


def _first_child_by_name(parent: ET.Element | None, local_name: str) -> ET.Element | None:
    if parent is None:
        return None
    for node in list(parent):
        if _local(node.tag) == local_name:
            return node
    return None


def _first_descendant_by_name(parent: ET.Element, local_name: str) -> ET.Element | None:
    """Pre-order depth-first search, iteratively (see the module docstring)."""
    stack: list[ET.Element] = list(parent)[::-1]
    while stack:
        node = stack.pop()
        if _local(node.tag) == local_name:
            return node
        stack.extend(list(node)[::-1])
    return None


def _style_id_of(p: ET.Element) -> str | None:
    return _w_attr(_first_child_by_name(_first_child_by_name(p, "pPr"), "pStyle"), "val")


def _w_attr(el: ET.Element | None, name: str) -> str | None:
    """Read a namespaced (or namespace-less) attribute by LOCAL name.

    Covers `w:` and `r:` alike -- which is the point: files written with unusual
    prefixes still parse.
    """
    if el is None:
        return None
    for key, value in el.attrib.items():
        if _local(key) == name:
            return value
    return None


def _text_content(el: ET.Element) -> str:
    """DOM `textContent`: all descendant text, concatenated."""
    return "".join(el.itertext())


def _toggle_on(val: str | None) -> bool:
    """True unless the toggle attribute explicitly disables the property."""
    return val is None or val.lower() not in ("0", "false", "none", "off")


def _plain_text(runs: list[dict[str, Any]]) -> str:
    return "".join(str(r.get("text", "")) for r in runs)


def _merge_runs(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge adjacent runs with identical formatting and drop empties.

    Word fragments runs freely (spell-check, edit history); the model does not
    care.
    """
    merged: list[dict[str, Any]] = []
    texts: list[list[str]] = []  # what each merged run's text is made of
    for run in runs:
        # A footnote run's text is always "", and it is never merged: two
        # identical footnotes in a row are two footnotes. A field is never merged
        # either, and a bookmark or a field with no text is still there.
        is_note = "footnote" in run or "field" in run
        point = run["text"] == "" and "comments" in run and not is_note  # a point comment: no text, still there
        if run["text"] == "" and not is_note and not point and "bookmark" not in run:
            continue
        if merged and not is_note and not point and "footnote" not in merged[-1] and "field" not in merged[-1]:
            if {**merged[-1], "text": ""} == {**run, "text": ""}:
                texts[-1].append(run["text"])
                continue
        merged.append(dict(run))  # its own copy: its text may grow
        texts.append([run["text"]])
    for run, pieces in zip(merged, texts):
        if len(pieces) > 1:
            run["text"] = "".join(pieces)
    return merged


def _settings_even_and_odd(xml: bytes) -> bool:
    """Whether a settings part turns on even/odd headers. A DOCTYPE leaves it off.
    PHP `settingsEvenAndOdd()`."""
    root = _parse_xml(xml)
    el = _first_child_by_name(root, "evenAndOddHeaders") if root is not None else None
    return el is not None and _toggle_on(_w_attr(el, "val"))


def _rel_target_of_type(rels_xml: bytes, rel_type: str) -> str | None:
    """The target of the first internal relationship whose type ends `/{rel_type}`, or None."""
    root = _parse_xml(rels_xml)
    if root is None:
        return None
    for node in list(root):
        if (
            _local(node.tag) == "Relationship"
            and (node.get("Type") or "").endswith("/" + rel_type)
            and (node.get("TargetMode") or "").lower() != "external"
            and (node.get("Target") or "") != ""
        ):
            return node.get("Target")
    return None


def _int_of(value: str) -> int:
    """PHP's `(int)` of an attribute: `3abc` is 3 and `abc` is 0, where Python's `int()`
    throws on both; and one of any length is held to 64 bits."""
    match = re.match(r"^[ \t\n\r\v\f]*[+-]?\d+", value, re.ASCII)
    return php_int(match.group(0)) if match is not None else 0


def _emu(value: str) -> int:
    """An extent, or 0, which is no size, for one longer than any length: 15 digits at most,
    as a shape's (`shape_reader`)."""
    emu = _int_of(value)
    return emu if abs(emu) < 10**15 else 0
