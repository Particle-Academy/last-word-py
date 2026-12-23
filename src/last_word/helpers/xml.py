"""Tiny XML-escaping helpers -- the mirror of PHP's `LastWord\\Helpers\\Xml`.

The writer builds XML by **string concatenation**, not by serialising an
`ElementTree`. That is not laziness: byte-parity with the PHP engine is this
port's acceptance test, and `ElementTree.tostring` reorders nothing reliably,
picks its own self-closing style, emits its own namespace prefixes and escapes a
different character set. It cannot reproduce the reference bytes. Verbose
WordprocessingML is also far clearer as a template than as a tree of
`SubElement` calls, which is why all three engines write it this way.
"""

from __future__ import annotations

import re

#: What no XML 1.0 part may hold, escaped or not: control characters but for tab and line
#: ends, half a surrogate pair, and the two noncharacters.
_FORBIDDEN = re.compile("[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")

#: The same without the two that part the words either side of them, a vertical tab and a form
#: feed; and a run of those between two words.
_FORBIDDEN_IN_WORDS = re.compile("[^\t\n\x0b\x0c\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
_PARTING = re.compile(r"(?<=[^ \t\n\r\x0b\x0c])[\x0b\x0c]+(?=[^ \t\n\r\x0b\x0c])")


def allowed(s: str) -> str:
    """Text without the characters XML cannot hold. A vertical tab or a form feed between two
    words becomes a space, so they stay two."""
    if "\x0b" in s or "\x0c" in s:
        s = _PARTING.sub(" ", _FORBIDDEN_IN_WORDS.sub("", s))
    return _FORBIDDEN.sub("", s)


def text(s: str) -> str:
    """Escape for XML text content, less the characters XML cannot hold.

    This and `attr()` are the only escaping there is: one forbidden character anywhere
    makes a whole part unreadable, so they go here (`allowed()`), whatever the caller checked.

    Mirrors `htmlspecialchars($s, ENT_XML1 | ENT_COMPAT, 'UTF-8')`: `&`, `<`,
    `>` and `"` -- and deliberately NOT `'`, which ENT_COMPAT leaves alone.
    `&` goes first or the ampersands of the other replacements get re-escaped.
    """
    return (
        allowed(s)
        .replace("&", "&amp;")
        .replace('"', "&quot;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def attr(s: str) -> str:
    """Escape for XML attribute values.

    Mirrors `htmlspecialchars($s, ENT_XML1 | ENT_QUOTES, 'UTF-8')` -- the same
    set as `text()` plus `'`, which in XML1 mode becomes `&apos;` (in HTML mode
    PHP would emit `&#039;`; the difference is visible in output bytes).
    """
    return text(s).replace("'", "&apos;")


def declaration(standalone: bool = True) -> str:
    """The XML declaration at the top of every DOCX part."""
    sa = ' standalone="yes"' if standalone else ""
    return f'<?xml version="1.0" encoding="UTF-8"{sa}?>\n'
