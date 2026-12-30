"""The sizes and spacing of a document: what it is written with when it says nothing, and what
its `styles` object may say instead. Mirrors `LastWord\\Schema\\Styles`.

This is the only place these numbers stand. The writer makes its style definitions from them,
the validator takes the names and ranges from here, and an app reads them through
`last_word.styles()`. The PHP and Node packages hold the same table; tests/data/doc-styles.json,
shared with them byte for byte, fails in all three when one moves.
"""

from __future__ import annotations

from typing import Any

from ..helpers.php import php_int_round, php_str
from ._numbers import finite

#: `defaultSize` when a document has none, in points.
DEFAULT_SIZE = 11


def _heading(size: float) -> dict[str, Any]:
    return {"size": size, "spaceBefore": 12, "spaceAfter": 6, "lineHeight": 1.079}


#: By style, in points (`lineHeight` is a multiple). A list or a quote whose size is None is set
#: in the document's `defaultSize`, and a None space or line is the `paragraph`'s. A list's
#: `indentLeft` is the first level's; each level below adds as much again.
DEFAULTS: dict[str, dict[str, Any]] = {
    "title": {"size": 28, "spaceBefore": 0, "spaceAfter": 12, "lineHeight": 1.079},
    "heading1": _heading(18),
    "heading2": _heading(16),
    "heading3": _heading(14),
    "heading4": _heading(13),
    "heading5": _heading(12),
    "heading6": _heading(11),
    "paragraph": {"spaceBefore": 0, "spaceAfter": 8, "lineHeight": 1.079},
    "list": {"size": None, "spaceBefore": 0, "spaceAfter": 0, "lineHeight": None, "indentLeft": 36},
    "quote": {"size": None, "spaceBefore": None, "spaceAfter": None, "lineHeight": None, "indentLeft": 36, "indentRight": 0},
    "codeBlock": {"size": 10, "spaceBefore": 0, "spaceAfter": 0, "lineHeight": 1, "indentLeft": 0, "indentRight": 0},
    "inlineCode": {"size": 10},
    "footnote": {"size": 10, "spaceBefore": 0, "spaceAfter": 0, "lineHeight": 1},
}

#: The least and the most each property may be: what Word itself takes.
LIMITS: dict[str, tuple[float, float]] = {
    "size": (1, 1638),
    "spaceBefore": (0, 1584),
    "spaceAfter": (0, 1584),
    "lineHeight": (0.06, 132),
    "indentLeft": (0, 1584),
    "indentRight": (0, 1584),
}

#: How many of the file's units one point is: half-points, twips, and 240ths of a line.
_UNITS = {"size": 2, "spaceBefore": 20, "spaceAfter": 20, "lineHeight": 240, "indentLeft": 20, "indentRight": 20}

_DESCRIPTIONS = {
    "title": (
        "The Title style. This package never puts the title on the page by itself; the style is there for whoever edits "
        "the file."
    ),
    "paragraph": (
        "Body text, and everything without a style of its own (table cells, header and footer blocks). Its size is the "
        "document's defaultSize."
    ),
    "list": (
        "List items. They touch, and the space after the last is the paragraph's, until spaceBefore or spaceAfter is "
        "more than 0. indentLeft is the first level's; each level below adds as much again."
    ),
    "quote": (
        "Paragraphs in a quote. What is left out is the paragraph's (its size, defaultSize)."
    ),
    "codeBlock": (
        "Code blocks. The space is before and after the block, not each line."
    ),
    "inlineCode": (
        "Runs with code: true."
    ),
    "footnote": (
        "The text of footnotes."
    ),
}

_DESCRIPTION = (
    "The document's own sizes and spacing, set once for each kind of text instead of on every block: {\"heading1\": "
    "{\"size\": 20, \"spaceAfter\": 10}, \"paragraph\": {\"spaceAfter\": 6, \"lineHeight\": 1.15}, \"list\": {\"spaceAfter\": "
    "3}}. In points; lineHeight is a multiple. Leave out what you do not want to change. What a block or a run says "
    "itself wins over this."
)


def allowed(prop: str, value: Any) -> bool:
    """Whether a property may have this value."""
    least, most = LIMITS[prop]
    return finite(value) is not None and least <= value <= most


def units(prop: str, value: float) -> int:
    """A value in the units the file holds it in: half-points for a size, 240ths for a line, else twips."""
    return whole(value * _UNITS[prop])


def whole(n: float) -> int:
    """A whole number of the file's units, held to what a 32-bit field takes: a size in points
    has no upper limit."""
    return php_int_round(max(-2147483647, min(2147483647, n)))


def given(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """What a document's `styles` say that can be used: known names, in range."""
    styles = doc.get("styles")
    out: dict[str, dict[str, Any]] = {}
    for style, properties in DEFAULTS.items():
        entry = styles.get(style) if isinstance(styles, dict) else None
        if isinstance(entry, dict):
            said = {prop: entry[prop] for prop in properties if allowed(prop, entry.get(prop))}
            if said:
                out[style] = said
    return out


def effective(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Every size and space a document is written with: its own `styles` over the defaults.
    Given back as `styles`, it changes nothing."""
    said = given(doc)
    size = doc.get("defaultSize")
    if finite(size) is None or not size > 0:
        size = DEFAULT_SIZE
    paragraph = {**DEFAULTS["paragraph"], **said.get("paragraph", {})}
    out: dict[str, dict[str, Any]] = {}
    for style, properties in DEFAULTS.items():
        own = said.get(style, {})
        out[style] = {
            prop: own.get(prop, default if default is not None else (size if prop == "size" else paragraph[prop]))
            for prop, default in properties.items()
        }
    return out


def _is_object(value: Any) -> bool:
    """An object, or the empty list a PHP app's empty object is in JSON."""
    return isinstance(value, dict) or isinstance(value, list) and not value


def problems(styles: Any) -> list[tuple[list[str], str]]:
    """What is wrong with a `styles` value, each with the keys that lead to it."""
    if not _is_object(styles):
        return [([], "styles must be an object ({heading1?, paragraph?, list?, ...})")]
    out: list[tuple[list[str], str]] = []
    for style, entry in dict(styles).items():
        style = str(style)
        if style not in DEFAULTS:
            out.append(([style], "there is no such style; use " + ", ".join(DEFAULTS)))
            continue
        names = ", ".join(DEFAULTS[style])
        if not _is_object(entry):
            out.append(([style], f"{style} must be an object with any of {names}"))
            continue
        for prop, value in dict(entry).items():
            prop = str(prop)
            if prop not in DEFAULTS[style]:
                body_size = style == "paragraph" and prop == "size"
                hint = "the size of body text is the document's defaultSize" if body_size else f"{style} takes {names}"
                out.append(([style, prop], hint))
            elif not allowed(prop, value):
                least, most = LIMITS[prop]
                out.append(([style, prop], f"{prop} must be a number from {least} to {most}"))
    return out


def path_of(at: list[str]) -> str:
    return ".".join(["styles", *at])


def repair(styles: Any, notes: list[dict[str, str]]) -> dict[str, Any] | None:
    """`styles` without what validation refuses, and a note for each. None when it is not an object."""
    wrong = problems(styles)
    notes.extend({"path": path_of(at), "message": "dropped: " + message} for at, message in wrong)
    if not _is_object(styles):
        return None
    dropped = {tuple(at) for at, _ in wrong}
    return {
        style: {prop: value for prop, value in dict(entry).items() if (str(style), str(prop)) not in dropped}
        for style, entry in dict(styles).items()
        if (str(style),) not in dropped
    }


def describe(doc: dict[str, Any]) -> str | None:
    """One line for describe(), or None when the document sets none."""
    parts = [
        f"{style} ({', '.join(f'{prop} {php_str(value)}' for prop, value in values.items())})"
        for style, values in given(doc).items()
    ]
    return "Styles: " + ", ".join(parts) if parts else None


def json_schema() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for style, properties in DEFAULTS.items():
        shape = {}
        for prop, default in properties.items():
            least, most = LIMITS[prop]
            value = default if default is not None else ("defaultSize" if prop == "size" else "The paragraph's")
            shape[prop] = {"type": "number", "minimum": least, "maximum": most, "description": f"{value} by default."}
        out[style] = {
            "type": "object",
            "additionalProperties": False,
            **({"description": _DESCRIPTIONS[style]} if style in _DESCRIPTIONS else {}),
            "properties": shape,
        }
    return {"type": "object", "additionalProperties": False, "description": _DESCRIPTION, "properties": out}
