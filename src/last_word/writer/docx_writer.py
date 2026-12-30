"""DOCX (Office Open XML / WordprocessingML) writer.

Takes a Doc model and produces a `.docx` Word / Pages / Google Docs /
LibreOffice Writer can open. The reference implementation is the PHP engine
(`LastWord\\Writer\\DocxWriter`) and the acceptance test for this file is
**byte-identical OOXML parts** against it, fixture by fixture.

A DOCX is a zip of XML parts following ECMA-376. This writer ships the minimal
viable set, in a FIXED entry order:

    [Content_Types].xml
    _rels/.rels
    docProps/core.xml               (dc:title, dc:creator -- only with a title or meta.author)
    word/document.xml
    word/styles.xml                 (Normal, Title, Heading1-6, Quote, CodeBlock,
                                     ListParagraph + InlineCode / Hyperlink char styles)
    word/numbering.xml              (bullet + decimal abstract numbering, 6 indent
                                     levels; one fresh instance per ordered list so
                                     numbering restarts)
    word/settings.xml               (only with even/odd bands or a footnote)
    word/header{1,2,3}.xml, footer{1,2,3}.xml
                                    (only with a running header / footer; numbered
                                     by slot: 1 default, 2 first page, 3 even pages)
    word/footnotes.xml              (only with a footnote; + its own _rels)
    word/_rels/document.xml.rels    (styles, numbering, hyperlinks, images)
    word/media/imageN.png|jpeg      (decoded data-URL images)

**Determinism.** No timestamps anywhere in the XML, fixed part order, and every
zip entry stamped with a fixed 1980-01-01 DOS date and a pinned `create_system`,
so `to_bytes()` twice on the same document yields identical bytes on any
platform. (The archive bytes still differ from PHP's -- PHP writes through
`ZipArchive`, with libzip's own version-made-by and mtimes. That is expected and
must never be a goal: a reader sees parts, never the container.)

**Unlike PHP, nothing touches the filesystem.** PHP's `ZipArchive` needs a real
path, so it allocates a temp directory per call and cleans it up in a `finally`;
`zipfile` writes into a `BytesIO`. The Node mirror is host-free for the same
reason and the polyglot plan makes that the normative container behaviour.

Block -> OOXML mapping:
    heading    -- w:p with pStyle Heading{n}
    paragraph  -- w:p (+ w:jc for align)
    list       -- w:p per item with numPr (ilvl per nesting depth)
    table      -- w:tbl with grid; header rows get w:tblHeader + shading +
                  forced-bold runs
    code       -- w:sdt tagged `lastword:code[:{lang}]` wrapping one
                  CodeBlock-styled w:p per line
    quote      -- w:sdt tagged `lastword:quote` wrapping Quote-styled paragraphs
    image      -- w:drawing inline; extents from widthPx/heightPx or sniffed
                  from the bytes (PNG IHDR / JPEG SOF), capped at 6.5in width
    pageBreak  -- w:br w:type="page"
    hr         -- empty paragraph with a bottom border
"""

from __future__ import annotations

import bisect
import hashlib
import io
import math
import os
import re
import zipfile
from pathlib import Path
from typing import Any, Callable, NamedTuple

from ..helpers import chart as chart_model
from ..helpers import image_size
from ..helpers.php import (
    is_numeric,
    is_php_int,
    php_base64_decode,
    php_float,
    php_int,
    php_int_round,
    php_str,
    php_trim,
    php_truthy,
)
from ..schema import doc_styles, revisions, run_walk, shapes
from ..schema.schema import Schema
from . import chart_part, comments_part, shape_xml, template_section
from .docx_template import DocxTemplate
from .template_section import TemplateSection
from ..helpers.xml import attr as xml_attr
from ..helpers.xml import declaration as xml_declaration
from ..helpers.xml import text as xml_text

NS_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
NS_PIC = "http://schemas.openxmlformats.org/drawingml/2006/picture"

NS_C = "http://schemas.openxmlformats.org/drawingml/2006/chart"

#: How far a list's number or bullet hangs out from its text, in twips.
LIST_HANGING = 360

#: The furthest Word indents, in twips.
MAX_INDENT = 31680

#: The style each entry of `styles` stands for.
_STYLE_IDS = {
    "title": "Title", **{f"heading{n}": f"Heading{n}" for n in range(1, 7)}, "paragraph": "Normal", "list": "ListParagraph",
    "quote": "Quote", "codeBlock": "CodeBlock", "inlineCode": "InlineCode", "footnote": "FootnoteText",
}

#: The attributes of a `w:spacing`, by the property each holds.
_SPACING = {"spaceBefore": "before", "spaceAfter": "after", "lineHeight": "line"}

#: EMU per pixel at 96dpi.
EMU_PER_PX = 9525

#: EMU per twip: the text column is measured in twips, a drawing in EMU.
EMU_PER_TWIP = 635

#: A chart's drawing id is offset from the images' so the two can never collide;
#: Word treats a repeated wp:docPr id as a damaged document. Shared with PHP.
CHART_DOCPR_BASE = 10000

#: ...and shapes and text boxes above the charts (at most `shapes.MAX_SHAPES`).
SHAPE_DOCPR_BASE = 20000

#: Max image width: 6.5in (letter width minus 1in margins) in EMU.
MAX_IMAGE_WIDTH_EMU = 5943600

#: Shaded fill for header cells + code blocks (hex, no #).
HEADER_FILL = "E7E7E7"

#: SDT tag prefixes carrying block metadata OOXML has no slot for. Shared
#: verbatim with both mirrors (`SDT_TAG_CODE` / `SDT_TAG_QUOTE`).
SDT_TAG_CODE = "lastword:code"
SDT_TAG_QUOTE = "lastword:quote"

#: The content control round a `{blocks}` header or footer, so one that is a single
#: plain paragraph still reads back as blocks rather than as the one-line band.
SDT_TAG_BAND = "lastword:band"

#: Every zip entry's DOS timestamp. 1980-01-01 is the earliest a DOS date can
#: express, and pinning it is what makes the container reproducible.
FIXED_DATE_TIME = (1980, 1, 1, 0, 0, 0)

_DATA_URL_RE = re.compile(r"^data:image/(png|jpe?g);base64,(.+)$", re.DOTALL)
_P_PR_TAG = re.compile(r"</?w:pPr>")
_HEX6_RE = re.compile(r"^#([0-9A-Fa-f]{6})\Z")

#: Page sizes in twips (1/1440in), portrait.
PAGE_SIZES: dict[str, tuple[int, int]] = {
    "letter": (12240, 15840),
    "legal": (12240, 20160),
    "a4": (11906, 16838),
}

#: Cell margins every table gets unless it says otherwise, in POINTS --
#: 3 / 5.4 / 3 / 5.4, which is 60 / 108 / 60 / 108 twips. 108 is the value Word
#: itself uses for default side margins, which is why it reads as an odd number
#: rather than a round one.
DEFAULT_CELL_MARGINS_PT: dict[str, float] = {"top": 3, "left": 5.4, "bottom": 3, "right": 5.4}

#: The border every table edge gets unless it says otherwise.
DEFAULT_BORDER: dict[str, Any] = {"style": "single", "width": 0.5}

TABLE_EDGES = ("top", "left", "bottom", "right", "insideH", "insideV")
BOX_EDGES = ("top", "left", "bottom", "right")


# ─── Units and property fragments ────────────────────────────────────────
#
# WordprocessingML measures four different things in four different units, and
# getting one wrong produces a document that opens fine and is the wrong size.
# They are collected here, once, so the three engines can be compared line for
# line:
#
#     points -> TWENTIETHS of a point (twips)  spacing, indents, margins
#     points -> HALF-points                    font size
#     points -> EIGHTHS of a point             border width
#     percent -> FIFTIETHS of a percent        table width
#
# Suite: fancy-conformance `last-word/docx-constructs`.


def _twips(value: Any) -> int | None:
    """Points -> twips."""
    return doc_styles.whole(php_float(value) * 20) if is_numeric(value) else None


def _half_points(value: Any) -> int | None:
    """Points -> half-points (w:sz on a run)."""
    if not is_numeric(value) or php_float(value) <= 0:
        return None
    return doc_styles.whole(php_float(value) * 2)


def _hex(value: Any) -> str | None:
    """#RRGGBB -> RRGGBB, upper-cased. Anything else is None."""
    if not isinstance(value, str):
        return None
    match = _HEX6_RE.match(value)
    return match.group(1).upper() if match is not None else None


#: The slot a band part is numbered by: `{kind}1` default, `{kind}2` first,
#: `{kind}3` even (PHP `DocxWriter::SLOT_NUMBERS`).
_SLOT_NUMBERS = {"default": 1, "first": 2, "even": 3}

#: The number the first part of a later stretch takes: past the first stretch's
#: slots, and past `template_section.FIRST_PAGE_ONLY_NUMBER`.
_LATER_PART_NUMBER = 5

#: A section break's dedicated paragraph takes as little of the page it ends as Word allows.
_SECTION_PARAGRAPH = '<w:spacing w:before="0" w:after="0" w:line="20" w:lineRule="exact"/><w:rPr><w:sz w:val="2"/></w:rPr>'


def _blank_band_xml(kind: str) -> str:
    """An empty header or footer part: a first or even page with no band, when
    the document's own band would otherwise show there. PHP `blankBandXml()`."""
    tag = "w:hdr" if kind == "header" else "w:ftr"
    return xml_declaration() + f'<{tag} xmlns:w="{NS_W}"><w:p/></{tag}>'


def _band(spec: Any) -> dict[str, Any] | None:
    """A band spec, normalised; None when it asks for nothing. Mirrors PHP DocxWriter::band()."""
    if not isinstance(spec, dict):
        return None
    slots = {k: spec[k] if isinstance(spec.get(k), str) else "" for k in ("left", "center", "right")}
    if slots["left"] == "" and slots["center"] == "" and slots["right"] == "":
        return None
    size = spec.get("size")
    slots["size"] = php_float(size) if is_numeric(size) and php_float(size) > 0 else 9.0
    slots["color"] = _hex(spec.get("color")) or "6B7280"
    return slots


def _shading_xml(value: Any) -> str:
    """`<w:shd>` -- the one spelling used for runs, paragraphs and cells alike."""
    fill = _hex(value)
    return "" if fill is None else f'<w:shd w:val="clear" w:color="auto" w:fill="{fill}"/>'


def _border_edge_xml(tag: str, border: dict[str, Any]) -> str:
    """One border edge.

    `style: none` becomes `w:val="nil"` with no width and no colour, because nil
    is the only way to REMOVE a border -- a zero width is not it, and a white
    one only hides it against a white page.
    """
    style = border.get("style") if isinstance(border.get("style"), str) else "single"
    if style == "none":
        return f'<w:{tag} w:val="nil"/>'
    style = style if style in Schema.BORDER_STYLES else "single"  # a document never validated
    raw = border.get("width")
    width = php_float(raw) if is_numeric(raw) else 0.5
    sz = max(2, min(96, php_int_round(width * 8)))
    color = _hex(border.get("color")) or "auto"
    return f'<w:{tag} w:val="{xml_attr(style)}" w:sz="{sz}" w:space="0" w:color="{color}"/>'


def _after_properties(xml: str, at: int) -> int:
    """Where the `w:pPr` that opens at `at` ends. A tracked formatting change holds another."""
    depth = 0
    for tag in _P_PR_TAG.finditer(xml, at):
        depth += -1 if tag.group().startswith("</") else 1
        if depth == 0:
            return tag.end()
    raise AssertionError("an unclosed w:pPr")


def _borders_xml(wrapper: str, borders: Any, edges: tuple[str, ...]) -> str:
    """A border container in the edge order its CT_ type declares.

    Absent edges are omitted, so a partial `borders` stays partial.
    """
    inner = ""
    if isinstance(borders, dict):
        for edge in edges:
            spec = borders.get(edge)
            if isinstance(spec, dict):
                inner += _border_edge_xml(edge, spec)
    return "" if inner == "" else f"<w:{wrapper}>{inner}</w:{wrapper}>"


def _margins_xml(wrapper: str, sides: Any) -> str:
    """A margin container. Sides are twips; a side not given is not emitted."""
    inner = ""
    if isinstance(sides, dict):
        for side in BOX_EDGES:
            twips = _twips(sides.get(side))
            if twips is not None:
                inner += f'<w:{side} w:w="{twips}" w:type="dxa"/>'
    return "" if inner == "" else f"<w:{wrapper}>{inner}</w:{wrapper}>"


#: The most space Word allows between a page border and what it is measured from, in points.
_PAGE_BORDER_MAX_SPACE = 31


def _page_borders_xml(doc: dict[str, Any], page: dict[str, Any]) -> str:
    """`w:pgBorders` for a page frame, or "". PHP `pageBordersXml()`.

    An inset Word can measure from the page edge (up to 31pt) is; a deeper one is
    measured from the text, as the margin less the inset and width, per edge. A
    frame Word cannot place exactly (a rule over 12pt, or a gap to the text over
    31pt) is drawn at Word's nearest.
    """
    frame = Schema.page_frame(doc)
    if frame is None:
        return ""
    rule = frame["width"] / 3 if frame["style"] == "double" else frame["width"]
    sz = max(2, min(96, php_int_round(rule * 8)))
    color = frame["color"][1:].upper()
    from_page = frame["inset"] <= _PAGE_BORDER_MAX_SPACE
    edges = ""
    for edge in ("top", "left", "bottom", "right"):
        space = frame["inset"] if from_page else page[edge] / 20 - frame["inset"] - frame["width"]
        space = max(0, min(_PAGE_BORDER_MAX_SPACE, php_int_round(space)))
        edges += f'<w:{edge} w:val="{frame["style"]}" w:sz="{sz}" w:space="{space}" w:color="{color}"/>'
    return f'<w:pgBorders w:offsetFrom="{"page" if from_page else "text"}">{edges}</w:pgBorders>'


def _columns_xml(columns: Any, text_twips: int) -> tuple[str, int]:
    """A stretch's w:cols and the width, in twips, its blocks lay out against (the
    narrowest column). Nothing for one column: absent w:cols is one column. Equal columns
    are w:num and w:space; unequal ones w:equalWidth="0" with a w:col each, the gap after
    each but the last. PHP `columnsXml()`."""
    count = Schema.column_count(columns)
    if not isinstance(columns, dict) or count == 1:
        return "", text_twips

    def tw(points: float) -> int:
        return max(0, php_int_round(points * 20))

    space = columns.get("space")
    gap = tw(float(space) if Schema.is_finite_number(space) else Schema.COLUMN_SPACE_DEFAULT)
    separator = ' w:sep="1"' if columns.get("separator") is True else ""
    opened = f'<w:cols w:num="{count}"{separator} w:space="{gap}"'
    geometry = Schema.column_geometry(columns, text_twips / 20)
    given = columns.get("widths")
    if not isinstance(given, list) or len(given) != count:
        return opened + "/>", Schema.column_text_twips(columns, text_twips)
    widths = [tw(w) for w in geometry["widths"]]
    gaps = [tw(g) for g in geometry["spaces"]]
    total = sum(widths) + sum(gaps)
    if total > text_twips and total > 0:
        # Unvalidated widths: scaled down to the page they are on.
        factor = text_twips / total
        widths = [max(1, math.floor(w * factor)) for w in widths]
        gaps = [math.floor(g * factor) for g in gaps]
    xml = opened + ' w:equalWidth="0">'
    for i, w in enumerate(widths):
        xml += f'<w:col w:w="{w}"' + (f' w:space="{gaps[i]}"' if i < len(gaps) else "") + "/>"
    return xml + "</w:cols>", max(1, min(widths))


def page_geometry(page: Any, base: dict[str, Any] | None = None) -> dict[str, Any]:
    """Page size, margins and the header / footer distances, in twips.

    The distances are `margins.header` / `margins.footer` (Word keeps them on
    w:pgMar too), 720 when absent. Unsigned in OOXML (ST_TwipsMeasure): an
    unvalidated negative is 0. `base` is a template's section geometry, which the
    document overrides field by field; the gutter, which the model has no field for,
    is the template's. PHP `pageGeometry()`.
    """
    page = page if isinstance(page, dict) else {}
    base = base or {}
    base_w, base_h = base.get("w"), base.get("h")
    base_landscape = False
    if isinstance(page.get("size"), str) or base_w is None or base_h is None:
        size = page["size"].lower() if isinstance(page.get("size"), str) else "letter"
        width, height = PAGE_SIZES.get(size, PAGE_SIZES["letter"])
    else:
        # The template's own shape, held portrait so orientation applies to it the
        # same way it applies to a named size.
        width, height = min(base_w, base_h), max(base_w, base_h)
        base_landscape = base["landscape"] or base_w > base_h

    orientation = page.get("orientation")
    if orientation not in ("landscape", "portrait"):
        orientation = "landscape" if base_landscape else "portrait"
    if orientation == "landscape":
        # Swapping the axes without w:orient gives a page that is the right
        # shape and prints portrait. Both are required.
        width, height = height, width

    margins = page.get("margins") if isinstance(page.get("margins"), dict) else {}

    def inherited(key: str, default: int) -> int:
        return default if base.get(key) is None else base[key]

    def side(key: str) -> int:
        value = _twips(margins.get(key))
        return inherited(key, 1440) if value is None else value

    def distance(key: str) -> int:
        value = _twips(margins.get(key))
        return inherited(key, 720) if value is None else max(0, value)

    return {
        "w": width,
        "h": height,
        "top": side("top"),
        "right": side("right"),
        "bottom": side("bottom"),
        "left": side("left"),
        "header": distance("header"),
        "footer": distance("footer"),
        "gutter": inherited("gutter", 0),
        "orientation": orientation,
    }


def split_columns(total: int, count: int, weights: list[float] | None = None) -> list[int]:
    """Split a width into `count` columns by relative weight.

    Any rounding remainder goes to the LAST column so the grid sums to the
    content width exactly. Three engines rounding independently is how one
    language ends up with a table a twip narrower than the other two.
    """
    if count < 1:
        return []
    values = weights if weights is not None and len(weights) == count else [1.0] * count
    total_weight = sum(values)
    if total_weight <= 0:
        values = [1.0] * count
        total_weight = float(count)

    out: list[int] = []
    used = 0
    for i in range(count - 1):
        width = php_int_round(total * (values[i] / total_weight))
        out.append(width)
        used += width
    out.append(total - used)
    return out


def _p_pr_inner(block: Any, style: str | None = None, num_pr: str = "") -> str:
    """Paragraph properties, in CT_PPr order, without the wrapper.

    pStyle, keepNext, numPr, pBdr, shd, spacing, ind, contextualSpacing, jc, outlineLvl.
    """
    block = block if isinstance(block, dict) else {}
    inner = ""
    if style is not None:
        inner += f'<w:pStyle w:val="{style}"/>'
    if php_truthy(block.get("keepNext")):
        inner += "<w:keepNext/>"
    elif block.get("keepNext") is False and (style or "").startswith("Heading"):
        inner += '<w:keepNext w:val="0"/>'
    inner += num_pr

    inner += _borders_xml("pBdr", block.get("borders"), BOX_EDGES)
    inner += _shading_xml(block.get("shading"))

    # before, after, line and lineRule all live on ONE w:spacing element;
    # emitting two would be invalid.
    spacing = ""
    before = _twips(block.get("spaceBefore"))
    if before is not None:
        spacing += f' w:before="{before}"'
    after = _twips(block.get("spaceAfter"))
    if after is not None:
        spacing += f' w:after="{after}"'
    line_height = block.get("lineHeight")
    if is_numeric(line_height) and php_float(line_height) > 0:
        spacing += f' w:line="{doc_styles.whole(php_float(line_height) * 240)}" w:lineRule="auto"'
    if spacing != "":
        inner += f"<w:spacing{spacing}/>"

    ind = ""
    left = _twips(block.get("indentLeft"))
    if left is not None:
        ind += f' w:left="{left}"'
    right = _twips(block.get("indentRight"))
    if right is not None:
        ind += f' w:right="{right}"'
    if ind != "":
        inner += f"<w:ind{ind}/>"
    # A list item sits against the next one (its style's contextual spacing) until it says how
    # far apart they are.
    if num_pr != "" and (before is not None or after is not None):
        inner += '<w:contextualSpacing w:val="0"/>'

    align = block.get("align")
    if isinstance(align, str) and align != "left":
        jc = {"center": "center", "right": "right", "justify": "both"}.get(align)
        if jc is not None:
            inner += f'<w:jc w:val="{jc}"/>'

    return inner


_REVISION_TAGS = {"insert": "ins", "delete": "del", "moveFrom": "moveFrom", "moveTo": "moveTo"}


class _RunRevision(NamedTuple):
    """A run's arrival (insert or moveTo) and departure (delete or moveFrom), or None."""

    arrival_kind: str | None
    arrival: dict[str, Any] | None
    departure_kind: str | None
    departure: dict[str, Any] | None

    @property
    def outer(self) -> tuple[str | None, dict[str, Any] | None]:
        """The element Word puts outermost."""
        return (self.arrival_kind, self.arrival) if self.arrival is not None else (self.departure_kind, self.departure)


def _revision_of(run: dict[str, Any]) -> _RunRevision:
    rev = run.get("revision")

    def pick(*kinds: str) -> tuple[str | None, dict[str, Any] | None]:
        for kind in kinds:
            if isinstance(rev, dict) and isinstance(rev.get(kind), dict):
                return kind, rev[kind]
        return None, None

    return _RunRevision(*pick("insert", "moveTo"), *pick("delete", "moveFrom"))


def _link_of(run: dict[str, Any]) -> str | None:
    link = run.get("link")
    return link if isinstance(link, str) and link != "" and "footnote" not in run else None


def _span(runs: list[dict[str, Any]], i: int, continues: Callable[[dict[str, Any]], bool]) -> int:
    """Where a span that starts at `i` ends (exclusive): every run `continues` accepts, and
    the comment markers between them, never a marker at its end."""
    end = i
    for j in range(i, len(runs)):
        if comments_part.RAW in runs[j]:
            continue
        if not continues(runs[j]):
            break
        end = j + 1
    return end


def _shows_section(band: Any) -> bool:
    """Whether a band has a `{section}` token in any of its text. The data of a picture is not
    text, and may be megabytes."""
    stack = [band]
    while stack:
        value = stack.pop()
        if isinstance(value, str):
            if "{section}" in value:
                return True
        elif isinstance(value, dict):
            picture = value.get("type") == "image"
            stack.extend(inner for key, inner in value.items() if not (picture and key == "src"))
        elif isinstance(value, (list, tuple)):
            stack.extend(value)
    return False


def _move_key(kind: str | None, entry: dict[str, Any]) -> tuple[str, str] | None:
    return (kind, entry["name"]) if kind in ("moveFrom", "moveTo") and isinstance(entry.get("name"), str) else None


def _layout_rows(rows: list[dict[str, Any]]) -> tuple[list[list[dict[str, Any]]], int]:
    """Lay a table's authored rows onto a grid, resolving both merge directions.

    The author writes cells HTML-style: a `rowSpan` cell appears ONCE, and the
    rows it covers list only their own remaining cells. OOXML has no such
    shorthand -- every row must carry a cell for every grid column, and a row
    that is short is a malformed table Word repairs by shifting everything left.
    So the covered rows get a synthesised `w:vMerge` continuation here.
    """
    pending: dict[int, dict[str, Any]] = {}  # column -> the merge still owed rows there
    owed: list[int] = []  # those columns, in order
    laid: list[list[dict[str, Any]]] = []
    col_count = 1

    for row in rows:
        authored = [c for c in _iter_list(row.get("cells")) if isinstance(c, dict)]
        line: list[dict[str, Any]] = []
        col = 0
        nxt = 0
        # The columns whose merge starts or ends in this row. The row has passed them, so
        # `owed` can wait for its end.
        started: list[int] = []
        ended: list[int] = []

        while True:
            held = pending.get(col)
            if held is not None:
                # A continuation carries the origin's shading and nothing else:
                # without the fill the merged block renders striped, and with
                # the origin's borders it would draw a rule straight through
                # its own middle.
                line.append(
                    {
                        "cell": {"blocks": []},
                        "span": held["span"],
                        "vMerge": "continue",
                        "shading": held["shading"],
                    }
                )
                held["rows"] -= 1
                if held["rows"] == 0:
                    del pending[col]
                    ended.append(col)
                col += held["span"]
                continue

            if nxt < len(authored):
                cell = authored[nxt]
                nxt += 1
                span = Schema.col_span(cell.get("colSpan"))
                row_span = max(1, php_int(cell.get("rowSpan")) if is_numeric(cell.get("rowSpan")) else 1)
                line.append(
                    {
                        "cell": cell,
                        "span": span,
                        "vMerge": "restart" if row_span > 1 else None,
                        "shading": cell.get("shading"),
                    }
                )
                if row_span > 1:
                    pending[col] = {"rows": row_span - 1, "span": span, "shading": cell.get("shading")}
                    started.append(col)
                col += span
                continue

            # Nothing authored left -- but a merge started further right still
            # owes this row a continuation.
            ahead = bisect.bisect_right(owed, col)
            if ahead == len(owed):
                break
            col = owed[ahead]

        if len(started) + len(ended) > 32:
            owed = sorted(pending)
        else:
            for at in ended:
                del owed[bisect.bisect_left(owed, at)]
            for at in started:
                bisect.insort(owed, at)
        col_count = max(col_count, col)
        laid.append(line)

    return laid, col_count


class DocxWriter:
    """Mirrors `LastWord\\Writer\\DocxWriter`."""

    def __init__(self, template: DocxTemplate | None = None) -> None:
        # The house template this document is rendered onto, or None for the built-in look.
        self._template = template
        # The kinds ("header" | "footer") whose parts come from the template's section
        # rather than the document's own band.
        self._template_kinds: list[str] = []
        # Added to every wp:docPr id: the largest a template's letterhead parts use.
        self._drawing_id_offset = 0
        # Relationships beyond styles(rId1) + numbering(rId2), keyed by rId.
        self._rels: dict[str, dict[str, str]] = {}
        self._link_ids: dict[str, str] = {}  # each link target's relationship, in the part being written
        # Media files queued for the archive, keyed by archive path.
        self._media_files: dict[str, bytes] = {}
        # ...the part each picture was stored as, by its data URL and by its bytes.
        self._media_of: dict[str, str] = {}
        self._media_size: dict[str, dict[str, int] | None] = {}  # its pixel size, by part
        self._media_by_digest: dict[tuple[str, bytes], str] = {}
        self._rel_counter = 2
        self._image_counter = 0
        # Chart parts queued for the archive, in chart order (chart N is index N-1).
        self._charts: list[dict[str, Any]] = []
        # Ordered-list numbering instances allocated (numIds 2..N+1).
        self._ordered_list_count = 0
        # Twips between the page margins; set from `page` before any block
        # renders. Table grids are laid out against it.
        self._content_width = 9360
        # The document's own running headers and footers, as finished parts:
        # part name -> part XML, the name `{kind}{n}` numbered by SLOT -- 1 the
        # default (`page.header`), 2 the first page (`page.firstHeader`), 3 even
        # pages (`page.evenHeader`) -- written as `word/{name}.xml` with
        # relationship id `rId{Kind}{n}`. Empty when none were asked for.
        self._bands: dict[str, str] = {}
        # `w:titlePg` / `w:evenAndOddHeaders`: the document has a first (even)
        # band of its own, or a carried template part needs it.
        # A `{blocks}` band's OWN relationships, by part name.
        self._band_rels: dict[str, dict[str, dict[str, str]]] = {}
        # True while a `{blocks}` header or footer renders: its field tokens are live,
        # and it holds no footnote.
        self._in_band = False
        self._field_section = "1"
        self._band_part_at: dict[str, str] = {}
        # Whether the band set at each origin has a `{section}` token.
        self._shows_section: dict[str, bool] = {}
        self._blank_part: dict[str, str] = {}
        self._next_part: dict[str, int] = {}
        self._even_and_odd = False
        self._has_background = False
        # The cached results an AUTHOR / TITLE field gets: `meta.author` and
        # the document `title`, or "".
        self._field_author = ""
        self._field_title = ""
        # The document's footnotes, id -> `w:footnote` content (without the
        # wrapper), numbered 1, 2, 3 in document order as their runs render.
        # The separator (-1) and continuation separator (0) Word requires are
        # written around them. Empty without a footnote, and then nothing about
        # the package changes.
        self._footnotes: dict[int, str] = {}
        # word/footnotes.xml's OWN relationships (its links and images),
        # written as word/_rels/footnotes.xml.rels.
        self._footnote_rels: dict[str, dict[str, str]] = {}
        self._footnote_link_ids: dict[str, str] = {}
        self._footnote_rel_counter = 0
        # True while a footnote's blocks render: a footnote run inside one
        # renders as nothing.
        self._in_footnote = False
        # Whether this document needs word/settings.xml.
        self._has_settings = False
        self._comments = comments_part.CommentsPart({})
        # Shapes written so far: each one's name, and its stacking order when it floats.
        self._shape_counter = 0
        # True while a text box's blocks render.
        self._in_text_box = False
        # The last tracked change's `w:id`, and each move's run count, runs written so far
        # and range id, by (kind, name).
        self._revision_id = 0
        self._move_ranges: dict[tuple[str, str], dict[str, int]] = {}
        # The last `w:bookmarkStart` id used: unique across the body, a toc's included.
        self._bookmark_id = 0
        # The body's bookmarks, lower-cased name -> name: an internal link is matched
        # ignoring case, as Word does, and written in its bookmark's spelling.
        self._bookmark_names: dict[str, str] = {}
        # The deepest heading level any `toc` lists, 0 without one; the headings at or
        # above it, which get a hidden `_Toc` bookmark; and each toc's levels, by the
        # number of the placeholder it rendered as (it lists headings after it too).
        self._toc_levels = 0
        self._toc_headings: list[tuple[int, str, str]] = []
        self._toc_blocks: list[int] = []

    # ─── Public ──────────────────────────────────────────────────────────

    def write(self, doc: dict[str, Any], path: str | os.PathLike[str]) -> dict[str, Any]:
        """Write a document to disk. Synchronous -- Python has a sync FS."""
        data = self.to_bytes(doc)
        target = Path(path)
        if target.parent and not target.parent.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

        blocks = doc.get("blocks") or []
        return {
            "path": str(path),
            "bytes": len(data),
            "blocks": len(blocks) if isinstance(blocks, (list, dict)) else 0,
        }

    def to_bytes(self, doc: dict[str, Any]) -> bytes:
        """Build the DOCX archive and return its bytes."""
        self._rels = {}
        self._link_ids = {}
        self._media_files = {}
        self._media_of = {}
        self._media_size = {}
        self._media_by_digest = {}
        # rId1 = styles, rId2 = numbering, rId3 = the template's theme when there is one.
        themed = self._template is not None and self._template.theme is not None
        self._rel_counter = 3 if themed else 2
        section = self._template.section if self._template is not None else None
        # Drawing ids are unique across the package, the letterhead's parts included.
        self._drawing_id_offset = section.max_drawing_id if section is not None else 0
        self._image_counter = 0
        self._charts = []
        self._ordered_list_count = 0
        self._footnotes = {}
        self._footnote_rels = {}
        self._footnote_link_ids = {}
        self._footnote_rel_counter = 0
        self._in_footnote = False
        self._in_band = False
        self._shape_counter = 0
        self._in_text_box = False
        self._band_rels = {}
        self._comments = comments_part.CommentsPart(doc)
        self._start_revisions(doc)
        self._use_styles(doc)
        self._bookmark_id = 0
        self._bookmark_names = {}
        for run, _, where in run_walk.all_runs(doc):
            if where == "body" and Schema.is_bookmark_name(run.get("bookmark")):
                self._bookmark_names.setdefault(run["bookmark"].lower(), run["bookmark"])
        self._toc_headings = []
        self._toc_blocks = []
        self._toc_levels = max(
            (_toc_levels_of(b) for b in _iter_list(doc.get("blocks")) if isinstance(b, dict) and b.get("type") == "toc"),
            default=0,
        )

        has_title = "title" in doc
        # meta.author (PHP 0.16.0) is dc:creator, beside the title in the core
        # part; a document with neither writes no core part, as before.
        meta = doc.get("meta")
        author = meta.get("author") if isinstance(meta, dict) else None
        if not isinstance(author, str) or author == "":
            author = None
        has_core = has_title or author is not None
        self._field_author = author or ""
        self._field_title = doc["title"] if isinstance(doc.get("title"), str) else ""

        # document.xml first -- it registers hyperlink/image rels and media
        # files, and counts the ordered-list numbering instances numbering.xml
        # must declare.
        document_xml = self._build_document_xml(doc)

        parts: list[tuple[str, bytes]] = [
            ("[Content_Types].xml", self._build_content_types(has_core).encode("utf-8")),
            ("_rels/.rels", self._build_top_rels(has_core).encode("utf-8")),
        ]
        if has_core:
            parts.append(
                (
                    "docProps/core.xml",
                    self._build_core_xml(php_str(doc.get("title")) if has_title else None, author).encode("utf-8"),
                )
            )
        parts.append(("word/document.xml", document_xml.encode("utf-8")))
        parts.append(("word/styles.xml", self._build_styles(doc)))
        parts.append(("word/numbering.xml", self._build_numbering().encode("utf-8")))
        if self._has_settings:
            parts.append(("word/settings.xml", self._build_settings().encode("utf-8")))
        if themed:
            # The theme travels WITH the styles: a style naming a theme colour or font
            # resolves against whatever theme is in the package.
            parts.append(("word/theme/theme1.xml", self._template.theme))
        for name, band_xml in self._bands.items():
            parts.append((f"word/{name}.xml", band_xml.encode("utf-8")))
            if self._band_rels.get(name):
                parts.append((f"word/_rels/{name}.xml.rels", self._rels_xml(self._band_rels[name]).encode("utf-8")))
        # The template's letterhead parts, byte for byte, each followed by its own
        # regenerated relationships.
        for name, carried in self._template_parts().items():
            parts.append((name, carried["xml"]))
            if carried["rels"] is not None:
                parts.append((f"word/_rels/{name[len('word/'):]}.rels", carried["rels"].encode("utf-8")))
        if self._footnotes:
            parts.append(("word/footnotes.xml", self._build_footnotes().encode("utf-8")))
            if self._footnote_rels:
                parts.append(
                    ("word/_rels/footnotes.xml.rels", self._rels_xml(self._footnote_rels).encode("utf-8"))
                )
        if self._comments.has():
            parts.append(("word/comments.xml", self._comments.comments_xml().encode("utf-8")))
            if self._comments.has_extended():
                parts.append(("word/commentsExtended.xml", self._comments.extended_xml().encode("utf-8")))
        parts.append(
            ("word/_rels/document.xml.rels", self._build_document_rels().encode("utf-8"))
        )
        parts.extend(self._media_files.items())
        parts.extend(self._template_media().items())
        for n, chart in enumerate(self._charts, start=1):
            parts.append((f"word/charts/chart{n}.xml", chart["xml"].encode("utf-8")))
            parts.append((f"word/charts/_rels/chart{n}.xml.rels", chart["rels"].encode("utf-8")))
            parts.append(
                (
                    f"word/embeddings/Microsoft_Excel_Worksheet{n}.xlsx",
                    _zip_parts([(name, xml.encode("utf-8")) for name, xml in chart["workbook"]]),
                )
            )

        return _zip_parts(parts)

    # ─── Template section (letterhead) ───────────────────────────────────

    def _template_parts(self) -> dict[str, dict[str, Any]]:
        """The carried template header and footer parts, output path -> part: headers,
        then footers, each in reference order."""
        out: dict[str, dict[str, Any]] = {}
        for kind in self._template_kinds:
            out.update(self._template.section.parts.get(kind, {}))
        return out

    def _template_media(self) -> dict[str, bytes]:
        """Media the carried parts use, output path -> bytes, in number order. Media of a
        kind the document replaced with its own band is not included."""
        out: dict[str, bytes] = {}
        for kind in self._template_kinds:
            out.update(self._template.section.media.get(kind, {}))
        return dict(sorted(out.items(), key=lambda item: template_section.media_number(item[0])))

    # ─── Parts ───────────────────────────────────────────────────────────

    def _build_content_types(self, has_core: bool) -> str:
        # RULING PENDING: documents.md §1.2 rules for the Node behaviour here --
        # declare only the extensions the document actually contains. The
        # shipped PHP engine declares png and jpeg unconditionally and this port
        # follows it; both are valid OOXML.
        xml = [xml_declaration()]
        xml.append('<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">')
        xml.append(
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-'
            'package.relationships+xml"/>'
        )
        xml.append('<Default Extension="xml" ContentType="application/xml"/>')
        xml.append('<Default Extension="png" ContentType="image/png"/>')
        xml.append('<Default Extension="jpeg" ContentType="image/jpeg"/>')
        if self._charts:
            xml.append(
                '<Default Extension="xlsx" ContentType="application/vnd.openxmlformats-'
                'officedocument.spreadsheetml.sheet"/>'
            )
        # A Default per extension the template's media brings that png / jpeg do not
        # cover: an image with no declared type is a package Word cannot read.
        extensions = {name.rpartition(".")[2] for name in self._template_media()} - {"png", "jpeg"}
        for ext in sorted(extensions):
            xml.append(f'<Default Extension="{ext}" ContentType="{template_section.MEDIA[ext]}"/>')
        xml.append(
            '<Override PartName="/word/document.xml" ContentType="application/vnd.'
            'openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        )
        xml.append(
            '<Override PartName="/word/styles.xml" ContentType="application/vnd.'
            'openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        )
        xml.append(
            '<Override PartName="/word/numbering.xml" ContentType="application/vnd.'
            'openxmlformats-officedocument.wordprocessingml.numbering+xml"/>'
        )
        if self._has_settings:
            xml.append(
                '<Override PartName="/word/settings.xml" ContentType="application/vnd.'
                'openxmlformats-officedocument.wordprocessingml.settings+xml"/>'
            )
        if self._template is not None and self._template.theme is not None:
            xml.append(
                '<Override PartName="/word/theme/theme1.xml" ContentType="application/vnd.'
                'openxmlformats-officedocument.theme+xml"/>'
            )
        for name in [*self._bands, *(part[len("word/") : -len(".xml")] for part in self._template_parts())]:
            kind = "header" if name.startswith("header") else "footer"
            xml.append(
                f'<Override PartName="/word/{name}.xml" ContentType="application/vnd.'
                f'openxmlformats-officedocument.wordprocessingml.{kind}+xml"/>'
            )
        if self._footnotes:
            xml.append(
                '<Override PartName="/word/footnotes.xml" ContentType="application/vnd.'
                'openxmlformats-officedocument.wordprocessingml.footnotes+xml"/>'
            )
        for name in ("comments", "commentsExtended")[: self._comments.has() + self._comments.has_extended()]:
            xml.append(
                f'<Override PartName="/word/{name}.xml" ContentType="application/vnd.'
                f'openxmlformats-officedocument.wordprocessingml.{name}+xml"/>'
            )
        for n in range(1, len(self._charts) + 1):
            xml.append(
                f'<Override PartName="/word/charts/chart{n}.xml" ContentType="application/vnd.'
                'openxmlformats-officedocument.drawingml.chart+xml"/>'
            )
        if has_core:
            xml.append(
                '<Override PartName="/docProps/core.xml" ContentType="application/vnd.'
                'openxmlformats-package.core-properties+xml"/>'
            )
        xml.append("</Types>")
        return "".join(xml)

    def _build_top_rels(self, has_core: bool) -> str:
        xml = xml_declaration()
        xml += (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
            'relationships">'
        )
        xml += (
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
            'officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        )
        if has_core:
            xml += (
                '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/'
                'package/2006/relationships/metadata/core-properties" '
                'Target="docProps/core.xml"/>'
            )
        xml += "</Relationships>"
        return xml

    def _build_core_xml(self, title: str | None, author: str | None) -> str:
        """docProps/core.xml carrying dc:title -- the cross-language title slot --
        and, from 0.9.0 (PHP 0.16.0), dc:creator for `meta.author`, title first.

        Each only when there is one, so a title-only part is byte-for-byte what
        it always was. Byte-identical to both mirrors' output. Deterministic: no
        dcterms created/modified timestamps.
        """
        return (
            xml_declaration()
            + '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/'
            'metadata/core-properties" '
            + 'xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:dcterms="http://purl.org/dc/terms/" '
            + 'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            + ("<dc:title>" + xml_text(title) + "</dc:title>" if title is not None else "")
            + ("<dc:creator>" + xml_text(author) + "</dc:creator>" if author is not None else "")
            + "</cp:coreProperties>"
        )

    def _build_document_rels(self) -> str:
        xml = [xml_declaration()]
        xml.append(
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
            'relationships">'
        )
        xml.append(
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
            'officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        )
        xml.append(
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/'
            'officeDocument/2006/relationships/numbering" Target="numbering.xml"/>'
        )
        if self._template is not None and self._template.theme is not None:
            xml.append(
                '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/'
                'officeDocument/2006/relationships/theme" Target="theme/theme1.xml"/>'
            )
        if self._has_settings:
            xml.append(
                '<Relationship Id="rIdSettings" Type="http://schemas.openxmlformats.org/'
                'officeDocument/2006/relationships/settings" Target="settings.xml"/>'
            )
        if self._footnotes:
            xml.append(
                '<Relationship Id="rIdFootnotes" Type="http://schemas.openxmlformats.org/'
                'officeDocument/2006/relationships/footnotes" Target="footnotes.xml"/>'
            )
        if self._comments.has():
            xml.append(
                '<Relationship Id="rIdComments" Type="http://schemas.openxmlformats.org/'
                'officeDocument/2006/relationships/comments" Target="comments.xml"/>'
            )
            if self._comments.has_extended():
                xml.append(
                    '<Relationship Id="rIdCommentsExtended" Type="http://schemas.microsoft.com/office/'
                    '2011/relationships/commentsExtended" Target="commentsExtended.xml"/>'
                )
        targets = [(name, f"rId{name.capitalize()}") for name in self._bands]
        targets += [(part[len("word/") : -len(".xml")], carried["rid"]) for part, carried in self._template_parts().items()]
        for name, rid in targets:
            kind = "header" if name.startswith("header") else "footer"
            xml.append(
                f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/'
                f'officeDocument/2006/relationships/{kind}" Target="{name}.xml"/>'
            )
        xml.append(self._relationships(self._rels))
        xml.append("</Relationships>")
        return "".join(xml)

    def _rels_xml(self, rels: dict[str, dict[str, str]]) -> str:
        """A part's own relationships part. Mirrors PHP `relsXml()`."""
        return (
            xml_declaration()
            + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + self._relationships(rels)
            + "</Relationships>"
        )

    @staticmethod
    def _relationships(rels: dict[str, dict[str, str]]) -> str:
        """Hyperlink, chart and image relationships, in the order they were made."""
        xml: list[str] = []
        for rid, rel in rels.items():
            if rel["type"] == "hyperlink":
                xml.append(
                    f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/'
                    'officeDocument/2006/relationships/hyperlink" Target="'
                    + xml_attr(rel["target"])
                    + '" TargetMode="External"/>'
                )
            elif rel["type"] == "chart":
                xml.append(
                    f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/'
                    'officeDocument/2006/relationships/chart" Target="'
                    + xml_attr(rel["target"])
                    + '"/>'
                )
            else:
                xml.append(
                    f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/'
                    'officeDocument/2006/relationships/image" Target="'
                    + xml_attr(rel["target"])
                    + '"/>'
                )
        return "".join(xml)

    def _build_document_xml(self, doc: dict[str, Any]) -> str:
        section = self._template.section if self._template is not None else None
        stretches = Schema.stretches(doc)

        # Table grids are laid out against the section's content width, so it
        # has to be known before any block renders. Carrying 9360 as a literal
        # -- which all three engines did -- silently gives a document with
        # narrowed margins a table that no longer matches its own page.
        #
        # The title lives in docProps/core.xml (dc:title) -- the cross-language
        # slot -- not in a body paragraph.
        geometry: list[dict[str, Any]] = []
        columns: list[str] = []
        bodies: list[str] = []
        for stretch in stretches:
            page = page_geometry(stretch["doc"].get("page"), section.page if section is not None else None)
            geometry.append(page)
            # In columns, a block is laid out against the narrowest column it may land in.
            cols, self._content_width = _columns_xml(
                _page_spec(stretch).get("columns"), page["w"] - page["left"] - page["right"]
            )
            columns.append(cols)
            bodies.append(self._render_blocks(list(stretch["blocks"].values())))
        if self._toc_blocks:
            bodies = [_TOC_PLACEHOLDER.sub(lambda m: self._toc_xml(self._toc_blocks[int(m.group(1))]), b) for b in bodies]

        # Header/footer references come FIRST in w:sectPr (before w:pgSz). Every
        # stretch's own parts before any w:sectPr is written: a later stretch's even
        # band turns even-and-odd on for the whole document. Mirrors PHP
        # `buildDocumentXml()`.
        self._bands = {}
        self._template_kinds = []
        self._band_part_at = {}
        self._shows_section = {}
        self._blank_part = {}
        self._next_part = {"header": _LATER_PART_NUMBER, "footer": _LATER_PART_NUMBER}
        own: list[dict[str, dict[str, str]]] = []
        kinds: list[list[str]] = []
        for k, stretch in enumerate(stretches):
            page = geometry[k]
            self._content_width = page["w"] - page["left"] - page["right"]
            self._field_section = str(k + 1)
            slots, taken = self._stretch_bands(stretch, k, section)
            own.append(slots)
            kinds.append(taken)
            if k == 0:
                self._template_kinds = taken

        # On when the document has a first (even) band of its own, or a carried template
        # part needs it. A section has its own w:titlePg; even-and-odd is the document's.
        title_pg: list[bool] = []
        self._even_and_odd = False
        for k in range(len(stretches)):
            own_types = {t for slots in own[k].values() for t in slots}
            carried = {t for kind in kinds[k] for t, _ in section.references[kind]}
            title_pg.append("first" in own_types or (k == 0 and "first" in carried and section.title_pg))
            if "even" in own_types or ("even" in carried and section.even_and_odd):
                self._even_and_odd = True

        seen: dict[str, set[str]] = {}
        body: list[str] = []
        last = len(stretches) - 1
        for k, stretch in enumerate(stretches):
            references = self._section_references(k, own[k], kinds[k], title_pg[k], seen, section)
            page = geometry[k]
            orient = ' w:orient="landscape"' if page["orientation"] == "landscape" else ""
            sect_pr = (
                "<w:sectPr>"
                + references
                # CT_SectPr: w:type follows the references.
                + ('<w:type w:val="continuous"/>' if k > 0 and _page_spec(stretch).get("start") == "continuous" else "")
                + f'<w:pgSz w:w="{page["w"]}" w:h="{page["h"]}"{orient}/>'
                f'<w:pgMar w:top="{page["top"]}" w:right="{page["right"]}" '
                f'w:bottom="{page["bottom"]}" w:left="{page["left"]}" '
                f'w:header="{page["header"]}" w:footer="{page["footer"]}" w:gutter="{page["gutter"]}"/>'
                # CT_SectPr is a sequence: pgBorders follows pgMar (and paperSrc),
                # and titlePg comes after both.
                + _page_borders_xml(stretch["doc"], page)
                + columns[k]
                + ("<w:titlePg/>" if title_pg[k] else "")
                + "</w:sectPr>"
            )
            if k < last:
                body.append(bodies[k] + "<w:p><w:pPr>" + _SECTION_PARAGRAPH + sect_pr + "</w:pPr></w:p>")
            else:
                # A last section with nothing in it still needs a paragraph to be a page.
                body.append(("<w:p/>" if k > 0 and bodies[k] == "" else bodies[k]) + sect_pr)

        # The page colour is the document's first child, before the body. Word and
        # LibreOffice show it only when settings carry w:displayBackgroundShape, so a
        # settings part is written with it.
        page_spec = doc.get("page") if isinstance(doc.get("page"), dict) else {}
        background = _hex(page_spec.get("background"))
        self._has_background = background is not None
        # Footnotes are registered as the body renders, above, so they are known here.
        self._has_settings = (
            self._has_background or self._even_and_odd or bool(self._footnotes) or bool(self._toc_blocks)
        )

        return (
            xml_declaration()
            + "<w:document"
            + f' xmlns:w="{NS_W}"'
            + f' xmlns:r="{NS_R}"'
            + f' xmlns:wp="{NS_WP}"'
            + f' xmlns:a="{NS_A}"'
            + f' xmlns:pic="{NS_PIC}">'
            + (f'<w:background w:color="{background}"/>' if background is not None else "")
            + "<w:body>"
            + "".join(body)
            + "</w:body>"
            + "</w:document>"
        )

    def _stretch_bands(
        self, stretch: dict[str, Any], k: int, section: TemplateSection | None
    ) -> tuple[dict[str, dict[str, str]], list[str]]:
        """One stretch's own header and footer parts, kind -> reference type -> rId, in
        slot order, header before footer; and the kinds it takes from the template.

        A kind the document gives a band of its own is the document's, ALL of it: the
        template's default, first and even parts of that kind are dropped. Under
        `template_first_page_only` the template's part is only the first page's, so it
        gives way to a first band of the document's own and to nothing else. A later
        stretch keeps the template's kind only while nothing has named that band.
        PHP `stretchBands()`.
        """
        page_spec = _page_spec(stretch)
        own: dict[str, dict[str, str]] = {}
        kinds: list[str] = []
        for kind in ("header", "footer"):
            for slot_type, n in _SLOT_NUMBERS.items():
                key = kind if slot_type == "default" else slot_type + kind.capitalize()
                name = self._band_part(
                    k, kind, n, slot_type, page_spec.get(key), stretch["origins"].get(key, key), "default" in own.get(kind, {})
                )
                if name is not None:
                    own.setdefault(kind, {})[slot_type] = f"rId{name.capitalize()}"
            if section is None or not section.references.get(kind):
                continue
            if k == 0:
                if ("first" not in own.get(kind, {})) if section.first_page_only else kind not in own:
                    kinds.append(kind)
            elif not section.first_page_only and kind in self._template_kinds and kind not in own and page_spec.get(kind) is None:
                kinds.append(kind)
        return own, kinds

    def _band_part(self, k: int, kind: str, n: int, slot_type: str, spec: Any, origin: str, has_default: bool) -> str | None:
        """The part a stretch's band slot is written to, or None when it asks for nothing.

        The first stretch's are numbered by slot, as a document of one stretch has always
        had them. A later stretch shares a part only with a stretch whose band was set in
        the same place and whose text is the same width, because the part holds tab stops
        at that width. A band with a `{section}` token shares with nothing: its cached
        result is its number. PHP `bandPart()`.
        """
        if origin not in self._shows_section:
            self._shows_section[origin] = _shows_section(spec)
        at = f"{origin}|{self._content_width}" + (f"|{k}" if self._shows_section[origin] else "")
        if k > 0 and at in self._band_part_at:
            return self._band_part_at[at]
        name = f"{kind}{n if k == 0 else self._next_part[kind]}"
        xml = self._slot_xml(name, kind, spec)
        if xml is None:
            if slot_type == "default" or not isinstance(spec, (dict, list)) or not has_default:
                return None
            if k > 0:
                return self._blank_part_for(kind)
            xml = _blank_band_xml(kind)
        if k > 0:
            self._next_part[kind] += 1
        self._bands[name] = xml
        self._band_part_at[at] = name
        return name

    def _blank_part_for(self, kind: str) -> str:
        """The part a later stretch points at when it shows no band of this kind."""
        if kind not in self._blank_part:
            name = f"{kind}{self._next_part[kind]}"
            self._next_part[kind] += 1
            self._bands[name] = _blank_band_xml(kind)
            self._blank_part[kind] = name
        return self._blank_part[kind]

    def _section_references(
        self,
        k: int,
        own: dict[str, dict[str, str]],
        kinds: list[str],
        title_pg: bool,
        seen: dict[str, set[str]],
        section: TemplateSection | None,
    ) -> str:
        """One w:sectPr's header and footer references.

        With a switch on, a kind with no part for those pages shows its default there. A
        template's own kind keeps its own references, in its own order, and is filled
        only when the switch is not the template's (which then never meant that page to be
        blank). In a later section Word inherits any reference it leaves out from the
        section before, so a band that stretch does not show has to be blanked out loud.
        PHP `sectionReferences()`.
        """
        active = {"default": True, "first": title_pg, "even": self._even_and_odd}
        references = ""
        for kind in ("header", "footer"):
            theirs = kind in kinds and not section.first_page_only
            slots = {} if theirs else dict(own.get(kind, {}))
            if kind in kinds:
                for slot_type, rid in section.references[kind]:
                    # A first page's is never inherited, a template's included.
                    if not (theirs and k > 0 and slot_type == "first"):
                        slots.setdefault(slot_type, rid)
            meant = {"first": theirs and k == 0 and section.title_pg, "even": theirs and section.even_and_odd}
            for slot_type in ("first", "even"):
                if active[slot_type] and not meant[slot_type] and slot_type not in slots and "default" in slots:
                    slots[slot_type] = slots["default"]
            for slot_type, on in active.items():
                if k > 0 and on and slot_type not in slots and slot_type in seen.get(kind, set()):
                    slots[slot_type] = f"rId{self._blank_part_for(kind).capitalize()}"
            for slot_type in slots if theirs else (t for t in _SLOT_NUMBERS if t in slots):
                references += f'<w:{kind}Reference w:type="{slot_type}" r:id="{slots[slot_type]}"/>'
            seen.setdefault(kind, set()).update(slots)
        return references

    def _slot_xml(self, name: str, kind: str, spec: Any) -> str | None:
        """One of the document's band slots as a finished part, or None when it asks
        for nothing (an empty `{blocks}` does): the `{blocks}` form, or the one-line
        form. PHP `slotXml()`."""
        if isinstance(spec, dict) and "blocks" in spec:
            blocks = _iter_list(spec["blocks"])
            return self._blocks_band_xml(name, kind, blocks) if blocks else None
        band = _band(spec)
        return self._band_xml(kind, band) if band is not None else None

    def _blocks_band_xml(self, name: str, kind: str, blocks: list[Any]) -> str:
        """A `{blocks}` header or footer, through the body's own block renderer, as a
        complete part.

        Rendered with the part's OWN relationships swapped in, so its images and links
        register in `word/_rels/{name}.xml.rels`. Media share the document's counter,
        so no media name or drawing id repeats in the package. PHP `blocksBandXml()`.
        """
        rels, counter, links = self._rels, self._rel_counter, self._link_ids
        self._rels, self._rel_counter, self._link_ids = {}, 0, {}
        self._in_band = True
        try:
            content = self._render_blocks(blocks)
        finally:
            self._band_rels[name] = self._rels
            self._in_band = False
            self._rels, self._rel_counter, self._link_ids = rels, counter, links
        # A block container must end in a paragraph, as a table cell must.
        if not content.endswith(("</w:p>", "<w:p/>")):
            content += "<w:p/>"
        tag = "w:hdr" if kind == "header" else "w:ftr"
        return (
            xml_declaration()
            + f'<{tag} xmlns:w="{NS_W}" xmlns:r="{NS_R}" xmlns:wp="{NS_WP}" xmlns:a="{NS_A}" xmlns:pic="{NS_PIC}">'
            + f'<w:sdt><w:sdtPr><w:tag w:val="{SDT_TAG_BAND}"/></w:sdtPr><w:sdtContent>'
            + content
            + f"</w:sdtContent></w:sdt></{tag}>"
        )

    def _band_xml(self, kind: str, band: dict[str, Any]) -> str:
        """One paragraph: left, TAB, centre, TAB, right (mirrors PHP DocxWriter::bandXml)."""
        r_pr = f'<w:rPr><w:color w:val="{band["color"]}"/><w:sz w:val="{_half_points(band["size"])}"/></w:rPr>'
        tag = "w:hdr" if kind == "header" else "w:ftr"
        return (
            xml_declaration()
            + f'<{tag} xmlns:w="{NS_W}" xmlns:r="{NS_R}">'
            + "<w:p><w:pPr><w:tabs>"
            + f'<w:tab w:val="center" w:pos="{self._content_width // 2}"/>'
            + f'<w:tab w:val="right" w:pos="{self._content_width}"/>'
            + '</w:tabs><w:spacing w:before="0" w:after="0"/></w:pPr>'
            + self._band_runs(band["left"], r_pr)
            + f"<w:r>{r_pr}<w:tab/></w:r>"
            + self._band_runs(band["center"], r_pr)
            + f"<w:r>{r_pr}<w:tab/></w:r>"
            + self._band_runs(band["right"], r_pr)
            + "</w:p>"
            + f"</{tag}>"
        )

    def _band_runs(self, text: str, r_pr: str) -> str:
        """Text with its field tokens (`Schema.FIELD_TOKEN`) as live fields:
        `{page}` PAGE, `{pages}` NUMPAGES, `{date:yyyy-MM-dd}` DATE with its
        picture, and the rest. Anything else is literal text. PHP `bandRuns()`.

        COMPLEX fields, every piece a run carrying the band's formatting (a
        `w:fldSimple` rendered its number in the paragraph's default size and
        colour in LibreOffice).
        """
        out: list[str] = []
        for piece in Schema.split_field_tokens(text):
            if isinstance(piece, dict):
                out.append(self._field_runs(piece, "<w:r>" + r_pr))
            else:
                out.append(f'<w:r>{r_pr}<w:t xml:space="preserve">{xml_text(piece)}</w:t></w:r>')
        return "".join(out)

    def _field_runs(self, field: dict[str, str], open_run: str, cached: str | None = None) -> str:
        """One field token as a complex field, every piece opened with
        `open_run`: begin, the instruction between single spaces, separate, the
        cached result, end. PHP `fieldRuns()`.

        The cached result is the value when the writer knows it and nothing when
        it does not -- never a guess, and never the clock, which would make the
        same document write different bytes: `1` for PAGE, NUMPAGES and SECTIONPAGES,
        the section's number for SECTION; the author and the title for AUTHOR and TITLE (empty
        without one); no result run at all for DATE, TIME and FILENAME. A body field run
        passes its own text as `cached`, and that is written instead.
        """
        name = field["name"]
        if cached is not None:
            result = cached
        elif name in ("page", "pages", "sectionpages"):
            result = "1"
        elif name == "section":
            result = self._field_section
        elif name == "author":
            result = self._field_author
        elif name == "title":
            result = self._field_title
        else:
            result = ""
        preserve = ' xml:space="preserve"' if result != php_trim(result) else ""
        return (
            open_run
            + '<w:fldChar w:fldCharType="begin"/></w:r>'
            + open_run
            + '<w:instrText xml:space="preserve"> '
            + xml_text(field["instruction"])
            + " </w:instrText></w:r>"
            + open_run
            + '<w:fldChar w:fldCharType="separate"/></w:r>'
            + (open_run + "<w:t" + preserve + ">" + xml_text(result) + "</w:t></w:r>" if result != "" else "")
            + open_run
            + '<w:fldChar w:fldCharType="end"/></w:r>'
        )

    def _build_settings(self) -> str:
        """The settings part, written only when something needs it (a page colour,
        even/odd headers, footnotes).

        CT_Settings is a sequence: displayBackgroundShape precedes
        evenAndOddHeaders, then updateFields, then footnotePr. The footnotePr names the
        two separator footnotes, as Word itself writes it. updateFields asks Word to
        update the fields when the file opens: what fills in a toc's page numbers.
        """
        return (
            xml_declaration()
            + f'<w:settings xmlns:w="{NS_W}">'
            + ("<w:displayBackgroundShape/>" if self._has_background else "")
            + ("<w:evenAndOddHeaders/>" if self._even_and_odd else "")
            + ('<w:updateFields w:val="true"/>' if self._toc_blocks else "")
            + (
                '<w:footnotePr><w:footnote w:id="-1"/><w:footnote w:id="0"/></w:footnotePr>'
                if self._footnotes
                else ""
            )
            + "</w:settings>"
        )

    # ─── Footnotes ───────────────────────────────────────────────────────

    #: The mark that opens a footnote's own text: Word's FootnoteReference-styled w:footnoteRef.
    FOOTNOTE_MARK = '<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteRef/></w:r>'

    def _render_footnote_run(self, run: dict[str, Any]) -> str:
        """A footnote run: its blocks rendered into the next footnote, and the reference run that marks it.

        Nothing in a header, a footer or another footnote, and nothing for a footnote
        with no blocks to render (validation refuses them all). The blocks render with the
        footnote part's OWN relationships swapped in, so a link or image in a
        footnote registers in word/_rels/footnotes.xml.rels. Media share the
        document's counter, so names and drawing ids stay unique across the
        package. Mirrors PHP `renderFootnoteRun()`.
        """
        note = run.get("footnote")
        blocks = _iter_list(note.get("blocks")) if isinstance(note, dict) else []
        if self._in_band or self._in_footnote or not blocks:
            return ""

        rels, counter, links = self._rels, self._rel_counter, self._link_ids
        self._rels, self._rel_counter, self._link_ids = self._footnote_rels, self._footnote_rel_counter, self._footnote_link_ids
        self._in_footnote = True
        try:
            content = self._render_blocks(blocks, "FootnoteText")
        finally:
            self._footnote_rels, self._footnote_rel_counter = self._rels, self._rel_counter
            self._rels, self._rel_counter, self._link_ids = rels, counter, links
            self._in_footnote = False
        if content == "":
            return ""

        # The mark opens the first paragraph, after its properties, followed by
        # the space Word puts between the number and the text. A footnote that
        # opens with a table or a quote gets a paragraph of its own for the
        # mark, and one that ends with a table a closing paragraph: a footnote
        # is a block container, and must end in a paragraph as a cell must.
        mark = self.FOOTNOTE_MARK + '<w:r><w:t xml:space="preserve"> </w:t></w:r>'
        if content.startswith("<w:p>"):
            at = len("<w:p>")
            if content[at : at + len("<w:pPr>")] == "<w:pPr>":
                at = _after_properties(content, at)
            content = content[:at] + mark + content[at:]
        else:
            content = '<w:p><w:pPr><w:pStyle w:val="FootnoteText"/></w:pPr>' + self.FOOTNOTE_MARK + "</w:p>" + content
        if not content.endswith("</w:p>"):
            content += '<w:p><w:pPr><w:pStyle w:val="FootnoteText"/></w:pPr></w:p>'

        footnote_id = len(self._footnotes) + 1
        self._footnotes[footnote_id] = content

        return (
            '<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr>'
            f'<w:footnoteReference w:id="{footnote_id}"/></w:r>'
        )

    def _build_footnotes(self) -> str:
        """word/footnotes.xml: the separator (-1) and continuation separator (0), then the document's, from 1.

        Word requires the two separators before any footnote of the document's
        own -- without them it reports the file as damaged.
        """

        def separator(kind: str, footnote_id: int, tag: str) -> str:
            return (
                f'<w:footnote w:type="{kind}" w:id="{footnote_id}">'
                '<w:p><w:pPr><w:spacing w:after="0" w:line="240" w:lineRule="auto"/></w:pPr>'
                f"<w:r><w:{tag}/></w:r></w:p>"
                "</w:footnote>"
            )

        xml = [
            xml_declaration()
            + "<w:footnotes"
            + f' xmlns:w="{NS_W}"'
            + f' xmlns:r="{NS_R}"'
            + f' xmlns:wp="{NS_WP}"'
            + f' xmlns:a="{NS_A}"'
            + f' xmlns:pic="{NS_PIC}">'
            + separator("separator", -1, "separator")
            + separator("continuationSeparator", 0, "continuationSeparator")
        ]
        for footnote_id, content in self._footnotes.items():
            xml.append(f'<w:footnote w:id="{footnote_id}">{content}</w:footnote>')
        return "".join(xml) + "</w:footnotes>"

    # ─── Blocks ──────────────────────────────────────────────────────────

    def _render_blocks(self, blocks: Any, paragraph_style: str | None = None) -> str:
        xml: list[str] = []
        prev_was_table = False
        for block in _iter_list(blocks):
            if not isinstance(block, dict):
                continue
            block_type = block.get("type")
            if self._in_band and block_type in Schema.BAND_REFUSED_TYPES:
                continue  # validation refuses these in a band; unvalidated, they are nothing
            if self._in_footnote and block_type in Schema.FOOTNOTE_REFUSED_TYPES:
                continue  # likewise in a footnote
            # OOXML MERGES adjacent tables -- without this pad two tables become
            # one in Word, which is data loss, not styling. Both readers
            # recognise and drop content-free paragraphs.
            if block_type == "table" and prev_was_table:
                xml.append("<w:p/>")
            if block_type == "heading":
                xml.append(self._render_heading(block))
            elif block_type == "paragraph":
                xml.append(self._render_paragraph(block, paragraph_style))
            elif block_type == "list":
                xml.append(self._render_list(block))
            elif block_type == "table":
                xml.append(self._render_table(block))
            elif block_type == "code":
                xml.append(self._render_code(block))
            elif block_type == "quote":
                xml.append(self._render_quote(block))
            elif block_type == "image":
                xml.append(self._render_image(block))
            elif block_type == "chart":
                xml.append(self._render_chart(block))
            elif block_type == "shape":
                xml.append(self._render_shape(block))
            elif block_type == "pageBreak":
                xml.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
            elif block_type == "columnBreak":
                xml.append('<w:p><w:r><w:br w:type="column"/></w:r></w:p>')
            elif block_type == "toc":
                # Raw markup no escaped text can contain, replaced once the body is done.
                xml.append(f'<lastword:toc n="{len(self._toc_blocks)}"/>')
                self._toc_blocks.append(_toc_levels_of(block))
            elif block_type == "hr":
                xml.append(
                    "<w:p><w:pPr><w:pBdr>"
                    '<w:bottom w:val="single" w:sz="6" w:space="1" w:color="auto"/>'
                    "</w:pBdr></w:pPr></w:p>"
                )
            prev_was_table = block_type == "table"
        return "".join(xml)

    def _render_heading(self, block: dict[str, Any]) -> str:
        raw = _nn(block.get("level"), 1)
        level = max(1, min(6, php_int(raw) if is_numeric(raw) else 1))
        block = self._styled_over(block, f"heading{level}")
        # A heading is a paragraph and takes the same properties. Without that,
        # a section label that needed spacing or alignment had to be a bold
        # paragraph impersonating a heading -- and so appeared in no navigation
        # pane and no table of contents.
        runs = self._render_runs(block.get("runs") or [])
        text = php_trim(_plain_run_text(block.get("runs")))
        in_story = self._in_band or self._in_footnote or self._in_text_box
        if level <= self._toc_levels and text != "" and not in_story:
            name = f"_Toc{len(self._toc_headings) + 1}"
            self._toc_headings.append((level, text, name))
            runs = self._bookmarked(name, runs)
        return "<w:p>" + self._p_pr_xml(block, f"Heading{level}") + runs + "</w:p>"

    def _bookmarked(self, name: str, xml: str) -> str:
        self._bookmark_id += 1
        return (
            f'<w:bookmarkStart w:id="{self._bookmark_id}" w:name="{xml_attr(name)}"/>'
            f'{xml}<w:bookmarkEnd w:id="{self._bookmark_id}"/>'
        )

    def _toc_xml(self, levels: int) -> str:
        """A table of contents: one `TOC \\o "1-n" \\h \\z \\u` field, its instruction built
        from the validated level alone. Its cached result is one paragraph per listed
        heading, each a link to the heading's `_Toc` bookmark and indented by level; there
        are no page numbers, because the writer does not paginate. `w:dirty` and the
        settings' `w:updateFields` have Word rebuild it when the file opens.
        PHP `tocXml()`."""
        begin = (
            '<w:r><w:fldChar w:fldCharType="begin" w:dirty="true"/></w:r>'
            f'<w:r><w:instrText xml:space="preserve"> TOC \\o "1-{levels}" \\h \\z \\u </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        )
        end = '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
        entries = [entry for entry in self._toc_headings if entry[0] <= levels]
        if not entries:
            return "<w:p>" + begin + end + "</w:p>"
        xml: list[str] = []
        for i, (level, text, name) in enumerate(entries):
            indent = (level - 1) * 240
            xml.append(
                '<w:p><w:pPr><w:spacing w:after="60"/>'
                + (f'<w:ind w:left="{indent}"/>' if indent > 0 else "")
                + "</w:pPr>"
                + (begin if i == 0 else "")
                + f'<w:hyperlink w:anchor="{name}" w:history="1"><w:r><w:t xml:space="preserve">{xml_text(text)}</w:t></w:r></w:hyperlink>'
                + (end if i == len(entries) - 1 else "")
                + "</w:p>"
            )
        return "".join(xml)

    def _render_paragraph(self, block: dict[str, Any], style_override: str | None = None) -> str:
        block = self._styled_over(block, {"Quote": "quote", "FootnoteText": "footnote"}.get(style_override or "", "paragraph"))
        return (
            "<w:p>"
            + self._p_pr_xml(block, style_override)
            + self._render_runs(block.get("runs") or [])
            + "</w:p>"
        )

    def _render_list(self, block: dict[str, Any]) -> str:
        ordered = php_truthy(block.get("ordered"))
        # Bullets share numbering instance 1; every ordered list gets a fresh
        # instance so its numbering restarts at 1.
        if ordered:
            num_id = 2 + self._ordered_list_count
            self._ordered_list_count += 1
        else:
            num_id = 1
        return self._render_list_items(block.get("items") or [], num_id, 0)

    def _render_list_items(self, items: Any, num_id: int, ilvl: int) -> str:
        xml: list[str] = []
        lvl = min(ilvl, 5)
        for item in _iter_list(items):
            if not isinstance(item, dict):
                continue
            item = self._styled_over(item, "list")
            xml.append(
                "<w:p><w:pPr>"
                + _p_pr_inner(item, "ListParagraph", f'<w:numPr><w:ilvl w:val="{lvl}"/><w:numId w:val="{num_id}"/></w:numPr>')
                + self._mark_revision_xml(item)
                + "</w:pPr>"
                + self._render_runs(item.get("runs") or [])
                + "</w:p>"
            )
            children = item.get("children")
            if php_truthy(children) and isinstance(children, list):
                xml.append(self._render_list_items(children, num_id, ilvl + 1))
        return "".join(xml)

    def _render_table(self, block: dict[str, Any]) -> str:
        rows = [row for row in _iter_list(block.get("rows")) if isinstance(row, dict)]
        if not rows:
            return ""

        laid, col_count = _layout_rows(rows)

        # A table narrower than the text column narrows its grid too: emitting
        # w:tblW pct while leaving the grid at full width hands Word two
        # contradictory answers.
        table_width = self._content_width
        tbl_w = '<w:tblW w:w="0" w:type="auto"/>'
        raw_width = block.get("width")
        if is_numeric(raw_width) and php_float(raw_width) > 0:
            pct = min(100.0, php_float(raw_width))
            table_width = php_int_round(self._content_width * (pct / 100))
            tbl_w = f'<w:tblW w:w="{php_int_round(pct * 50)}" w:type="pct"/>'

        weights: list[float] | None = None
        raw_widths = block.get("widths")
        if isinstance(raw_widths, list) and len(raw_widths) == col_count:
            weights = [php_float(w) if is_numeric(w) else 0.0 for w in raw_widths]
        grid = split_columns(table_width, col_count, weights)

        tbl_pr = tbl_w
        align = block.get("align")
        if isinstance(align, str) and align in ("center", "right"):
            tbl_pr += f'<w:jc w:val="{align}"/>'
        borders = block.get("borders")
        if not isinstance(borders, dict):
            borders = dict.fromkeys(TABLE_EDGES, DEFAULT_BORDER)
        tbl_pr += _borders_xml("tblBorders", borders, TABLE_EDGES)
        if weights is not None:
            # Without w:tblLayout fixed, Word re-fits columns to their content
            # and the requested proportions are advisory.
            tbl_pr += '<w:tblLayout w:type="fixed"/>'
        padding = block.get("cellPadding")
        tbl_pr += _margins_xml(
            "tblCellMar", padding if isinstance(padding, dict) else DEFAULT_CELL_MARGINS_PT
        )

        xml = [f"<w:tbl><w:tblPr>{tbl_pr}</w:tblPr><w:tblGrid>"]
        xml.append("".join(f'<w:gridCol w:w="{w}"/>' for w in grid))
        xml.append("</w:tblGrid>")

        for r, line in enumerate(laid):
            is_header = php_truthy(rows[r].get("header"))
            xml.append("<w:tr>")
            if is_header:
                xml.append("<w:trPr><w:tblHeader/></w:trPr>")
            col = 0
            for slot in line:
                span = slot["span"]
                width = sum(grid[i] for i in range(col, min(col + span, len(grid))))
                col += span
                xml.append("<w:tc>" + self._tc_pr_xml(slot, width, is_header) + "</w:tc>")
            xml.append("</w:tr>")
        return "".join(xml) + "</w:tbl>"

    def _tc_pr_xml(self, slot: dict[str, Any], width: int, is_header: bool) -> str:
        """Cell properties, in CT_TcPr order.

        tcW, gridSpan, vMerge, tcBorders, shd, tcMar, vAlign -- followed by the
        cell's content, which every cell must end with a w:p of.
        """
        cell = slot["cell"]
        span = slot["span"]
        continuation = slot["vMerge"] == "continue"

        tc_pr = f'<w:tcW w:w="{width}" w:type="dxa"/>'
        if span > 1:
            tc_pr += f'<w:gridSpan w:val="{span}"/>'
        if slot["vMerge"] == "restart":
            tc_pr += '<w:vMerge w:val="restart"/>'
        elif continuation:
            tc_pr += "<w:vMerge/>"

        if not continuation:
            tc_pr += _borders_xml("tcBorders", cell.get("borders"), BOX_EDGES)

        shading = slot.get("shading")
        if shading is None and is_header and not continuation:
            shading = "#" + HEADER_FILL
        tc_pr += _shading_xml(shading)

        if not continuation:
            tc_pr += _margins_xml("tcMar", cell.get("padding"))
            valign = cell.get("valign")
            if isinstance(valign, str) and valign in ("top", "center", "bottom"):
                tc_pr += f'<w:vAlign w:val="{valign}"/>'

        content = self._render_cell_blocks(cell.get("blocks") or [], is_header and not continuation)
        return f"<w:tcPr>{tc_pr}</w:tcPr>{content}"

    def _render_cell_blocks(self, blocks: Any, force_bold: bool) -> str:
        """Render cell content; every cell must end with a w:p per OOXML.

        Header cells force bold into every run's rPr (except one that says
        `bold: False`) rather than leaving it to the style -- bold that lives only in a style does not survive a
        read-back into the model.
        """
        block_list = list(_iter_list(blocks))
        if force_bold:
            bolded = []
            for block in block_list:
                if isinstance(block, dict) and block.get("type") in ("paragraph", "heading"):
                    block = {
                        **block,
                        "runs": [
                            {**run, "bold": True} if isinstance(run, dict) and run.get("bold") is not False else run
                            for run in _iter_list(block.get("runs"))
                        ],
                    }
                bolded.append(block)
            block_list = bolded

        xml = self._render_blocks(block_list)
        if xml == "" or not xml.endswith("</w:p>"):
            xml += "<w:p/>"
        return xml

    def _render_code(self, block: dict[str, Any]) -> str:
        lines = php_str(block.get("text", "")).replace("\r\n", "\n").split("\n")
        language = block.get("language")

        # The model's `language` has no native WordprocessingML slot; carry it in
        # the w:sdt content control's tag -- the canonical cross-language slot
        # (survives Word edits; identical in both mirrors). The pre-0.2.0
        # `LastWordCode_{lang}` bookmark is still READ for back-compat but no
        # longer written.
        tag = (
            f"{SDT_TAG_CODE}:{language}"
            if isinstance(language, str) and language != ""
            else SDT_TAG_CODE
        )

        # Onto a template with a code style of its own, `styles` are said here.
        asked = self._over_template("codeBlock")
        r_pr = "<w:rPr>" + self._r_pr_inner({"size": asked["size"]}) + "</w:rPr>" if "size" in asked else ""
        apart = asked.get("spaceBefore", 0) > 0 or asked.get("spaceAfter", 0) > 0
        p_pr = _p_pr_inner(asked, "CodeBlock") + ("<w:contextualSpacing/>" if apart else "")

        body: list[str] = []
        for line in lines:
            run = (
                ""
                if line == ""
                else f"<w:r>{r_pr}" + '<w:t xml:space="preserve">' + xml_text(line) + "</w:t></w:r>"
            )
            body.append(f"<w:p><w:pPr>{p_pr}</w:pPr>{run}</w:p>")

        return (
            '<w:sdt><w:sdtPr><w:alias w:val="Code"/><w:tag w:val="'
            + xml_attr(tag)
            + '"/></w:sdtPr>'
            + "<w:sdtContent>" + "".join(body) + "</w:sdtContent></w:sdt>"
        )

    def _render_quote(self, block: dict[str, Any]) -> str:
        body = self._render_blocks(block.get("blocks") or [], "Quote")
        return (
            '<w:sdt><w:sdtPr><w:alias w:val="Quote"/><w:tag w:val="'
            + SDT_TAG_QUOTE
            + '"/></w:sdtPr>'
            + "<w:sdtContent>"
            + ("<w:p/>" if body == "" else body)
            + "</w:sdtContent></w:sdt>"
        )

    def _stored_image(self, src: str) -> str | None:
        """A picture's media part, named as a relationship target, or None for an unusable
        `src`. Each distinct picture is decoded, measured, held and written once, under the
        number of the first drawing that shows it."""
        media = self._media_of.get(src)
        if media is None:
            parsed = self._parse_data_url(src)
            if parsed is None:
                return None
            ext, raw = parsed
            digest = (ext, hashlib.sha256(raw).digest())
            media = self._media_by_digest.setdefault(digest, f"media/image{self._image_counter + 1}.{ext}")
            if media not in self._media_size:
                self._media_files["word/" + media] = raw
                self._media_size[media] = image_size.sniff(raw)
            self._media_of[src] = media
        return media

    def _render_image(self, block: dict[str, Any]) -> str:
        src = php_str(block.get("src", ""))
        parsed = self._stored_image(src)
        if parsed is None:
            # RULING PENDING: documents.md §1.2 rules for the Node behaviour --
            # THROW on an unusable src, because degrading silently produces a
            # document that looks fine and is wrong. The shipped PHP engine
            # degrades to the alt text and this port follows it. Note this path
            # is unreachable through the Agent façade: the validator rejects a
            # non-data-URL src first.
            alt = php_str(_nn(block.get("alt"), "image"))
            return (
                '<w:p><w:r><w:t xml:space="preserve">'
                + xml_text(f"[image: {alt}]")
                + "</w:t></w:r></w:p>"
            )
        self._image_counter += 1
        n = self._image_counter
        media = parsed

        self._rel_counter += 1
        rid = f"rId{self._rel_counter}"
        self._rels[rid] = {"type": "image", "target": media}

        cx, cy = self._compute_extents(block, self._media_size[media])

        alt = php_str(block.get("alt", ""))
        descr = f' descr="{xml_attr(alt)}"' if alt != "" else ""
        name = f"Picture {n}"

        return (
            "<w:p><w:r><w:drawing>"
            '<wp:inline distT="0" distB="0" distL="0" distR="0">'
            f'<wp:extent cx="{cx}" cy="{cy}"/>'
            '<wp:effectExtent l="0" t="0" r="0" b="0"/>'
            f'<wp:docPr id="{self._drawing_id_offset + n}" name="{name}"{descr}/>'
            "<wp:cNvGraphicFramePr>"
            '<a:graphicFrameLocks noChangeAspect="1"/>'
            "</wp:cNvGraphicFramePr>"
            f'<a:graphic><a:graphicData uri="{NS_PIC}">'
            "<pic:pic>"
            f'<pic:nvPicPr><pic:cNvPr id="{n}" name="{name}"{descr}/>'
            "<pic:cNvPicPr/></pic:nvPicPr>"
            f'<pic:blipFill><a:blip r:embed="{rid}"/>'
            "<a:stretch><a:fillRect/></a:stretch></pic:blipFill>"
            f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'
            "</pic:pic>"
            "</a:graphicData></a:graphic>"
            "</wp:inline>"
            "</w:drawing></w:r></w:p>"
        )

    def _render_chart(self, block: dict[str, Any]) -> str:
        """A native chart, inline, in its own paragraph. Mirrors PHP `renderChart()`.

        An option nothing can be drawn from (validation stops those before here)
        degrades to its title as text rather than vanishing.
        """
        option = block.get("option")
        spec = chart_model.spec(option)
        if spec is None:
            label = chart_model.title(option.get("title") if isinstance(option, dict) else None)
            text = "[chart" + (f": {label}" if label != "" else "") + "]"
            return '<w:p><w:r><w:t xml:space="preserve">' + xml_text(text) + "</w:t></w:r></w:p>"
        number_format = block.get("numberFormat")
        if not isinstance(number_format, str) or number_format == "":
            number_format = None

        n = len(self._charts) + 1
        self._charts.append(
            {
                "xml": chart_part.chart_xml(spec, number_format),
                "rels": chart_part.rels_xml(n),
                "workbook": chart_part.workbook_parts(spec, number_format),
            }
        )
        self._rel_counter += 1
        rid = f"rId{self._rel_counter}"
        self._rels[rid] = {"type": "chart", "target": f"charts/chart{n}.xml"}

        cx, cy = self._chart_extents(block)
        alt = block.get("alt")
        descr = f' descr="{xml_attr(alt)}"' if isinstance(alt, str) and alt != "" else ""

        return (
            "<w:p><w:r><w:drawing>"
            '<wp:inline distT="0" distB="0" distL="0" distR="0">'
            f'<wp:extent cx="{cx}" cy="{cy}"/>'
            '<wp:effectExtent l="0" t="0" r="0" b="0"/>'
            f'<wp:docPr id="{self._drawing_id_offset + CHART_DOCPR_BASE + n}" name="Chart {n}"{descr}/>'
            "<wp:cNvGraphicFramePr/>"
            f'<a:graphic><a:graphicData uri="{NS_C}">'
            f'<c:chart xmlns:c="{NS_C}" r:id="{rid}"/>'
            "</a:graphicData></a:graphic>"
            "</wp:inline>"
            "</w:drawing></w:r></w:p>"
        )

    def _render_shape(self, block: dict[str, Any]) -> str:
        """A shape or text box, in its own paragraph: inline, or floating from that
        paragraph when it has an anchor. A text box's blocks are laid out against the box's
        inner width. Validation keeps a shape out of a header, a footer, a footnote and
        another text box; unvalidated, one in a text box is written as its text."""
        if self._in_text_box:
            return self._render_blocks(shapes.flatten(block))
        self._shape_counter += 1
        n = self._shape_counter
        content = None
        if isinstance(block.get("blocks"), list) or block.get("blocks") == {}:
            width, self._content_width = self._content_width, shape_xml.inner_twips(block)
            self._in_text_box = True
            try:
                content = self._render_blocks(block["blocks"])
            finally:
                self._in_text_box = False
                self._content_width = width
            # CT_TxbxContent needs a block, and Word wants a paragraph last, as in a cell.
            if not content.endswith("</w:p>"):
                content += "<w:p/>"
        return "<w:p><w:r>" + shape_xml.drawing(block, content, self._drawing_id_offset + SHAPE_DOCPR_BASE + n, n) + "</w:r></w:p>"

    def _chart_extents(self, block: dict[str, Any]) -> tuple[int, int]:
        """A chart's extents in EMU. Mirrors PHP `chartExtents()`.

        Width: widthPx, else `width` percent of the text column, else the whole
        column -- never wider than the column. Height: heightPx (scaled with the
        width when the width was capped), else DEFAULT_ASPECT of the width.
        """

        def number(value: Any) -> float | None:
            return float(value) if Schema.is_finite_number(value) else None

        col = self._content_width * EMU_PER_TWIP
        width_px = number(block.get("widthPx"))
        height_px = number(block.get("heightPx"))
        percent = number(block.get("width"))

        cx = col
        if width_px is not None and width_px > 0:
            cx = php_int_round(width_px * EMU_PER_PX)
        elif percent is not None and percent > 0:
            cx = php_int_round(col * min(100.0, percent) / 100)
        cy = php_int_round(height_px * EMU_PER_PX) if height_px is not None and height_px > 0 else None

        if cx > col:
            if cy is not None:
                cy = php_int_round(cy * col / cx)
            cx = col
        cx = max(1, cx)
        return cx, max(1, cy if cy is not None else php_int_round(cx * chart_model.DEFAULT_ASPECT))

    @staticmethod
    def _parse_data_url(src: str) -> tuple[str, bytes] | None:
        match = _DATA_URL_RE.match(src)
        if match is None:
            return None
        raw = php_base64_decode(match.group(2))
        if not raw:
            return None
        ext = "png" if match.group(1) == "png" else "jpeg"
        return ext, raw

    @staticmethod
    def _compute_extents(block: dict[str, Any], sniffed: dict[str, int] | None) -> tuple[int, int]:
        """Drawing extents in EMU, `sniffed` being the picture's own size.

        Explicit widthPx/heightPx wins; a one-sided value keeps the sniffed
        aspect; otherwise the intrinsic pixel dimensions. Width capped at 6.5in.
        """
        w = php_float(block["widthPx"]) if is_numeric(block.get("widthPx")) else None
        h = php_float(block["heightPx"]) if is_numeric(block.get("heightPx")) else None

        aspect = (
            sniffed["height"] / sniffed["width"]
            if sniffed is not None and sniffed["width"] > 0
            else (2 / 3)
        )

        width: float
        height: float
        if w is None and h is None:
            width = float(sniffed["width"]) if sniffed is not None else 300.0
            height = float(sniffed["height"]) if sniffed is not None else 200.0
        elif w is None:
            height = h  # type: ignore[assignment]  # exactly one of the two is None here
            width = height / aspect if aspect > 0 else height
        elif h is None:
            width = w
            height = width * aspect
        else:
            width, height = w, h

        cx = php_int_round(max(1.0, width) * EMU_PER_PX)
        cy = php_int_round(max(1.0, height) * EMU_PER_PX)

        if cx > MAX_IMAGE_WIDTH_EMU:
            cy = php_int_round(cy * MAX_IMAGE_WIDTH_EMU / cx)
            cx = MAX_IMAGE_WIDTH_EMU

        return cx, max(1, cy)

    # ─── Runs ────────────────────────────────────────────────────────────

    def _render_runs(self, runs: Any, marked: bool = False) -> str:
        """Runs as XML. `marked`: the comments' range markers are already placed."""
        xml: list[str] = []
        run_list = [run for run in _iter_list(runs) if isinstance(run, dict)]
        if not marked and not self._in_band and not self._in_footnote:
            run_list = self._comments.marks(run_list)  # range markers, body only
        if not self._in_band and any(isinstance(run.get("revision"), dict) for run in run_list):
            return self._render_revised_runs(run_list)
        for run in run_list:
            if comments_part.RAW in run:
                xml.append(run[comments_part.RAW])
                continue
            if "footnote" in run:
                # The mark only: a footnote run carries no text, so no link
                # either. Unvalidated text typed on the mark is written before
                # it rather than lost, which is what repair does.
                if isinstance(run.get("text"), str) and run["text"] != "":
                    # Its comments' markers are already placed.
                    plain = {k: v for k, v in run.items() if k not in ("footnote", "comments")}
                    xml.append(self._render_runs([plain]))
                xml.append(self._render_footnote_run(run))
                continue
            xml.append(self._render_one_run(run, _link_of(run), False))
        return "".join(xml)

    def _render_one_run(self, run: dict[str, Any], link: str | None, deleted: bool) -> str:
        """One run with no revision element around it: a comment's marker, a footnote mark,
        or a run with its bookmark, in a hyperlink when `link` names one."""
        if comments_part.RAW in run:
            return run[comments_part.RAW]
        if "footnote" in run:
            return self._render_footnote_run(run)
        xml = self._linked(link, self._render_run(run, deleted))
        # A bookmark spans its run, link and all; an empty run makes it a point.
        # Body only: validation refuses one in a header, a footer or a footnote.
        name = run.get("bookmark")
        if Schema.is_bookmark_name(name) and not self._in_band and not self._in_footnote:
            xml = self._bookmarked(name, xml)
        return xml

    def _linked(self, link: str | None, xml: str) -> str:
        """A hyperlink around `xml`: an anchor for an internal link (`#name`), a relationship
        for any other."""
        if link is None:
            return xml
        if link.startswith("#") and Schema.is_bookmark_name(link[1:]):
            # Validation has checked the bookmark exists.
            anchor = self._bookmark_names.get(link[1:].lower(), link[1:])
            return f'<w:hyperlink w:anchor="{xml_attr(anchor)}" w:history="1">{xml}</w:hyperlink>'
        # One relationship for each target in a part, numbered at its first use there.
        if link not in self._link_ids:
            self._rel_counter += 1
            self._link_ids[link] = f"rId{self._rel_counter}"
            self._rels[self._link_ids[link]] = {"type": "hyperlink", "target": link}
        return f'<w:hyperlink r:id="{self._link_ids[link]}">{xml}</w:hyperlink>'

    # ─── Tracked changes ─────────────────────────────────────────────────
    #
    # A run's `revision` becomes the element Word wraps it in: w:ins and w:moveTo
    # outermost, a w:del or w:moveFrom inside them (a deletion inside an insertion), a
    # hyperlink outside both. Runs sharing an id are one element; a move's runs, in each
    # direction, sit inside one range. The model's ids only group runs: every w:id is
    # numbered from 1 in the order written, so the bytes never depend on the ids chosen.

    def _start_revisions(self, doc: dict[str, Any]) -> None:
        self._revision_id = 0
        self._move_ranges = {}

        def count(run: dict[str, Any], path: str, where: str, *_: Any) -> dict[str, Any]:
            rev = run.get("revision")
            for kind in ("moveFrom", "moveTo"):
                entry = rev.get(kind) if isinstance(rev, dict) else None
                key = _move_key(kind, entry) if isinstance(entry, dict) else None
                if where == "body" and key is not None:
                    self._move_ranges.setdefault(key, {"total": 0, "seen": 0, "id": 0})["total"] += 1
            return run

        revisions.map_doc(doc, None, count)

    def _revision_attrs(self, entry: dict[str, Any]) -> str:
        """The next id, the author, and a date only when the model has one."""
        self._revision_id += 1
        attrs = f' w:id="{self._revision_id}" w:author="{xml_attr(php_str(_nn(entry.get("author"), "")))}"'
        if isinstance(entry.get("date"), str) and entry["date"] != "":
            attrs += f' w:date="{xml_attr(entry["date"])}"'
        return attrs

    def _render_revised_runs(self, runs: list[dict[str, Any]]) -> str:
        """Runs, some carrying a revision, grouped into the elements Word wraps them in. A
        comment's range markers are transparent: inside one revision they stay inside it,
        so a comment on part of an insertion does not split the insertion in two."""
        xml: list[str] = []
        i = 0
        while i < len(runs):
            run = runs[i]
            rev = _revision_of(run)
            kind, outer = rev.outer
            if comments_part.RAW in run or kind is None or outer is None:
                # No revision element: a formatting change only, or nothing at all.
                revised = isinstance(run.get("revision"), dict)
                xml.append(self._render_one_run(run, _link_of(run), False) if revised else self._render_runs([run], True))
                i += 1
                continue
            link = _link_of(run)
            arrives = rev.arrival is not None

            def continues(
                other: dict[str, Any], kind: str = kind, outer: dict[str, Any] = outer, link: str | None = link, arrives: bool = arrives
            ) -> bool:
                theirs = _revision_of(other)
                other_kind, entry = theirs.outer
                return (
                    (theirs.arrival is not None) == arrives
                    and other_kind == kind
                    and entry is not None
                    and entry.get("id") == outer.get("id")
                    and _link_of(other) == link
                )

            end = max(i + 1, _span(runs, i, continues))
            group = runs[i:end]
            i = end

            start = self._move_range_start(kind, outer)
            tag = _REVISION_TAGS[kind]
            body = f"<w:{tag}{self._revision_attrs(outer)}>"
            body += self._departures(group) if arrives else "".join(self._render_one_run(g, None, True) for g in group)
            body += f"</w:{tag}>"
            written = sum(1 for g in group if comments_part.RAW not in g)
            xml.append(start + self._linked(link, body) + self._move_range_end(kind, outer, written))
        return "".join(xml)

    def _departures(self, group: list[dict[str, Any]]) -> str:
        """The runs of one insertion (or moved-here passage), its deleted ones in their own elements."""
        xml: list[str] = []
        k = 0
        while k < len(group):
            rev = _revision_of(group[k])
            kind, entry = rev.departure_kind, rev.departure
            if kind is None or entry is None or comments_part.RAW in group[k]:
                xml.append(self._render_one_run(group[k], None, False))
                k += 1
                continue

            def same(other: dict[str, Any], kind: str = kind, entry: dict[str, Any] = entry) -> bool:
                theirs = _revision_of(other)
                return theirs.departure is not None and theirs.departure_kind == kind and theirs.departure.get("id") == entry.get("id")

            stop = max(k + 1, _span(group, k, same))
            tag = _REVISION_TAGS[kind]
            xml.append(f"<w:{tag}{self._revision_attrs(entry)}>")
            xml.append("".join(self._render_one_run(run, None, True) for run in group[k:stop]))
            xml.append(f"</w:{tag}>")
            k = stop
        return "".join(xml)

    def _move_range_start(self, kind: str, entry: dict[str, Any]) -> str:
        key = _move_key(kind, entry)
        moved = self._move_ranges.get(key) if key is not None and not self._in_footnote else None
        if moved is None or moved["seen"] > 0:
            return ""
        attrs = self._revision_attrs(entry)
        moved["id"] = self._revision_id
        return f'<w:{kind}RangeStart{attrs} w:name="{xml_attr(entry["name"])}"/>'

    def _move_range_end(self, kind: str, entry: dict[str, Any], runs: int) -> str:
        key = _move_key(kind, entry)
        moved = self._move_ranges.get(key) if key is not None and not self._in_footnote else None
        if moved is None:
            return ""
        moved["seen"] += runs
        return f'<w:{kind}RangeEnd w:id="{moved["id"]}"/>' if moved["seen"] >= moved["total"] else ""

    def _p_pr_xml(self, block: dict[str, Any], style: str | None = None) -> str:
        """A paragraph's pPr with its tracked changes: the mark's insertion or deletion in
        the mark's rPr, then a w:pPrChange holding the properties it had before, with the
        style unchanged."""
        inner = _p_pr_inner(block, style)
        rev = block.get("revision")
        if not self._in_band and isinstance(rev, dict):
            inner += self._mark_revision_xml(block)
            if isinstance(rev.get("format"), dict):
                before = rev["format"].get("from")
                before = before if isinstance(before, dict) else {}
                old = _p_pr_inner({k: v for k, v in before.items() if k in revisions.PARAGRAPH_FORMAT_KEYS}, style)
                attrs = self._revision_attrs(rev["format"])
                inner += f"<w:pPrChange{attrs}>" + (f"<w:pPr>{old}</w:pPr>" if old != "" else "<w:pPr/>") + "</w:pPrChange>"
        return "" if inner == "" else f"<w:pPr>{inner}</w:pPr>"

    def _mark_revision_xml(self, owner: dict[str, Any]) -> str:
        """The paragraph mark's rPr when its insertion or deletion is tracked, else ""."""
        rev = owner.get("revision")
        if self._in_band or not isinstance(rev, dict):
            return ""
        mark = "".join(
            f"<w:{_REVISION_TAGS[kind]}{self._revision_attrs(rev[kind])}/>"
            for kind in ("insert", "delete")
            if isinstance(rev.get(kind), dict)
        )
        return "" if mark == "" else f"<w:rPr>{mark}</w:rPr>"

    def _render_run(self, run: dict[str, Any], deleted: bool = False) -> str:
        """`deleted`: inside a w:del or w:moveFrom, where the text is w:delText."""
        r_pr = self._r_pr_inner(run)
        rev = run.get("revision")
        change = rev.get("format") if isinstance(rev, dict) and not self._in_band else None
        if isinstance(change, dict):
            # A tracked formatting change: the properties the run had before, last in its rPr.
            before = change.get("from")
            old = {k: v for k, v in before.items() if k in revisions.RUN_FORMAT_KEYS} if isinstance(before, dict) else {}
            if run.get("link") is not None:
                old["link"] = run["link"]  # the link's own style is not part of the change
            old_pr = self._r_pr_inner(old)
            attrs = self._revision_attrs(change)
            r_pr += f"<w:rPrChange{attrs}>" + (f"<w:rPr>{old_pr}</w:rPr>" if old_pr != "" else "<w:rPr/>") + "</w:rPrChange>"
        text = php_str(run.get("text", ""))
        open_run = "<w:r>" + (f"<w:rPr>{r_pr}</w:rPr>" if r_pr != "" else "")
        if deleted:
            return open_run + _run_body(text, "delText") + "</w:r>"

        # A run's `field`: one allow-listed token as a live field, its text the cached
        # result. Only a token reaches here, so the instruction is always one of ours.
        if Schema.is_field_token(run.get("field")):
            (token,) = Schema.split_field_tokens(run["field"])
            if isinstance(token, dict):
                return self._field_runs(token, open_run, text if text != "" else None)

        # In a `{blocks}` band the field tokens are live fields, as in a band's slots,
        # every piece in this run's formatting. In the body they are literal text.
        if self._in_band and Schema.FIELD_TOKEN.search(text) is not None:
            return "".join(
                self._field_runs(piece, open_run) if isinstance(piece, dict) else open_run + _run_body(piece) + "</w:r>"
                for piece in Schema.split_field_tokens(text)
            )
        return open_run + _run_body(text) + "</w:r>"

    @staticmethod
    def _r_pr_inner(run: dict[str, Any]) -> str:
        """A run's rPr children, without the wrapper: "" for a plain run."""
        # rPr children in CT_RPr schema order -- it is an xsd:sequence, so this
        # is the schema's order and not a preference:
        # rStyle, rFonts, b, i, smallCaps, strike, color, spacing, sz, szCs, u, shd
        r_pr = ""
        font = run.get("font") if isinstance(run.get("font"), str) and run.get("font") != "" else None
        if php_truthy(run.get("code")):
            # `code` wins over an explicit font: it is the more specific request.
            r_pr += '<w:rStyle w:val="InlineCode"/>'
            font = "Consolas"
        elif isinstance(run.get("link"), str) and run["link"] != "":
            r_pr += '<w:rStyle w:val="Hyperlink"/>'
        if font is not None:
            # Three attributes, not one: with only w:ascii, Word picks its own
            # face for anything it classes as high-ANSI or complex-script and
            # one run renders in two fonts.
            f = xml_attr(font)
            r_pr += f'<w:rFonts w:ascii="{f}" w:hAnsi="{f}" w:cs="{f}"/>'
        # `False` is written out: the style of the paragraph or the run may turn it on (a
        # heading's bold, a quote's italic, a link's underline).
        if php_truthy(run.get("bold")):
            r_pr += "<w:b/>"
        elif run.get("bold") is False:
            r_pr += '<w:b w:val="0"/>'
        if php_truthy(run.get("italic")):
            r_pr += "<w:i/>"
        elif run.get("italic") is False:
            r_pr += '<w:i w:val="0"/>'
        if php_truthy(run.get("smallCaps")):
            r_pr += "<w:smallCaps/>"
        if php_truthy(run.get("strike")):
            r_pr += "<w:strike/>"
        color = _hex(run.get("color"))
        if color is not None:
            r_pr += f'<w:color w:val="{color}"/>'
        # Tracking of zero is already the default, so it is absent rather than
        # w:val="0" -- otherwise every untracked run would differ from the same
        # run written before this feature existed. Negative is legal, and is
        # how a large display size gets tightened.
        tracking = run.get("letterSpacing")
        if is_numeric(tracking) and php_float(tracking) != 0.0:
            r_pr += f'<w:spacing w:val="{_twips(tracking)}"/>'
        size = _half_points(run.get("size"))
        if size is not None:
            # szCs is not decoration: omit it and a complex-script run silently
            # keeps the default size.
            r_pr += f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>'
        if php_truthy(run.get("underline")):
            r_pr += '<w:u w:val="single"/>'
        elif run.get("underline") is False:
            r_pr += '<w:u w:val="none"/>'
        # Exact-hex highlight via run shading -- w:highlight only takes named
        # colors; the reader maps both back to `highlight`.
        return r_pr + _shading_xml(run.get("highlight"))

    # ─── Static parts ────────────────────────────────────────────────────

    @staticmethod
    def own_styles(defaults: dict[str, Any]) -> bytes:
        """The styles part this writer gives a document of these defaults, without a template:
        what a reader compares a file's own styles with, so that what is written unasked is
        never surfaced. Holds the footnote style too. PHP `ownStyles()`."""
        writer = DocxWriter()
        writer._footnotes = [[]]
        writer._use_styles(defaults)
        return writer._build_styles(defaults)

    def _build_styles(self, doc: dict[str, Any]) -> bytes:
        """word/styles.xml.

        With a template its OWN part is written, and only the definitions this writer
        uses that it lacks are appended: a `w:pStyle` naming an undefined style renders
        unstyled in Word, silently, and of two definitions the LATER wins, so appending
        one the template has would override the house style. PHP `buildStyles()`.
        """
        definitions = self._style_definitions()
        if self._template is not None and self._template.has_styles():
            return self._template.styles_with("".join(xml for key, xml in definitions.items() if not self._template.defines(key)))

        raw_font = doc.get("defaultFont")
        font = xml_attr(raw_font) if isinstance(raw_font, str) and raw_font != "" else "Calibri"
        size = self._default_half_points
        after, line = (doc_styles.units(prop, doc_styles.DEFAULTS["paragraph"][prop]) for prop in ("spaceAfter", "lineHeight"))
        return (
            xml_declaration()
            + f'<w:styles xmlns:w="{NS_W}">'
            + "<w:docDefaults>"
            + "<w:rPrDefault><w:rPr>"
            + f'<w:rFonts w:ascii="{font}" w:hAnsi="{font}" w:eastAsia="{font}" w:cs="{font}"/>'
            + f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>'
            + "</w:rPr></w:rPrDefault>"
            + "<w:pPrDefault><w:pPr>"
            + f'<w:spacing w:after="{after}" w:line="{line}" w:lineRule="auto"/>'
            + "</w:pPr></w:pPrDefault>"
            + "</w:docDefaults>"
            + "".join(definitions.values())
            + "</w:styles>"
        ).encode("utf-8")

    def _use_styles(self, doc: dict[str, Any]) -> None:
        # Every size and space this document is written with, what of those its `styles` say,
        # and its default size in half-points.
        self._styles = doc_styles.effective(doc)
        self._given = doc_styles.given(doc)
        self._default_half_points = _half_points(doc.get("defaultSize")) or doc_styles.units("size", doc_styles.DEFAULT_SIZE)

    def _onto_styles(self) -> bool:
        """Whether a template's own styles are written."""
        return self._template is not None and self._template.has_styles()

    def _units(self, style: str, prop: str) -> int:
        return doc_styles.units(prop, self._styles[style][prop])

    def _says(self, style: str, prop: str) -> bool:
        """Whether a style says a value itself: one that is not the paragraph's, which is what
        it would take from Normal. Onto a template only what `styles` asks for is added: the
        template's Normal is not ours to compare with."""
        if self._onto_styles():
            return prop in self._given.get(style, {})
        return self._units(style, prop) != self._units("paragraph", prop)

    def _style_spacing(self, style: str, always: tuple[str, ...] = ()) -> str:
        """A style's own `w:spacing`: what it always says, and what `_says()`."""
        return _spacing_xml({prop: self._units(style, prop) for prop in _SPACING if prop in always or self._says(style, prop)})

    def _style_indent(self, style: str, always: bool) -> str:
        """A style's own `w:ind`; the right side only when it has one."""
        left, right = self._units(style, "indentLeft"), self._units(style, "indentRight")
        out = (f' w:left="{left}"' if always or left else "") + (f' w:right="{right}"' if right else "")
        return f"<w:ind{out}/>" if out else ""

    def _style_size(self, style: str) -> str:
        size = self._units(style, "size")
        return f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>'

    def _own_size(self, style: str) -> str:
        """The size of a list or a quote, which is the document's until it has one of its own."""
        says = "size" in self._given.get(style, {})
        return self._style_size(style) if says and (self._onto_styles() or self._units(style, "size") != self._default_half_points) else ""

    def _over_template(self, style: str) -> dict[str, Any]:
        """What `styles` ask of a paragraph set in a style the TEMPLATE defines. The template's
        definition is copied as it is, so the paragraph says it itself."""
        asked = self._given.get(style, {})
        if not asked or self._template is None or not self._onto_styles():
            return {}
        return asked if style == "paragraph" or self._template.defines(_STYLE_IDS[style]) else {}

    def _styled_over(self, block: dict[str, Any], style: str) -> dict[str, Any]:
        """A block or list item with `_over_template()` under what it says itself, and its runs
        with the size. PHP `styledOver()`."""
        asked = dict(self._over_template(style))
        size = asked.pop("size", None)
        if style == "list":
            asked.pop("indentLeft", None)  # the numbering part's, which is never the template's
            if asked.get("spaceBefore", 0) == 0 and asked.get("spaceAfter", 0) == 0:
                asked.pop("spaceBefore", None)  # items that touch, as they do unasked
                asked.pop("spaceAfter", None)
        code = self._over_template("inlineCode").get("size")
        missing = {prop: value for prop, value in asked.items() if block.get(prop) is None}
        if missing:
            block = {**block, **missing}
        if (size is None and code is None) or not isinstance(block.get("runs"), list):
            return block

        def fill(run: dict[str, Any]) -> dict[str, Any]:
            own = code if php_truthy(run.get("code")) else size
            return run if own is None or run.get("size") is not None else {**run, "size": own}

        runs: list[Any] = []
        for run in block["runs"]:
            if isinstance(run, dict):
                run = fill(run)
                change = run.get("revision")
                was = change.get("format") if isinstance(change, dict) else None
                if isinstance(was, dict) and isinstance(was.get("from"), dict):
                    run = {**run, "revision": {**change, "format": {**was, "from": fill(was["from"])}}}
            runs.append(run)
        return {**block, "runs": runs}

    def _style_definitions(self) -> dict[str, str]:
        """Every style this document can use, by `w:styleId`, in emission order."""
        styles: dict[str, str] = {}

        # The paragraph's own spacing where it is not the document default's.
        unasked = doc_styles.DEFAULTS["paragraph"]
        spaced = {prop: self._units("paragraph", prop) for prop in _SPACING}
        body = _spacing_xml({prop: n for prop, n in spaced.items() if n != doc_styles.units(prop, unasked[prop])})
        styles["Normal"] = (
            '<w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
            '<w:name w:val="Normal"/><w:qFormat/>' + (f"<w:pPr>{body}</w:pPr>" if body else "") + "</w:style>"
        )

        styles["Title"] = (
            '<w:style w:type="paragraph" w:styleId="Title">'
            '<w:name w:val="Title"/><w:basedOn w:val="Normal"/>'
            '<w:next w:val="Normal"/><w:qFormat/>'
            f'<w:pPr>{self._style_spacing("title", ("spaceAfter",))}</w:pPr>'
            f'<w:rPr><w:b/>{self._style_size("title")}</w:rPr>'
            "</w:style>"
        )

        for level in range(1, 7):
            spacing = self._style_spacing(f"heading{level}", ("spaceBefore", "spaceAfter"))
            styles[f"Heading{level}"] = (
                f'<w:style w:type="paragraph" w:styleId="Heading{level}">'
                f'<w:name w:val="heading {level}"/><w:basedOn w:val="Normal"/>'
                '<w:next w:val="Normal"/><w:qFormat/>'
                f"<w:pPr><w:keepNext/>{spacing}"
                f'<w:outlineLvl w:val="{level - 1}"/></w:pPr>'
                f'<w:rPr><w:b/>{self._style_size(f"heading{level}")}</w:rPr>'
                "</w:style>"
            )

        styles["Quote"] = (
            '<w:style w:type="paragraph" w:styleId="Quote">'
            '<w:name w:val="Quote"/><w:basedOn w:val="Normal"/>'
            '<w:next w:val="Normal"/><w:qFormat/>'
            f'<w:pPr>{self._style_spacing("quote")}{self._style_indent("quote", True)}</w:pPr>'
            f'<w:rPr><w:i/><w:color w:val="595959"/>{self._own_size("quote")}</w:rPr>'
            "</w:style>"
        )

        # Every line of a block is a paragraph, so space either side of the block is what
        # contextual spacing leaves of it.
        apart = self._styles["codeBlock"]["spaceBefore"] > 0 or self._styles["codeBlock"]["spaceAfter"] > 0

        styles["CodeBlock"] = (
            '<w:style w:type="paragraph" w:styleId="CodeBlock">'
            '<w:name w:val="Code Block"/><w:basedOn w:val="Normal"/><w:qFormat/>'
            f'<w:pPr>{self._style_spacing("codeBlock", ("spaceAfter", "lineHeight"))}'
            '<w:shd w:val="clear" w:color="auto" w:fill="F2F2F2"/>'
            f'{self._style_indent("codeBlock", False)}{"<w:contextualSpacing/>" if apart else ""}</w:pPr>'
            '<w:rPr><w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:cs="Consolas"/>'
            f'{self._style_size("codeBlock")}</w:rPr>'
            "</w:style>"
        )

        # Items touch until they are given a space of their own.
        if self._styles["list"]["spaceBefore"] == 0 and self._styles["list"]["spaceAfter"] == 0:
            line = {"lineHeight": self._units("list", "lineHeight")} if self._says("list", "lineHeight") else {}
            listed = _spacing_xml(line) + "<w:contextualSpacing/>"
        else:
            listed = self._style_spacing("list")
        size = self._own_size("list")

        styles["ListParagraph"] = (
            '<w:style w:type="paragraph" w:styleId="ListParagraph">'
            '<w:name w:val="List Paragraph"/><w:basedOn w:val="Normal"/><w:qFormat/>'
            + (f"<w:pPr>{listed}</w:pPr>" if listed else "")
            + (f"<w:rPr>{size}</w:rPr>" if size else "")
            + "</w:style>"
        )

        styles["InlineCode"] = (
            '<w:style w:type="character" w:styleId="InlineCode">'
            '<w:name w:val="Inline Code"/><w:qFormat/>'
            '<w:rPr><w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:cs="Consolas"/>'
            f'<w:sz w:val="{self._units("inlineCode", "size")}"/><w:shd w:val="clear" w:color="auto" w:fill="F2F2F2"/></w:rPr>'
            "</w:style>"
        )

        styles["Hyperlink"] = (
            '<w:style w:type="character" w:styleId="Hyperlink">'
            '<w:name w:val="Hyperlink"/><w:qFormat/>'
            '<w:rPr><w:color w:val="0563C1"/><w:u w:val="single"/></w:rPr>'
            "</w:style>"
        )

        # Only with a footnote (or a size or space of its own), so every other document's styles stay
        # byte-identical. Word's own names ("footnote text", "footnote
        # reference").
        if self._footnotes or "footnote" in self._given:
            styles["FootnoteText"] = (
                '<w:style w:type="paragraph" w:styleId="FootnoteText">'
                '<w:name w:val="footnote text"/><w:basedOn w:val="Normal"/><w:uiPriority w:val="99"/><w:unhideWhenUsed/>'
                f'<w:pPr>{self._style_spacing("footnote", ("spaceAfter", "lineHeight"))}</w:pPr>'
                f'<w:rPr>{self._style_size("footnote")}</w:rPr>'
                "</w:style>"
            )
            styles["FootnoteReference"] = (
                '<w:style w:type="character" w:styleId="FootnoteReference">'
                '<w:name w:val="footnote reference"/><w:uiPriority w:val="99"/><w:unhideWhenUsed/>'
                '<w:rPr><w:vertAlign w:val="superscript"/></w:rPr>'
                "</w:style>"
            )
        # Likewise only with a comment.
        if self._comments.has():
            styles["CommentText"] = (
                '<w:style w:type="paragraph" w:styleId="CommentText">'
                '<w:name w:val="annotation text"/><w:basedOn w:val="Normal"/><w:uiPriority w:val="99"/><w:unhideWhenUsed/>'
                '<w:pPr><w:spacing w:after="0" w:line="240" w:lineRule="auto"/></w:pPr>'
                '<w:rPr><w:sz w:val="20"/><w:szCs w:val="20"/></w:rPr>'
                "</w:style>"
            )
            styles["CommentReference"] = (
                '<w:style w:type="character" w:styleId="CommentReference">'
                '<w:name w:val="annotation reference"/><w:uiPriority w:val="99"/><w:unhideWhenUsed/>'
                '<w:rPr><w:sz w:val="16"/><w:szCs w:val="16"/></w:rPr>'
                "</w:style>"
            )
        return styles

    def _build_numbering(self) -> str:
        # RULING PENDING: documents.md §1.2 rules for Node's
        # <w:multiLevelType w:val="hybridMultilevel"/>, which Word itself
        # writes. The shipped PHP engine omits it and this port follows it.
        # `styles.list.indentLeft` is the first level's; Word goes no further than 22 inches.
        step = self._units("list", "indentLeft")
        hanging = min(LIST_HANGING, step)
        xml = [xml_declaration()]
        xml.append(f'<w:numbering xmlns:w="{NS_W}">')

        # Abstract 0: bullets, 6 indent levels.
        xml.append('<w:abstractNum w:abstractNumId="0">')
        for lvl in range(6):
            indent = min(MAX_INDENT, step * (lvl + 1))
            xml.append(
                f'<w:lvl w:ilvl="{lvl}">'
                '<w:start w:val="1"/>'
                '<w:numFmt w:val="bullet"/>'
                '<w:lvlText w:val="&#8226;"/>'
                '<w:lvlJc w:val="left"/>'
                f'<w:pPr><w:ind w:left="{indent}" w:hanging="{hanging}"/></w:pPr>'
                "</w:lvl>"
            )
        xml.append("</w:abstractNum>")

        # Abstract 1: decimal, 6 indent levels.
        xml.append('<w:abstractNum w:abstractNumId="1">')
        for lvl in range(6):
            indent = min(MAX_INDENT, step * (lvl + 1))
            xml.append(
                f'<w:lvl w:ilvl="{lvl}">'
                '<w:start w:val="1"/>'
                '<w:numFmt w:val="decimal"/>'
                f'<w:lvlText w:val="%{lvl + 1}."/>'
                '<w:lvlJc w:val="left"/>'
                f'<w:pPr><w:ind w:left="{indent}" w:hanging="{hanging}"/></w:pPr>'
                "</w:lvl>"
            )
        xml.append("</w:abstractNum>")

        # Instance 1: shared bullet list. Instances 2..N+1: one per ordered list
        # in the document, so each restarts its numbering at 1.
        xml.append('<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>')
        for i in range(self._ordered_list_count):
            xml.append(f'<w:num w:numId="{2 + i}"><w:abstractNumId w:val="1"/></w:num>')
        xml.append("</w:numbering>")
        return "".join(xml)


def _zip_parts(parts: list[tuple[str, bytes]]) -> bytes:
    """A deterministic package: the document itself, or a chart's embedded workbook.

    Fixed entry order, a fixed DOS date and a pinned create_system, so a document
    with a chart is as reproducible as one without.
    """
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, payload in parts:
            info = zipfile.ZipInfo(name, date_time=FIXED_DATE_TIME)
            # ZipInfo picks create_system from the host platform, which would
            # make the same document produce different bytes on Windows and
            # Linux. Pin it.
            info.create_system = 0
            info.external_attr = 0
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, payload)
    return buffer.getvalue()


def _spacing_xml(units: dict[str, int]) -> str:
    """A `w:spacing` with these properties of `styles`, in the file's units; "" for none."""
    out = "".join(
        f' w:{_SPACING[prop]}="{n}"' + (' w:lineRule="auto"' if prop == "lineHeight" else "") for prop, n in units.items()
    )
    return f"<w:spacing{out}/>" if out else ""


def _run_body(text: str, tag: str = "t") -> str:
    """Run text as w:t pieces (w:delText in a deletion), a line break as w:br."""
    body: list[str] = []
    for i, part in enumerate(text.replace("\r\n", "\n").split("\n")):
        if i > 0:
            body.append("<w:br/>")
        if part != "":
            body.append(f'<w:{tag} xml:space="preserve">' + xml_text(part) + f"</w:{tag}>")
    return "".join(body) or f'<w:{tag} xml:space="preserve"></w:{tag}>'


def _page_spec(stretch: dict[str, Any]) -> dict[str, Any]:
    """The page object a stretch sees, or an empty one."""
    page = stretch["doc"].get("page")
    return page if isinstance(page, dict) else {}


_TOC_PLACEHOLDER = re.compile(r'<lastword:toc n="([0-9]+)"/>')


def _toc_levels_of(block: dict[str, Any]) -> int:
    """A toc block's levels: its own when valid, else the default."""
    levels = block.get("levels")
    return levels if is_php_int(levels) and 1 <= levels <= Schema.MAX_HEADING_LEVEL else Schema.TOC_LEVELS_DEFAULT


def _plain_run_text(runs: Any) -> str:
    """Runs as plain text: what a toc entry shows for a heading. A footnote mark is nothing,
    and a deleted or moved-away run is not in the heading Word lists."""
    text = "".join(
        run["text"]
        for run in _iter_list(runs)
        if isinstance(run, dict)
        and "footnote" not in run
        and isinstance(run.get("text"), str)
        and _revision_of(run).departure is None
    )
    return text.replace("\r\n", " ").replace("\n", " ").replace("\t", " ")


def _nn(value: Any, default: Any) -> Any:
    """PHP's `??` -- null coalescing, where a present-but-null key still falls
    through to the default."""
    return default if value is None else value


def _iter_list(value: Any) -> list[Any]:
    """PHP iterates any array; here only a JSON array is iterable content."""
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return list(value.values())
    return []
