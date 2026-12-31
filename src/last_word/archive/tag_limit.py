"""Refuses a part with too many attributes on one element, before it is parsed. This
package reads such a part quickly; the parser under the PHP package takes time that grows
with the square of their number. One file gets one answer in all of them.

What counts is what that parser does, on malformed parts too, because it goes on after
most errors. So this does not follow the markup from tag to tag, where one thing read
differently hides all that comes after. Every `<` is taken by itself: an attribute cannot
hold a `<`, so a tag with too many is a long run without one, and what is taken from it is
one well-formed attribute after another. Only a tag found that way is looked at in its
place, and it is let through when it is certainly text: in a comment, a CDATA section or a
processing instruction, with nothing malformed before it.

Dark Slide and Last Word carry the same file; the two are meant to stay the same. Mirrors
PHP `Archive\\TagLimit`.
"""

from __future__ import annotations

import re

from ..exceptions import ArchiveRefused

_NAME_PATTERN = rb"[^ \t\r\n=<>\"'/]++"
_ATTRIBUTE_PATTERN = rb"[ \t\r\n]++" + _NAME_PATTERN + rb"[ \t\r\n]*+=[ \t\r\n]*+(?:\"[^\"<]*+\"|'[^'<]*+')"
_NAME = re.compile(_NAME_PATTERN)
_ATTRIBUTE = re.compile(_ATTRIBUTE_PATTERN)
_TAG = re.compile(
    rb"<(?:/" + _NAME_PATTERN + rb"|(?![!?])" + _NAME_PATTERN + rb"(?:" + _ATTRIBUTE_PATTERN + rb")*+(?:[ \t\r\n]*+/)?)[ \t\r\n]*+>"
)
_INSTRUCTION = re.compile(rb"<\?[A-Za-z_]")
_DECLARATION = re.compile(
    rb"<\?xml[ \t\r\n]+version[ \t\r\n]*=[ \t\r\n]*(?:\"[0-9.]+\"|'[0-9.]+')"
    rb"(?:[ \t\r\n]+encoding[ \t\r\n]*=[ \t\r\n]*([\"'])([A-Za-z0-9._:-]+)\1)?"
    rb"(?:[ \t\r\n]+standalone[ \t\r\n]*=[ \t\r\n]*([\"'])(?:yes|no)\3)?[ \t\r\n]*\?>"
)

#: Encodings whose bytes below 64 are the characters they are in ASCII, wherever they stand.
_ASCII_BASED = re.compile(
    rb"utf-?8|utf-?16|us-ascii|ascii|iso-?8859-[0-9]+|latin[0-9]|(?:windows-|cp)125[0-9]|koi8-[a-z]+"
    rb"|shift_jis|sjis|gbk|gb2312|gb18030|big5|euc-[a-z]+",
    re.IGNORECASE,
)

#: An attribute with the blank before it takes this many characters at least: ` a=""`.
_SHORTEST = 5

#: The PHP package's parser gives up on a longer comment, CDATA section or instruction, and
#: reads on inside it.
_LONGEST_TEXT = 10_000_000


def check(xml: bytes, limit: int) -> None:
    """Raises `ArchiveRefused`: `archive_limit` past `limit` attributes, `archive_unsupported`
    for a part that could hold as many in an encoding this cannot read."""
    if len(xml) <= _SHORTEST * limit:
        return
    text = _ascii_text(xml)
    if text is None:
        raise ArchiveRefused("archive_unsupported", detail="a part is in an encoding that these files do not use")
    count = _attributes_past(text, limit)
    if count is not None:
        raise ArchiveRefused("archive_limit", "maxAttributes", limit, count)


def _attributes_past(text: bytes, limit: int) -> int | None:
    """The attributes of the first tag with more than `limit`, or None."""
    long = _SHORTEST * limit
    read = 0  # how far the markup was followed
    following = text.find(b"<")
    while following >= 0 and len(text) - following > long:
        tag, following = following, text.find(b"<", following + 1)
        end = len(text) if following < 0 else following
        if end - tag - 1 < long or text[tag + 1] in b"!?/" or tag < read:
            continue
        name = _NAME.match(text, tag + 1)
        at = tag + 1 if name is None else name.end()
        count = 0
        while (attribute := _ATTRIBUTE.match(text, at)) is not None:
            count += 1
            at = attribute.end()
        if count > limit:
            around = _text_around(text, read, tag)
            if around is None:
                return count
            read = around
    return None


def _text_around(text: bytes, at: int, tag: int) -> int | None:
    """Where the comment, CDATA section or instruction that holds the `<` at `tag` ends,
    following the markup from `at`; None when none does, or when that is not certain."""
    while 0 <= (at := text.find(b"<", at)) < tag:
        if text.startswith(b"<!--", at):
            start, close = 4, b"-->"
        elif text.startswith(b"<![CDATA[", at):
            start, close = 9, b"]]>"
        elif _INSTRUCTION.match(text, at) is not None:
            start, close = 2, b"?>"
        else:
            whole = _TAG.match(text, at)
            if whole is None:
                return None
            at = whole.end()
            continue
        end = text.find(close, at + start)
        if end < 0 or end - at > _LONGEST_TEXT:
            return None
        at = end + len(close)
        if at > tag:
            return at
    return None


def _ascii_text(xml: bytes) -> bytes | None:
    """The part with its markup in ASCII bytes, or None when a parser may read it as something
    else than is seen here."""
    encodings = _ASCII_BASED
    if xml.startswith(b"\xff\xfe") or (xml[:2] == b"<\0" and xml[2] != 0 and xml[3] == 0):
        text = xml.decode("utf-16-le", "replace").encode("utf-8", "replace")
        encodings = re.compile(rb"utf-?(?:8|16(?:le)?)", re.IGNORECASE)
    elif xml.startswith(b"\xfe\xff") or (xml[:2] == b"\0<" and xml[2] == 0 and xml[3] != 0):
        text = xml.decode("utf-16-be", "replace").encode("utf-8", "replace")
        encodings = re.compile(rb"utf-?(?:8|16(?:be)?)", re.IGNORECASE)
    elif b"\0" in xml[:4] or xml.startswith(b"\x4c\x6f\xa7\x94"):
        # A NUL here is UTF-32, and this is `<?xml` in EBCDIC, which some parsers know by sight.
        return None
    else:
        text = xml
    if encodings is not _ASCII_BASED:
        text = text.replace(b"\0", b"")
    text = text.removeprefix(b"\xef\xbb\xbf")
    if re.match(rb"<\?xml[ \t\r\n]", text) is None:
        return text
    declared = _DECLARATION.match(text)
    if declared is None:
        return None
    return text if declared.group(2) is None or encodings.fullmatch(declared.group(2)) is not None else None
