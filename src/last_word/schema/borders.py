"""What a border is, in one place: the validator, a tracked change's old formatting and the
reader hold every edge to the same rule."""

from __future__ import annotations

import re
from typing import Any

from ._numbers import finite
from .schema import Schema

BOX_EDGES = ("top", "right", "bottom", "left")

_HEX = re.compile(r"#[0-9A-Fa-f]{6}")


def _style_ok(style: Any) -> bool:
    return style is None or isinstance(style, str) and style in Schema.BORDER_STYLES


def _width_ok(width: Any) -> bool:
    return width is None or (finite(width) or 0) > 0


def _color_ok(color: Any) -> bool:
    return color is None or isinstance(color, str) and _HEX.fullmatch(color) is not None


_CHECKS = {"style": _style_ok, "width": _width_ok, "color": _color_ok}


def valid(borders: Any, edges: tuple[str, ...] = BOX_EDGES) -> bool:
    """Whether every edge named in `edges` is a border the model takes, or absent."""
    if not isinstance(borders, dict):
        return False
    for edge in edges:
        border = borders.get(edge)
        if border is None:
            continue
        if not isinstance(border, dict) or not all(check(border.get(key)) for key, check in _CHECKS.items()):
            return False
    return True


def clean(borders: dict[str, dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], int]:
    """Borders as the reader found them, less each value the model does not take (its edge
    stays); and how many values went."""
    out = {edge: {key: value for key, value in border.items() if _CHECKS[key](value)} for edge, border in borders.items()}
    return out, sum(len(border) - len(out[edge]) for edge, border in borders.items())
