"""Bound XML work before tree construction; mirrors PHP Archive/XmlBudget."""

from __future__ import annotations
import re
from ..exceptions import ArchiveRefused
from .tag_limit import _NAME_PATTERN, _ATTRIBUTE_PATTERN

_NAME_END = re.compile(rb"[ \t\r\n/<>\"']")
_CLOSE_END = re.compile(rb"[ \t\r\n><]")
_ATTR_END = re.compile(rb"[ \t\r\n=/<>'\"]")
_RAW_END = re.compile(rb"[ \t\r\n<>]")
_DOUBLE_END = re.compile(rb'["<]')
_SINGLE_END = re.compile(rb"['<]")
_BLANK = re.compile(rb"[ \t\r\n]*+")
_OPEN_TAG = re.compile(
    rb"<(?![!?/])(?P<name>"
    + _NAME_PATTERN
    + rb")(?P<own>(?:"
    + _ATTRIBUTE_PATTERN
    + rb")*+)[ \t\r\n]*+(?P<empty>/)?>"
)
_ATTRIBUTES = re.compile(_ATTRIBUTE_PATTERN)
_STYLE_FILE = re.compile(
    r"(?:^|/)(?:(?:styles|fontTable|numbering|theme[^/]*)\.xml$|theme/[^/]+\.xml$)",
    re.I,
)
_LE = re.compile(rb"((?:[\x00-\x7f]\x00)++)|(?:(?![\x00-\x7f]\x00)[\x00-\xff]{2})++")
_BE = re.compile(rb"((?:\x00[\x00-\x7f])++)|(?:(?!\x00[\x00-\x7f])[\x00-\xff]{2})++")


def _end(pattern: re.Pattern[bytes], text: bytes, at: int) -> int:
    found = pattern.search(text, at)
    return found.start() if found else len(text)


def _blanks(text: bytes, at: int) -> int:
    found = _BLANK.match(text, at)
    return found.end() if found else at


def _markup(xml: bytes) -> bytes | None:
    little = xml.startswith(b"\xff\xfe") or (
        len(xml) >= 4 and xml[0] == 60 and xml[1] == 0 and xml[2] != 0 and xml[3] == 0
    )
    big = xml.startswith(b"\xfe\xff") or (
        len(xml) >= 4 and xml[0] == 0 and xml[1] == 60 and xml[2] == 0 and xml[3] != 0
    )
    if little or big:
        data = xml[2:] if xml.startswith((b"\xff\xfe", b"\xfe\xff")) else xml
        # Possessive runs keep the byte view bounded even for one huge UTF-16 text.
        return (_LE if little else _BE).sub(
            lambda m: m[1].replace(b"\0", b"") if m[1] else b"\x80" * (len(m[0]) // 2),
            data,
        )
    if b"\0" in xml[:4] or xml.startswith(b"\x4c\x6f\xa7\x94"):
        return None
    return xml


class XmlBudget:
    """Internal per-archive counts; cached parts are charged by SourceArchive once."""

    def __init__(self, limits: dict[str, int]) -> None:
        self.limits = limits
        self.structure = 0
        self.styles = 0
        self.attributes = 0
        self.models = 0

    def _over(self, name: str, actual: int) -> None:
        if actual > self.limits[name]:
            raise ArchiveRefused("archive_limit", name, self.limits[name], actual)

    def _element(self, style: bool, model: bool = True) -> None:
        if style:
            self.styles += 1
            if self.styles > self.limits["maxStyles"]:
                self._over("maxStyles", self.styles)
        else:
            self.structure += 1
            if self.structure > self.limits["maxStructureElements"]:
                self._over("maxStructureElements", self.structure)
            if model:
                self.models += 1
                if self.models > self.limits["maxModelElements"]:
                    self._over("maxModelElements", self.models)

    def check(self, xml: bytes, part: str) -> None:
        style_file = _STYLE_FILE.search(part) is not None
        odf_part = part.rsplit("/", 1)[-1] == "content.xml"
        text = _markup(xml)
        if text is None:
            for _ in range((len(xml) + 2) // 3):
                self._element(style_file)
            return
        at = overflow = 0
        stack: list[bytes] = []
        style_depth: int | None = None
        certain = True
        while True:
            opened = text.find(b"<", at)
            if opened < 0:
                break
            kind = text[opened + 1 : opened + 2]
            close = (
                None
                if kind not in (b"!", b"?")
                else (
                    (b"-->", 4)
                    if text.startswith(b"<!--", opened)
                    else (b"]]>", 9)
                    if text.startswith(b"<![CDATA[", opened)
                    else (b"?>", 2)
                    if text.startswith(b"<?", opened)
                    else None
                )
            )
            if close is not None and certain:
                end = text.find(close[0], opened + close[1])
                if end >= 0 and end - opened <= 10000000:
                    at = end + len(close[0])
                    continue
                certain = False
            if kind == b"/":
                start = opened + 2
                end = _end(_CLOSE_END, text, start)
                name = text[start:end]
                if end >= len(text) or text[end] == 60:
                    certain = False
                if overflow > 0:
                    overflow -= 1
                    certain = False
                elif not stack or stack.pop() != name:
                    certain = False
                if (
                    style_depth is not None
                    and len(stack) + overflow <= style_depth
                    and certain
                ):
                    style_depth = None
                at = end
                continue
            if kind in (b"", b"!", b"?"):
                at = opened + 1
                continue
            tag = _OPEN_TAG.match(text, opened)
            if tag is None:
                start = opened + 1
                end = _end(_NAME_END, text, start)
                if end == start:
                    certain = False
                    at = start
                    continue
                name = text[start:end]
                local = name.rsplit(b":", 1)[-1]
                own_style = local in (b"styles", b"automatic-styles")
                self._element(
                    style_file or style_depth is not None or own_style,
                    local in (b"p", b"r", b"tc")
                    or (odf_part and local in (b"h", b"span", b"table-cell", b"a")),
                )
                cursor = end
                closed = empty = False
                while cursor < len(text):
                    cursor = _blanks(text, cursor)
                    if cursor >= len(text) or text[cursor] == 60:
                        break
                    if text[cursor] == 62 or text[cursor : cursor + 2] == b"/>":
                        empty = text[cursor] == 47
                        cursor += 2 if empty else 1
                        closed = True
                        break
                    end = _end(_ATTR_END, text, cursor)
                    if end == cursor:
                        certain = False
                        cursor += 1
                        continue
                    cursor = _blanks(text, end)
                    if text[cursor : cursor + 1] != b"=":
                        certain = False
                        continue
                    self.attributes += 1
                    self._over("maxTotalAttributes", self.attributes)
                    cursor = _blanks(text, cursor + 1)
                    quote = text[cursor : cursor + 1]
                    if quote in (b'"', b"'"):
                        cursor = _end(
                            _DOUBLE_END if quote == b'"' else _SINGLE_END,
                            text,
                            cursor + 1,
                        )
                        if text[cursor : cursor + 1] == quote:
                            cursor += 1
                        else:
                            certain = False
                            break
                    else:
                        certain = False
                        cursor = _end(_RAW_END, text, cursor)
            else:
                name = tag["name"]
                local = name.rsplit(b":", 1)[-1]
                own_style = local in (b"styles", b"automatic-styles")
                self._element(
                    style_file or style_depth is not None or own_style,
                    local in (b"p", b"r", b"tc")
                    or (odf_part and local in (b"h", b"span", b"table-cell", b"a")),
                )
                # Native regex batches avoid Python calls for every attribute.
                # The per-tag guard has already bounded this header. Quotes
                # may contain '=', so count complete attributes, not equals.
                own = tag["own"]
                if own:
                    self.attributes += _ATTRIBUTES.subn(b"", own)[1]
                    self._over(
                        "maxTotalAttributes",
                        min(self.attributes, self.limits["maxTotalAttributes"] + 1),
                    )
                cursor = tag.end()
                closed = True
                empty = tag["empty"] is not None
            if closed and not empty:
                if own_style and style_depth is None:
                    style_depth = len(stack) + overflow
                # Bound the stack without abandoning the remaining count.
                if overflow > 0 or len(stack) >= 257:
                    overflow += 1
                    certain = False
                else:
                    stack.append(name)
            at = max(opened + 1, cursor)
