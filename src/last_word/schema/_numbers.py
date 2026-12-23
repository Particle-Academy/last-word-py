"""A number from an untrusted document, as the shape rules judge one."""

from __future__ import annotations

import math
from typing import Any


def finite(value: Any) -> float | None:
    """A JSON number as PHP's `(float)`, or None for anything else, a boolean included. An
    integer too long for a float is infinite in PHP, so it is not a number here either."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None
