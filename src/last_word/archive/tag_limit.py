"""Refuses a part that would keep a parser busy, before it is parsed. This package reads such
a part quickly; the parser under the PHP package does not. One file gets one answer in all of
them. Two things take that parser time out of proportion to a part's length:

- the attributes of ONE element, each of which is compared with all the others;
- names times namespace declarations: for the name of each element and of each prefixed
  attribute the declarations in scope are looked through. What is limited is that work, the
  declarations in scope added up over the elements and attributes.

What counts is what that parser does, on malformed parts too, because it goes on after most
errors. The attribute count therefore does not follow the markup from tag to tag, where one
thing read differently hides all that comes after. Every `<` is taken by itself: an attribute
cannot hold a `<`, so a tag with too many is a long run without one, and what is taken from it
is one well-formed attribute after another. Only a tag found that way is looked at in its
place, and it is let through when it is certainly text: in a comment, a CDATA section or a
processing instruction, with nothing malformed before it. The namespace count does follow the
markup, and from the first thing that is not certain takes every declaration as in scope
everywhere.

Dark Slide and Last Word carry the same file; the two are meant to stay the same. Only
`_refuse()` belongs to the package. Mirrors PHP `Archive\\TagLimit`.
"""

from __future__ import annotations

import re

from ..exceptions import ArchiveRefused

_NAME_PATTERN = rb"[^ \t\r\n=<>\"'/]++"
_ATTRIBUTE_PATTERN = rb"[ \t\r\n]++" + _NAME_PATTERN + rb"[ \t\r\n]*+=[ \t\r\n]*+(?:\"[^\"<]*+\"|'[^'<]*+')"
_NAME = re.compile(_NAME_PATTERN)
_ATTRIBUTE = re.compile(_ATTRIBUTE_PATTERN)
_OTHER_ATTRIBUTE = rb"(?:(?![ \t\r\n]++xmlns)" + _ATTRIBUTE_PATTERN + rb")"
_TAG = re.compile(
    rb"<(?:/" + _NAME_PATTERN + rb"|(?![!?])" + _NAME_PATTERN + rb"(?P<own>(?:" + _ATTRIBUTE_PATTERN + rb")*+)(?:[ \t\r\n]*+(?P<empty>/))?)[ \t\r\n]*+>"
)
#: Text, and elements with nothing but text in them that declare no namespace: the scope after it is the one before.
_PLAIN_RUN = re.compile(
    rb"(?:[^<]++|<(?![!?/])" + _NAME_PATTERN + _OTHER_ATTRIBUTE + rb"*+[ \t\r\n]*+(?:/[ \t\r\n]*+>|>[^<]*+</" + _NAME_PATTERN + rb"[ \t\r\n]*+>))++"
)
#: One match for each attribute that declares a namespace, with the others before it.
_DECLARATIONS = re.compile(_OTHER_ATTRIBUTE + rb"*+" + _ATTRIBUTE_PATTERN)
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


#: Deeper than the PHP package's parser goes; elements in elements are not followed further.
_DEEPEST = 300

#: A shorter part is not worth a look.
_SHORT = 1280

#: A part whose names times declarations are fewer than this is not followed; that product is its count.
_FEW = 100_000


def check(xml: bytes, max_attributes: int, max_lookups: int, lookups: int = 0) -> int:
    """The namespace lookups of a file: `lookups`, those of its parts checked before, and this
    part's. Raises `ArchiveRefused`: `archive_limit` past `max_attributes` on one element or
    `max_lookups` in the file, `archive_unsupported` for a part in an encoding this cannot read."""
    if len(xml) <= min(_SHORT, _SHORTEST * max_attributes):
        return lookups
    text = _ascii_text(xml)
    if text is None:
        raise _refuse()
    count = _attributes_past(text, max_attributes)
    if count is not None:
        raise _refuse("maxAttributes", max_attributes, count)
    lookups += _lookups(text)
    if lookups > max_lookups:
        raise _refuse("maxNamespaceLookups", max_lookups, lookups)
    return lookups


def _refuse(limit: str | None = None, maximum: int = 0, actual: int = 0) -> ArchiveRefused:
    """One limit exceeded, or without one an encoding this cannot read."""
    if limit is None:
        return ArchiveRefused("archive_unsupported", detail="a part is in an encoding that these files do not use")
    return ArchiveRefused("archive_limit", limit, maximum, actual)


def _lookups(text: bytes) -> int:
    """The namespace declarations in scope, added up over the elements and attributes: at every
    `<` that begins no end tag and every `=`, wherever it stands. Never fewer than there are."""
    length = len(text)
    quick = text.count(b"xmlns") * _names(text, 0, length)
    if quick <= _FEW:
        return quick
    lookups = 0
    last = text.rfind(b"xmlns")  # past it the scope only shrinks
    scope = 0  # the declarations in scope
    around: list[int] = []  # the same for each element around this place
    at = 0
    while at < length:
        if at > last:
            return lookups + scope * _names(text, at, length)
        run = _PLAIN_RUN.match(text, at)
        if run is not None:
            lookups += scope * _names(text, at, run.end()) if scope else 0
            at = run.end()
            continue
        end = _text_end(text, at)
        if end is not None:
            lookups += scope * _names(text, at, end)
            at = end
            continue
        tag = _TAG.match(text, at)
        closing = text.startswith(b"</", at)
        if tag is None or (not around if closing else len(around) >= _DEEPEST):
            return lookups + (scope + text.count(b"xmlns", at)) * _names(text, at, length)
        end = tag.end()
        if closing:
            scope = around.pop()
        else:
            inside = scope
            declaration = _DECLARATIONS.match(text, tag.start("own"), tag.end("own"))
            while declaration is not None:
                inside += 1
                declaration = _DECLARATIONS.match(text, declaration.end(), tag.end("own"))
            lookups += inside * _names(text, at, end)
            if tag["empty"] is None:
                around.append(scope)
                scope = inside
        at = end
    return lookups


def _names(text: bytes, start: int, end: int) -> int:
    """At least the elements and attributes that begin between two places."""
    return text.count(b"<", start, end) - text.count(b"</", start, end) + text.count(b"=", start, end)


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
        end = _text_end(text, at)
        if end is not None and end > tag:
            return end
        if end is None:
            whole = _TAG.match(text, at)
            if whole is None:
                return None
            end = whole.end()
        at = end
    return None


def _text_end(text: bytes, at: int) -> int | None:
    """Where the comment, CDATA section or instruction that begins at `at` ends; None when none
    does, or when that is not certain."""
    if text.startswith(b"<!--", at):
        start, close = 4, b"-->"
    elif text.startswith(b"<![CDATA[", at):
        start, close = 9, b"]]>"
    elif _INSTRUCTION.match(text, at) is not None:
        start, close = 2, b"?>"
    else:
        return None
    end = text.find(close, at + start)
    return None if end < 0 or end - at > _LONGEST_TEXT else end + len(close)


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
