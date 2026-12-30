"""The one way an XML part of an uploaded file gets parsed. Mirrors PHP `Archive\\PartXml`.

A part carrying a DOCTYPE is refused, because no Office or ODF part has one and an
internal subset is the entry point for entity expansion. A refusal looks exactly like
malformed XML, so each caller keeps its own handling of a part it cannot read.

The check has two halves, and the second is the one that decides:

- `prolog_declares_doctype` looks at the bytes before anything is parsed. It reads
  only the prolog: searching the whole part for the word would refuse legitimate text.
- The parser is then asked: a `TreeBuilder` whose `doctype` callback stops the parse
  the moment expat reports a declaration, before any entity in the body is reached.

Element nesting is limited to `MAX_DEPTH`, counted by that same builder as each element
opens. Expat has no ceiling of its own, so without the count a part nested a hundred
thousand deep would build a tree.
"""

from __future__ import annotations

from typing import Any
from xml.etree import ElementTree as ET


#: The deepest element nesting read, the root counting as 1. PHP and Node refuse at the same depth.
MAX_DEPTH = 257

#: The attribute an `mc:Choice` carries beside its own `Requires`: the namespaces those
#: prefixes name there, a tuple, None for a prefix nothing declares. ElementTree drops
#: prefixes, so nothing after the parse could tell. No XML attribute can have this name.
REQUIRED_NAMESPACES = "\0requires"


class _Refused(Exception):
    """A doctype declaration reached the parser."""


class _TooDeep(Exception):
    """An element opened past `MAX_DEPTH`."""


#: Elements that hold characters and nothing else (see `parse()`'s `flat_text`).
_TEXT_ELEMENTS = frozenset({"t", "delText", "instrText", "delInstrText"})


class _RefusingBuilder(ET.TreeBuilder):
    def __init__(self, flat_text: bool = False) -> None:
        super().__init__()
        self._depth = 0
        self._flat_text = flat_text
        self._text_at = 0  # the depth of the text element being read, 0 outside one
        self._namespaces: dict[str, list[str]] = {}

    def start_ns(self, prefix: str, uri: str) -> None:
        self._namespaces.setdefault(prefix, []).append(uri)

    def end_ns(self, prefix: str) -> None:
        self._namespaces[prefix].pop()

    def start(self, tag: Any, attrs: dict[Any, Any]) -> Any:
        self._depth += 1
        if self._depth > MAX_DEPTH:
            raise _TooDeep
        if self._text_at:
            return None  # its characters go to the text element around it, once
        if self._flat_text and tag.rpartition("}")[2] in _TEXT_ELEMENTS:
            self._text_at = self._depth
        if "Requires" in attrs and tag.endswith("Choice"):
            named = (self._namespaces.get(prefix) for prefix in attrs["Requires"].split())
            attrs[REQUIRED_NAMESPACES] = tuple(uris[-1] if uris else None for uris in named)
        return super().start(tag, attrs)

    def end(self, tag: Any) -> Any:
        self._depth -= 1
        if self._text_at:
            if self._depth >= self._text_at:
                return None
            self._text_at = 0
        return super().end(tag)

    @property
    def comment(self) -> Any:
        """Not there: a builder told of comments (or of processing instructions) joins the
        text around each one to all the text before it."""
        raise AttributeError

    pi = comment

    def doctype(self, name: str, pubid: str | None, system: str | None) -> None:
        raise _Refused


def _parse(raw: bytes, flat_text: bool = False) -> ET.Element:
    parser = ET.XMLParser(target=_RefusingBuilder(flat_text))
    parser.feed(raw)
    return parser.close()


def _bytes(xml: bytes | str) -> bytes:
    return xml.encode("utf-8", "replace") if isinstance(xml, str) else xml


def parse(xml: bytes | str | None, flat_text: bool = False) -> ET.Element | None:
    """The part's root element, or None when absent, empty, malformed, nested too deep or refused.

    With `flat_text`, a text element (`w:t`, `w:instrText` ...) holding elements is reduced to
    its text: text elements nested in each other would give the same characters again at every
    level. For reading a document only: a part that is checked is looked at whole."""
    if xml is None or xml == b"" or xml == "" or prolog_declares_doctype(xml):
        return None
    try:
        return _parse(_bytes(xml), flat_text)
    except (_Refused, _TooDeep, ET.ParseError, ValueError, LookupError):
        return None


def declares_doctype(xml: bytes | str) -> bool:
    """Whether a part declares a DOCTYPE. Malformed XML does not, however it fails."""
    if xml == b"" or xml == "":
        return False
    if prolog_declares_doctype(xml):
        return True
    try:
        _parse(_bytes(xml))
    except _Refused:
        return True
    except (_TooDeep, ET.ParseError, ValueError, LookupError):
        return False
    return False


def refused(xml: bytes | str) -> bool:
    """Whether a part is refused, as opposed to merely malformed or fine: it declares a
    DOCTYPE, it is in an encoding the parser cannot read, or it nests past `MAX_DEPTH`."""
    if xml == b"" or xml == "":
        return False
    if prolog_declares_doctype(xml):
        return True
    try:
        _parse(_bytes(xml))
    except (_Refused, _TooDeep, ValueError, LookupError):
        return True
    except ET.ParseError:
        return False
    return False


def prolog_declares_doctype(xml: bytes | str) -> bool:
    """Whether a DOCTYPE comes before the root element, for what a walk can read."""
    text = xml.decode("latin-1") if isinstance(xml, bytes) else xml
    if "\0" in text[:4]:
        text = text.replace("\0", "")
    at = 0
    for bom in ("\xef\xbb\xbf", "\xff\xfe", "\xfe\xff", "﻿", "��", "�"):
        if text.startswith(bom):
            at = len(bom)
            break
    while True:
        while at < len(text) and text[at] in " \t\r\n":
            at += 1
        if text.startswith("<?", at):
            close = "?>"
        elif text.startswith("<!--", at):
            close = "-->"
        else:
            return text[at : at + 9].upper() == "<!DOCTYPE"
        end = text.find(close, at)
        if end < 0:
            return False
        at = end + len(close)
