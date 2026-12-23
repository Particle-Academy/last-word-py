"""PHP semantics Python does not share, written down once.

Byte-parity with the PHP writer is this port's acceptance test, so every place
the reference leans on a PHP primitive whose Python equivalent differs *has* to
go through a helper here. The differences are small, silent, and each one moves
output bytes.

The important one is `php_round`. **Never call the builtin `round()` anywhere in
this package** -- Python's is banker's rounding (`round(0.5) == 0`,
`round(2.5) == 2`) and PHP's is half away from zero (`1` and `3`). Image extents
and the read-back `widthPx`/`heightPx` both round, so the builtin would land a
one-pixel disagreement on exactly the values a test picks.
"""

from __future__ import annotations

import base64
import math
import re
from typing import Any

# PHP's trim() default character mask -- notably NOT Python's str.strip(), which
# strips the whole Unicode whitespace class.
PHP_TRIM_CHARS = " \t\n\r\0\x0b"

# is_numeric()'s grammar as of PHP 8: leading AND trailing whitespace allowed,
# decimal or hex-free exponent forms, no bare "." and no lone sign.
_NUMERIC_RE = re.compile(
    r"^[ \t\n\r\v\f]*[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?[ \t\n\r\v\f]*$",
    re.ASCII,
)


def php_round(value: float) -> float:
    """PHP's `round()`: half away from zero, not half to even."""
    if not math.isfinite(value):
        return value
    if value >= 0:
        return math.floor(value + 0.5)
    return math.ceil(value - 0.5)


def php_int_round(value: float) -> int:
    """`(int) round($value)` -- the exact shape the PHP writer/reader use."""
    rounded = php_round(value)
    return int(rounded) if math.isfinite(rounded) else 0


def php_truthy(value: Any) -> bool:
    """PHP's `!empty($value)`.

    Differs from `bool()` on exactly one input that matters here: the string
    `"0"`, which PHP considers empty and Python considers true.
    """
    if value is None or value is False:
        return False
    if value is True:
        return True
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value != "" and value != "0"
    if isinstance(value, (list, tuple, dict, set)):
        return len(value) > 0
    return True


def is_numeric(value: Any) -> bool:
    """PHP's `is_numeric()`. Booleans are NOT numeric in PHP."""
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        # An integer too long for a float is infinite in PHP, which is not a number to write.
        return math.isfinite(php_float(value))
    if isinstance(value, str):
        return _NUMERIC_RE.match(value) is not None
    return False


def finite_number(value: Any) -> float | None:
    """An attribute or a model value as a finite number, else None: `1e999` is numeric to
    PHP, and infinite."""
    number = php_float(value) if is_numeric(value) else math.inf
    return number if math.isfinite(number) else None


def php_float(value: Any) -> float:
    """PHP's `(float)` cast for the values that reach it here. An integer too long for a
    float is infinite, as PHP reads it."""
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        try:
            return float(value)
        except OverflowError:
            return math.inf if value > 0 else -math.inf
    if isinstance(value, str):
        match = re.match(r"^[ \t\n\r\v\f]*[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", value, re.ASCII)
        return float(match.group(0)) if match else 0.0
    return 0.0


def php_int(value: Any) -> int:
    """PHP's `(int)` cast for a numeric string or number, saturating as PHP does.

    `int(float("1e999"))` raises where PHP answers PHP_INT_MAX, so an attribute in
    an untrusted file must come through here and never through a bare `int()`.
    """
    number = php_float(value)
    if math.isnan(number):
        return 0
    return int(max(-(2.0**63), min(2.0**63 - 1024, number)))


def php_str(value: Any) -> str:
    """PHP's `(string)` cast: null -> "", true -> "1", false -> ""."""
    if value is None or value is False:
        return ""
    if value is True:
        return "1"
    if isinstance(value, str):
        return value
    if isinstance(value, int) and -(2**63) <= value < 2**63:
        return str(value)
    if isinstance(value, (int, float)):  # a larger whole number is a float, as in PHP
        value = php_float(value)
        if not math.isfinite(value):
            return "NAN" if math.isnan(value) else "INF" if value > 0 else "-INF"
        if value == int(value) and abs(value) < 1e15:
            return str(int(value))
        # PHP's default `precision` ini is 14 significant digits.
        return f"{value:.14G}"
    return str(value)


def php_base64_decode(value: str) -> bytes | None:
    """PHP's strict `base64_decode($value, true)`, or None where it returns false.

    Whitespace is skipped and the padding may be left off, both of which Python's
    `validate=True` refuses; anything else outside the alphabet, data after padding,
    and wrong padding are refused by both.
    """
    data = value.translate({32: None, 9: None, 10: None, 13: None})
    body = data.rstrip("=")
    pad = len(data) - len(body)
    if len(body) % 4 == 1 or (pad > 0 and (pad > 2 or len(data) % 4 != 0)) or not data.isascii():
        return None
    try:
        return base64.b64decode(body + "=" * (-len(body) % 4), validate=True)
    except ValueError:
        return None


def php_trim(value: str) -> str:
    return value.strip(PHP_TRIM_CHARS)


def php_rtrim(value: str) -> str:
    return value.rstrip(PHP_TRIM_CHARS)


def is_scalar(value: Any) -> bool:
    """PHP's `is_scalar()`: int, float, string, bool -- and nothing else."""
    return isinstance(value, (int, float, str, bool))


def is_php_int(value: Any) -> bool:
    """PHP's `is_int()` on a decoded JSON value: a whole number of 64 bits. A longer
    one decodes to a float there, so it is not an int here either."""
    return isinstance(value, int) and not isinstance(value, bool) and -(2**63) <= value < 2**63


def is_list(value: Any) -> bool:
    """PHP's `array_is_list()` for the JSON shapes this model uses.

    A JSON array decodes to a Python `list`; a JSON object decodes to a `dict`.
    So "is a list-shaped array" is simply "is a list".
    """
    return isinstance(value, list)


def debug_type(value: Any) -> str:
    """PHP's `get_debug_type()` -- it appears verbatim in validator messages."""
    if value is None:
        return "null"
    if value is True or value is False:
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (list, dict)):
        return "array"
    return type(value).__name__
