"""Shapes and text boxes: the `shape` block. A DrawingML shape (`wps:wsp`) with a preset
geometry, a fill and an outline; with `blocks`, it is a text box and its text is ordinary
blocks. Inline by default; with an `anchor`, floating.

    {"type": "shape", "geometry": "roundRect", "widthPx": 240, "heightPx": 96,
     "fill": "#FFF4D6", "outline": {"color": "#B7791F", "width": 1},
     "anchor": {"horizontal": {"relativeTo": "margin", "align": "right"}, "wrap": "square"},
     "blocks": [{"type": "paragraph", "runs": [{"text": "Pull quote."}]}]}

Body only: a header, a footer and a footnote refuse it. A text box holds the body's
blocks less chart, pageBreak, toc, columnBreak and another shape, and its runs carry no
footnote, bookmark, comment or tracked change. Caps keep one document from asking for
unbounded work. Mirrors PHP `Schema\\Shapes`.
"""

from __future__ import annotations

import re
from typing import Any

from . import anchor as anchors
from ._numbers import finite
from .anchor import error, is_object, plural, unknown_keys
from .run_walk import MAX_DEPTH, _entries

#: The preset geometries the model names (`a:prstGeom/@prst`). A closed list; the reader
#: maps any other preset to `rect` and reports it.
GEOMETRIES = (
    "rect", "roundRect", "ellipse", "triangle", "rtTriangle", "diamond",
    "parallelogram", "trapezoid", "pentagon", "hexagon", "octagon", "plus",
    "star5", "heart", "cloud", "can", "cube", "plaque", "snip1Rect", "round1Rect",
    "line", "straightConnector1",
    "rightArrow", "leftArrow", "upArrow", "downArrow", "leftRightArrow", "upDownArrow",
    "chevron", "homePlate",
    "wedgeRectCallout", "wedgeRoundRectCallout", "wedgeEllipseCallout", "cloudCallout",
    "flowChartProcess", "flowChartDecision", "flowChartTerminator", "flowChartDocument",
    "flowChartAlternateProcess", "flowChartInputOutput",
)  # fmt: skip

#: Geometries that are a stroke, not an area: one dimension may be 0, and they hold no text.
LINES = ("line", "straightConnector1")

#: Arrowheads at either end of an outline (`a:headEnd` / `a:tailEnd` `@type`).
LINE_ENDS = ("none", "triangle", "stealth", "diamond", "oval", "arrow")

#: Outline styles; `none` removes the outline, as a border's does.
OUTLINE_STYLES = ("solid", "dashed", "dotted", "none")
OUTLINE_KEYS = ("color", "width", "style", "headEnd", "tailEnd")

VERTICAL_ALIGNS = ("top", "middle", "bottom")

#: Block types a text box refuses, at any depth. `shape` is refused as `shape_nested`.
TEXTBOX_REFUSED_TYPES = ("chart", "pageBreak", "toc", "columnBreak", "portable")

MAX_SHAPES = 1000
#: At most this many blocks in one text box, counted at every depth (list items and cells' blocks too).
MAX_BOX_BLOCKS = 500
#: At most this many characters of run and code text in one text box.
MAX_BOX_TEXT = 32768
#: The largest width or height, in px at 96 dpi: 22 inches. This package's cap.
MAX_EXTENT_PX = 2112
#: The widest outline, in points. This package's cap.
MAX_OUTLINE_WIDTH = 100

#: The outline a shape has when the model gives none: 0.75pt, solid, black.
DEFAULT_OUTLINE_WIDTH = 0.75
DEFAULT_OUTLINE_COLOR = "#000000"

#: What repair gives a shape whose size it cannot use.
DEFAULT_WIDTH_PX = 240
DEFAULT_HEIGHT_PX = 120

_HEX = re.compile(r"#[0-9A-Fa-f]{6}")


def json_schema(block_ref: dict[str, Any]) -> dict[str, Any]:
    """The JSON Schema of a shape; `block_ref` is the schema of one block a text box may hold."""
    hex_color: dict[str, Any] = {"type": "string", "pattern": "^#[0-9A-Fa-f]{6}$"}

    def extent(description: str) -> dict[str, Any]:
        return {"type": "number", "minimum": 0, "maximum": MAX_EXTENT_PX, "description": description}

    return {
        "type": "object",
        "required": ["type", "widthPx", "heightPx"],
        "description": (
            "A shape, or a text box when it has blocks: a callout, a sidebar, a pull quote, a boxed note, an arrow, a "
            "rule. Inline by default, like an image; give it an anchor to float it beside the text. Body only (not in "
            f"a header, footer or footnote) and never inside another text box; at most {MAX_SHAPES} in a document. "
            "Word: a drawing shape (wps:wsp), its text in w:txbxContent."
        ),
        "properties": {
            "type": {"const": "shape"},
            "geometry": {
                "enum": list(GEOMETRIES),
                "description": (
                    "The outline drawn: rect by default. line and straightConnector1 are strokes: one dimension may be "
                    "0 and they hold no blocks; set flipV for a line that rises left to right."
                ),
            },
            "widthPx": extent("Width in px at 96 dpi (96 = one inch)."),
            "heightPx": extent("Height in px at 96 dpi. 0 only for a line."),
            "fill": {**hex_color, "description": "Fill colour. Absent, no fill: the page shows through."},
            "outline": {
                "type": "object",
                "additionalProperties": False,
                "description": 'The outline. Absent, 0.75pt solid black. {"style": "none"} removes it.',
                "properties": {
                    "color": {**hex_color, "description": "Black by default."},
                    "width": {
                        "type": "number",
                        "exclusiveMinimum": 0,
                        "maximum": MAX_OUTLINE_WIDTH,
                        "description": "Points; 0.75 by default.",
                    },
                    "style": {"enum": list(OUTLINE_STYLES)},
                    "headEnd": {"enum": list(LINE_ENDS), "description": "Arrowhead where the line starts."},
                    "tailEnd": {"enum": list(LINE_ENDS), "description": "Arrowhead where the line ends."},
                },
            },
            "flipH": {"type": "boolean", "description": "Mirror left to right."},
            "flipV": {"type": "boolean", "description": "Mirror top to bottom."},
            "anchor": {"$ref": "#/$defs/anchor"},
            "verticalAlign": {
                "enum": list(VERTICAL_ALIGNS),
                "description": "Where a text box's text sits: top by default.",
            },
            "alt": {"type": "string", "description": "Alternative text, for a screen reader."},
            "blocks": {
                "type": "array",
                "description": (
                    "The text box's content: the body's blocks less chart, pageBreak, toc, columnBreak and shape. Runs "
                    f"carry no footnote, bookmark or revision. At most {MAX_BOX_BLOCKS} blocks and {MAX_BOX_TEXT} characters."
                ),
                "items": {
                    "allOf": [
                        block_ref,
                        {
                            "not": {
                                "properties": {"type": {"enum": ["chart", "pageBreak", "toc", "columnBreak", "shape"]}},
                                "required": ["type"],
                            }
                        },
                    ]
                },
            },
        },
    }


def is_hex(value: Any) -> bool:
    return isinstance(value, str) and _HEX.fullmatch(value) is not None


# ─── Validation ──────────────────────────────────────────────────────────


def validate_own(shape: dict[str, Any], path: str) -> list[dict[str, str]]:
    """Errors for a shape's own keys (not its blocks, which the validator walks)."""
    errors: list[dict[str, str]] = []

    def refuse(at: str, message: str, code: str = "shape_invalid") -> None:
        errors.append(error(f"{path}.{at}" if at else path, message, code))

    geometry = shape.get("geometry")
    if geometry is not None and geometry not in GEOMETRIES:
        refuse(
            "geometry",
            "shape geometry must be one of the preset geometries in jsonSchema() (rect, roundRect, ellipse, line, "
            "rightArrow, wedgeRectCallout ...)",
            "shape_geometry_unknown",
        )
        geometry = "rect"
    is_line = geometry in LINES

    dims: list[float] = []
    for dim in ("widthPx", "heightPx"):
        value = finite(shape.get(dim))
        if dim not in shape:
            refuse(dim, f"shape requires {dim} (px at 96 dpi)", "shape_size_invalid")
        elif value is None:
            refuse(dim, f"shape {dim} must be a number of px", "shape_size_invalid")
        elif value < 0 or value > MAX_EXTENT_PX:
            refuse(dim, f"shape {dim} must be between 0 and {MAX_EXTENT_PX} px", "shape_size_invalid")
        else:
            dims.append(value)
    if len(dims) == 2:
        if dims == [0, 0]:
            refuse("", "a shape needs a width or a height", "shape_size_invalid")
        elif not is_line and 0 in dims:
            refuse("", "only a line may be 0 wide or 0 high", "shape_size_invalid")
    if "fill" in shape and not is_hex(shape["fill"]):
        refuse("fill", "shape fill must be a #RRGGBB hex string; leave it out for no fill")
    if "outline" in shape:
        errors.extend(_validate_outline(shape["outline"], f"{path}.outline"))
    for flag in ("flipH", "flipV"):
        if flag in shape and not isinstance(shape[flag], bool):
            refuse(flag, f"shape {flag} must be a boolean")
    if "alt" in shape and not isinstance(shape["alt"], str):
        refuse("alt", "alt must be a string when present")
    if "anchor" in shape:
        errors.extend(anchors.validate(shape["anchor"], f"{path}.anchor"))
    if "blocks" in shape and not (isinstance(shape["blocks"], list) or shape["blocks"] == {}):
        refuse("blocks", "a text box's blocks must be a list of blocks")
    elif "blocks" in shape and is_line:
        refuse("blocks", "a line holds no text; use a rect (or another area) for a text box", "shape_text_on_line")
    if "verticalAlign" in shape:
        if shape["verticalAlign"] not in VERTICAL_ALIGNS:
            refuse("verticalAlign", "verticalAlign must be top, middle or bottom")
        elif "blocks" not in shape:
            refuse("verticalAlign", "verticalAlign places a text box's text; this shape has no blocks")
    return errors


def _validate_outline(outline: Any, path: str) -> list[dict[str, str]]:
    if not is_object(outline):
        return [error(path, "shape outline must be an object ({color?, width?, style?, headEnd?, tailEnd?})", "shape_invalid")]
    outline = outline or {}
    errors: list[dict[str, str]] = []
    unknown = unknown_keys(outline, OUTLINE_KEYS)
    if unknown > 0:
        errors.append(
            error(path, f"shape outline takes color, width, style, headEnd and tailEnd only ({unknown} other key{plural(unknown)})", "shape_invalid")
        )
    if "color" in outline and not is_hex(outline["color"]):
        errors.append(error(f"{path}.color", "outline color must be a #RRGGBB hex string", "shape_invalid"))
    if "width" in outline:
        width = finite(outline["width"])
        if width is None or not 0 < width <= MAX_OUTLINE_WIDTH:
            errors.append(
                error(f"{path}.width", f"outline width must be a number of points above 0 and at most {MAX_OUTLINE_WIDTH}", "shape_invalid")
            )
    if "style" in outline and outline["style"] not in OUTLINE_STYLES:
        errors.append(error(f"{path}.style", "outline style must be solid, dashed, dotted or none", "shape_invalid"))
    for end in ("headEnd", "tailEnd"):
        if end in outline and outline[end] not in LINE_ENDS:
            errors.append(error(f"{path}.{end}", f"outline {end} must be one of: " + ", ".join(LINE_ENDS), "shape_invalid"))
    return errors


def validate_content(blocks: list[Any], path: str) -> list[dict[str, str]]:
    """Errors for what a text box's content may not hold, and how much of it there is. Its
    blocks' own rules are the validator's; this is only what is different inside a box."""
    errors: list[dict[str, str]] = []
    _refuse_in_box(blocks, path, errors, 0)
    count, text = measure(blocks)
    if count > MAX_BOX_BLOCKS:
        errors.append(
            error(
                path,
                f"a text box holds at most {MAX_BOX_BLOCKS} blocks, counted at every depth (found {count}); continue the text after it",
                "shape_content_too_large",
            )
        )
    if text > MAX_BOX_TEXT:
        errors.append(
            error(
                path,
                f"a text box holds at most {MAX_BOX_TEXT} characters (found {text}); continue the text after it",
                "shape_content_too_large",
            )
        )
    return errors


_NO_REVISIONS = "a text box carries no tracked changes; accept them first"


def _refuse_in_box(blocks: list[Any], path: str, errors: list[dict[str, str]], depth: int) -> None:
    if depth > MAX_DEPTH:
        return
    for i, block in enumerate(blocks):
        if not isinstance(block, dict):
            continue
        at = f"{path}[{i}]"
        kind = block.get("type")
        if kind in TEXTBOX_REFUSED_TYPES:
            errors.append(error(f"{at}.type", f"a text box cannot hold a {kind} block", "shape_content_refused"))
            continue
        if "revision" in block:
            errors.append(error(f"{at}.revision", _NO_REVISIONS, "shape_content_refused"))
        _refuse_in_runs(block.get("runs"), f"{at}.runs", errors)
        _refuse_in_items(block.get("items"), f"{at}.items", errors, depth)
        for child_path, nested in children(block):
            _refuse_in_box(nested, f"{at}.{child_path}", errors, depth + 1)


def _refuse_in_items(items: Any, path: str, errors: list[dict[str, str]], depth: int) -> None:
    if not isinstance(items, list) or depth > MAX_DEPTH:
        return
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        at = f"{path}[{i}]"
        if "revision" in item:
            errors.append(error(f"{at}.revision", _NO_REVISIONS, "shape_content_refused"))
        _refuse_in_runs(item.get("runs"), f"{at}.runs", errors)
        _refuse_in_items(item.get("children"), f"{at}.children", errors, depth + 1)


def _refuse_in_runs(runs: Any, path: str, errors: list[dict[str, str]]) -> None:
    for j, run in enumerate(runs if isinstance(runs, list) else []):
        for key, what in (("footnote", "a footnote"), ("bookmark", "a bookmark"), ("revision", "a tracked change")):
            if isinstance(run, dict) and key in run:
                errors.append(
                    error(f"{path}[{j}].{key}", f"a text box cannot hold {what}; put it in the body text", "shape_content_refused")
                )


# ─── Walking ─────────────────────────────────────────────────────────────


def children(block: dict[str, Any]) -> list[tuple[str, list[Any]]]:
    """The block lists inside a block, as (path suffix, blocks): a quote's, a table's
    cells', a shape's."""
    out: list[tuple[str, list[Any]]] = []
    kind = block.get("type")
    if kind in ("quote", "shape") and isinstance(block.get("blocks"), list):
        out.append(("blocks", block["blocks"]))
    if kind == "table":
        for r, row in _entries(block.get("rows")):
            for c, cell in _entries(row.get("cells") if isinstance(row, dict) else None):
                if isinstance(cell, dict) and isinstance(cell.get("blocks"), list):
                    out.append((f"rows[{r}].cells[{c}].blocks", cell["blocks"]))
    return out


def measure(blocks: list[Any], depth: int = 0) -> tuple[int, int]:
    """How much a list of blocks holds: blocks at every depth (a list's items and a table's
    cells count as blocks), and characters of run and code text."""
    count = text = 0
    if depth > MAX_DEPTH:
        return 0, 0
    for block in blocks:
        if not isinstance(block, dict):
            continue
        count += 1
        text += _run_text(block.get("runs"))
        if isinstance(block.get("text"), str):
            text += len(block["text"])
        more, chars = _measure_items(block.get("items"), depth)
        count += more
        text += chars
        for _, nested in children(block):
            more, chars = measure(nested, depth + 1)
            count += more + 1
            text += chars
    return count, text


def _measure_items(items: Any, depth: int) -> tuple[int, int]:
    count = text = 0
    if depth > MAX_DEPTH:
        return 0, 0
    for _, item in _entries(items):
        if not isinstance(item, dict):
            continue
        more, chars = _measure_items(item.get("children"), depth + 1)
        count += more + 1
        text += chars + _run_text(item.get("runs"))
    return count, text


def _run_text(runs: Any) -> int:
    return sum(len(run["text"]) for _, run in _entries(runs) if isinstance(run, dict) and isinstance(run.get("text"), str))


def all_shapes(blocks: list[Any], depth: int = 0) -> list[dict[str, Any]]:
    """Every shape in a document's body, at any depth (text boxes included)."""
    out: list[dict[str, Any]] = []
    for block in blocks if depth <= MAX_DEPTH else []:
        if isinstance(block, dict):
            if block.get("type") == "shape":
                out.append(block)
            for _, nested in children(block):
                out.extend(all_shapes(nested, depth + 1))
    return out


def fit(blocks: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """A text box's blocks split where they stop fitting: what stays inside, and what
    continues after the box. Whole blocks only, in order; a single block too big on its own
    goes after the box too. Shared by repair and the reader, so a hostile file and a hostile
    agent end with the same document."""
    count = text = 0
    for i, block in enumerate(blocks):
        more, chars = measure([block])
        count += more
        text += chars
        if count > MAX_BOX_BLOCKS or text > MAX_BOX_TEXT:
            return blocks[:i], blocks[i:]
    return list(blocks), []


def flatten(shape: dict[str, Any], depth: int = 0) -> list[dict[str, Any]]:
    """A shape as only its text: the blocks of a text box, with every shape among them
    replaced by its own blocks too. What a shape becomes where the model cannot hold one (a
    header, a footer, a footnote, another text box, past the cap)."""
    blocks = shape.get("blocks")
    return flatten_list(blocks if isinstance(blocks, list) else [], depth)


def flatten_list(blocks: list[Any], depth: int = 0) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        if block.get("type") != "shape":
            out.append(block)
        elif depth <= MAX_DEPTH:
            out.extend(flatten(block, depth + 1))
    return out


def describe(blocks: list[Any]) -> str | None:
    """describe()'s line: "Shapes: 3 (2 text boxes, 1 floating)", or None for none."""
    found = all_shapes(blocks)
    if not found:
        return None
    boxes = sum(1 for shape in found if "blocks" in shape)
    floating = sum(1 for shape in found if isinstance(shape.get("anchor"), (dict, list)))
    return f"Shapes: {len(found)} ({boxes} text box{'' if boxes == 1 else 'es'}, {floating} floating)"
