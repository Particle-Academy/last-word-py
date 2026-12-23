"""Where a floating drawing sits, and how body text flows round it: the model's `anchor`
object, written as `wp:anchor` (`wp:positionH`, `wp:positionV`, one of the `wp:wrap*`
elements and its `behindDoc` attribute). A drawing without an `anchor` is inline and
moves with the text.

ONE vocabulary for every drawing that can float; nothing here knows what kind of
drawing it positions.

    {"horizontal": {"relativeTo": "margin", "offset": 36},     # or "align": "right"
     "vertical": {"relativeTo": "paragraph", "offset": 0},
     "wrap": "square", "allowOverlap": True}

`offset` is points from the reference's top-left corner. `behind` and `inFront` are
`wp:wrapNone` with `behindDoc` 1 or 0. Everything is closed: an unknown key is refused
(and repair drops it), and no message repeats a key the document made up. Mirrors PHP
`Schema\\Anchor`.
"""

from __future__ import annotations

from typing import Any

from ..helpers.php import is_numeric, php_float
from ._numbers import finite

HORIZONTAL_FROM = ("page", "margin", "column", "character")
VERTICAL_FROM = ("page", "margin", "paragraph", "line")
HORIZONTAL_ALIGN = ("left", "center", "right", "inside", "outside")
VERTICAL_ALIGN = ("top", "center", "bottom", "inside", "outside")

#: What a vertical `align` may be relative to: not the paragraph, which Word only offsets from.
VERTICAL_ALIGN_FROM = ("page", "margin", "line")

WRAPS = ("square", "tight", "through", "topAndBottom", "behind", "inFront")

#: The defaults an omitted part takes: Word's own for a newly floated object.
DEFAULT_HORIZONTAL: dict[str, Any] = {"relativeTo": "column", "offset": 0}
DEFAULT_VERTICAL: dict[str, Any] = {"relativeTo": "paragraph", "offset": 0}
DEFAULT_WRAP = "square"

KEYS = ("horizontal", "vertical", "wrap", "allowOverlap")
_AXIS_KEYS = ("relativeTo", "offset", "align")

#: The furthest an offset may go, either way, in points: 22 inches. This package's cap.
MAX_OFFSET = 1584

#: EMUs per point (DrawingML's unit: 914400 to the inch).
EMU_PER_PT = 12700

#: axis -> what it may be relative to, how it may align, its default.
_AXES = {
    "horizontal": (HORIZONTAL_FROM, HORIZONTAL_ALIGN, DEFAULT_HORIZONTAL),
    "vertical": (VERTICAL_FROM, VERTICAL_ALIGN, DEFAULT_VERTICAL),
}


def json_schema() -> dict[str, Any]:
    """The JSON Schema of `anchor`."""

    def axis(from_: tuple[str, ...], align: tuple[str, ...], default: str, more: str = "") -> dict[str, Any]:
        return {
            "type": "object",
            "additionalProperties": False,
            "description": (
                "Measured from relativeTo's top-left corner: offset in points (negative goes left or up), "
                f"or align. Never both. Absent, {default}." + more
            ),
            "properties": {
                "relativeTo": {"enum": list(from_)},
                "offset": {"type": "number", "minimum": -MAX_OFFSET, "maximum": MAX_OFFSET, "description": "Points. 0 by default."},
                "align": {"enum": list(align)},
            },
        }

    return {
        "type": "object",
        "additionalProperties": False,
        "description": (
            "Float the drawing instead of setting it in the line of text: where it sits and how text flows round it. "
            'e.g. {"horizontal": {"relativeTo": "margin", "align": "right"}, "vertical": {"relativeTo": "paragraph", '
            '"offset": 0}, "wrap": "square"}. Offsets are points; the drawing\'s size is its own widthPx / heightPx. '
            "Absent, the drawing is inline and moves with the text. Word: wp:anchor."
        ),
        "properties": {
            "horizontal": axis(HORIZONTAL_FROM, HORIZONTAL_ALIGN, '{"relativeTo": "column", "offset": 0}'),
            "vertical": axis(
                VERTICAL_FROM,
                VERTICAL_ALIGN,
                '{"relativeTo": "paragraph", "offset": 0}',
                " align needs relativeTo " + ", ".join(VERTICAL_ALIGN_FROM) + ": Word aligns nothing to a paragraph.",
            ),
            "wrap": {
                "enum": list(WRAPS),
                "description": (
                    "How text flows round it: square (the default), tight, through, topAndBottom (text above and "
                    "below only), or none at all, the drawing behind the text or inFront of it."
                ),
            },
            "allowOverlap": {
                "type": "boolean",
                "description": "Whether other floating drawings may overlap this one. true by default.",
            },
        },
    }


def is_object(value: Any) -> bool:
    """A JSON object, or the empty array PHP cannot tell from one."""
    return isinstance(value, dict) or value == []


def unknown_keys(value: dict[str, Any], known: tuple[str, ...]) -> int:
    return sum(1 for key in value if key not in known)


def plural(count: int) -> str:
    return "" if count == 1 else "s"


def error(path: str, message: str, code: str) -> dict[str, str]:
    return {"path": path, "message": message, "code": code}


def validate(anchor: Any, path: str) -> list[dict[str, str]]:
    """Errors for one `anchor` value, at `path`."""
    if not is_object(anchor):
        return [
            error(path, "anchor must be an object ({horizontal?, vertical?, wrap?}); leave it out for an inline drawing", "anchor_invalid")
        ]
    anchor = anchor or {}
    errors: list[dict[str, str]] = []
    unknown = unknown_keys(anchor, KEYS)
    if unknown > 0:
        errors.append(
            error(path, f"anchor takes horizontal, vertical, wrap and allowOverlap only ({unknown} other key{plural(unknown)})", "anchor_invalid")
        )
    for axis in _AXES:
        if axis in anchor:
            errors.extend(_validate_axis(anchor[axis], f"{path}.{axis}", axis))
    if "wrap" in anchor and anchor["wrap"] not in WRAPS:
        errors.append(error(f"{path}.wrap", "anchor wrap must be one of: " + ", ".join(WRAPS), "anchor_wrap_invalid"))
    if "allowOverlap" in anchor and not isinstance(anchor["allowOverlap"], bool):
        errors.append(error(f"{path}.allowOverlap", "anchor allowOverlap must be a boolean", "anchor_overlap_invalid"))
    return errors


def _validate_axis(value: Any, path: str, axis: str) -> list[dict[str, str]]:
    from_, align, _ = _AXES[axis]
    if not is_object(value):
        return [error(path, f"anchor {axis} must be an object ({{relativeTo?, offset?}} or {{relativeTo?, align}})", "anchor_invalid")]
    value = value or {}
    errors: list[dict[str, str]] = []
    unknown = unknown_keys(value, _AXIS_KEYS)
    if unknown > 0:
        errors.append(error(path, f"anchor {axis} takes relativeTo, offset and align only ({unknown} other key{plural(unknown)})", "anchor_invalid"))
    if "relativeTo" in value and value["relativeTo"] not in from_:
        errors.append(error(f"{path}.relativeTo", f"anchor {axis} relativeTo must be one of: " + ", ".join(from_), "anchor_invalid"))
    if "offset" in value and "align" in value:
        errors.append(error(path, f"anchor {axis} takes offset or align, not both", "anchor_invalid"))
    if "align" in value and value["align"] not in align:
        errors.append(error(f"{path}.align", f"anchor {axis} align must be one of: " + ", ".join(align), "anchor_invalid"))
    elif "align" in value and "offset" not in value and align_from_paragraph(axis, value):
        errors.append(
            error(
                f"{path}.align",
                "anchor vertical align needs relativeTo "
                + ", ".join(VERTICAL_ALIGN_FROM)
                + ": Word aligns nothing to a paragraph (use offset)",
                "anchor_invalid",
            )
        )
    if "offset" in value:
        offset = finite(value["offset"])
        if offset is None:
            errors.append(error(f"{path}.offset", f"anchor {axis} offset must be a number of points", "anchor_offset_invalid"))
        elif abs(offset) > MAX_OFFSET:
            errors.append(
                error(f"{path}.offset", f"anchor {axis} offset must be between -{MAX_OFFSET} and {MAX_OFFSET} points", "anchor_offset_invalid")
            )
    return errors


def repair(anchor: Any, path: str, notes: list[dict[str, str]]) -> dict[str, Any] | None:
    """The nearest valid anchor, or None (inline) when the value is not an object at all.
    Each change is a note; no note names a key the document made up."""

    def note(at: str, message: str) -> None:
        notes.append({"path": at, "message": message})

    if not is_object(anchor):
        note(path, "removed an anchor that is not an object: the drawing is inline")
        return None
    anchor = anchor or {}
    out: dict[str, Any] = {}
    unknown = unknown_keys(anchor, KEYS)
    if unknown > 0:
        note(path, f"dropped {unknown} unknown anchor key{plural(unknown)}")
    for axis, (from_, align, default) in _AXES.items():
        if axis not in anchor:
            continue
        value = anchor[axis]
        at = f"{path}.{axis}"
        if not is_object(value):
            note(at, f"reset the anchor's {axis} position to its default: it was not an object")
            out[axis] = dict(default)
            continue
        out[axis] = _repair_axis(value or {}, at, axis, from_, align, default, note)
    if "wrap" in anchor:
        if anchor["wrap"] in WRAPS:
            out["wrap"] = anchor["wrap"]
        else:
            note(f"{path}.wrap", "set wrap to square: it must be one of " + ", ".join(WRAPS))
            out["wrap"] = DEFAULT_WRAP
    if "allowOverlap" in anchor:
        if isinstance(anchor["allowOverlap"], bool):
            out["allowOverlap"] = anchor["allowOverlap"]
        else:
            note(f"{path}.allowOverlap", "dropped allowOverlap: it must be a boolean (true by default)")
    return out


def _repair_axis(
    value: dict[str, Any], at: str, axis: str, from_: tuple[str, ...], align: tuple[str, ...], default: dict[str, Any], note: Any
) -> dict[str, Any]:
    fixed: dict[str, Any] = {}
    if "relativeTo" in value:
        if value["relativeTo"] in from_:
            fixed["relativeTo"] = value["relativeTo"]
        else:
            note(f"{at}.relativeTo", f"reset relativeTo to {default['relativeTo']}: it must be one of " + ", ".join(from_))
            fixed["relativeTo"] = default["relativeTo"]
    if "offset" in value:
        offset = value["offset"]
        if isinstance(offset, str) and is_numeric(offset):
            offset = php_float(offset)
        number = finite(offset)
        if number is None:
            note(f"{at}.offset", "set the offset to 0: it must be a number of points")
            offset = 0
        elif abs(number) > MAX_OFFSET:
            note(f"{at}.offset", f"clamped the offset to {MAX_OFFSET} points either way")
            offset = -MAX_OFFSET if number < 0 else MAX_OFFSET
        fixed["offset"] = offset
        if "align" in value:
            note(f"{at}.align", "dropped align: the position has an offset")
    elif "align" in value:
        if align_from_paragraph(axis, fixed):
            note(f"{at}.align", "set the offset to 0: Word aligns nothing vertically to a paragraph")
            fixed["offset"] = 0
        elif value["align"] in align:
            fixed["align"] = value["align"]
        else:
            note(f"{at}.align", "set the offset to 0: align must be one of " + ", ".join(align))
            fixed["offset"] = 0
    dropped = unknown_keys(value, _AXIS_KEYS)
    if dropped > 0:
        note(at, f"dropped {dropped} unknown {axis} key{plural(dropped)}")
    return fixed


def full(anchor: dict[str, Any]) -> dict[str, Any]:
    """A valid anchor in full: both positions, the wrap and allowOverlap, every default
    filled in. The form the reader returns, so what it reads writes the same bytes."""

    def axis(value: Any, default: dict[str, Any]) -> dict[str, Any]:
        value = value if isinstance(value, dict) else {}
        relative = value.get("relativeTo")
        out = {"relativeTo": default["relativeTo"] if relative is None else relative}
        if "align" in value and "offset" not in value:
            out["align"] = value["align"]
        else:
            offset = value.get("offset")
            out["offset"] = 0 if offset is None else offset
        return out

    wrap, overlap = anchor.get("wrap"), anchor.get("allowOverlap")
    return {
        "horizontal": axis(anchor.get("horizontal"), DEFAULT_HORIZONTAL),
        "vertical": axis(anchor.get("vertical"), DEFAULT_VERTICAL),
        "wrap": wrap if isinstance(wrap, str) else DEFAULT_WRAP,
        "allowOverlap": overlap if isinstance(overlap, bool) else True,
    }


def align_from_paragraph(axis: str, value: dict[str, Any]) -> bool:
    """Whether a vertical position aligns to the paragraph (named, or the default). The
    format's schema allows it but Word offers no such position, so the model refuses it
    and the reader reads it as offset 0, reported `layout-not-preserved`."""
    relative = value.get("relativeTo")
    return axis == "vertical" and (DEFAULT_VERTICAL["relativeTo"] if relative is None else relative) == "paragraph"
