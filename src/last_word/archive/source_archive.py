"""Bounded, immutable reader input: a ZIP validated before anything is parsed.

Mirrors PHP `LastWord\\Archive\\SourceArchive` and Node `src/zip/source-archive.ts`
check for check, with the same limits and the same `ArchiveRefused` reason codes.
Like Node, it inflates itself (stdlib `zlib`) rather than through `zipfile`,
because the inflater must be bounded by the DECLARED size: a header that lies
about a part's size can then never produce more than one byte past the lie.

Nothing is extracted and nothing touches the filesystem.
"""

from __future__ import annotations

import struct
import zlib
from typing import Any

from ..exceptions import ArchiveRefused
from . import tag_limit
from .xml_budget import XmlBudget

DEFAULTS: dict[str, int] = {
    "maxArchiveBytes": 67108864,
    "maxEntries": 16384,
    "maxPartBytes": 67108864,
    "maxExpandedBytes": 268435456,
    "maxCompressionRatio": 1000,
    # On one XML element, namespace declarations included.
    "maxAttributes": 256,
    # The namespace declarations in scope, added up over the elements and attributes of a file.
    "maxNamespaceLookups": 250_000_000,
    "maxStructureElements": 2_000_000,
    "maxStyles": 100_000,
    "maxTotalAttributes": 2_500_000,
    "maxModelElements": 400_000,
}


class SourceArchive:
    """@internal -- a verified archive: its original bytes, parts and raw records."""

    def __init__(self, original: bytes, parts: dict[str, bytes], records: list[dict[str, Any]], comment: bytes,
                 limits: dict[str, int]) -> None:
        self._original = original
        self._parts = parts
        self._records = records
        self._comment = comment
        self._limits = limits
        self._lookups = 0  # namespace lookups, of the parts checked
        self._checked: set[str] = set()
        self._budget = XmlBudget(limits)

    @classmethod
    def open(cls, data: bytes, limits: dict[str, Any] | None = None) -> SourceArchive:
        bounds = _limits(limits or {})
        data = bytes(data)
        if len(data) > bounds["maxArchiveBytes"]:
            raise ArchiveRefused("archive_limit", "maxArchiveBytes", bounds["maxArchiveBytes"], len(data))
        records, comment = _index(data, bounds)
        parts: dict[str, bytes] = {}
        for record in records:
            packed = data[record["start"]:record["start"] + record["compressed"]]
            if record["method"] == 0:
                payload = packed
            else:
                try:
                    inflater = zlib.decompressobj(-15)
                    # The extra byte detects a forged size without an unbounded allocation.
                    payload = inflater.decompress(packed, record["size"] + 1)
                    if len(payload) <= record["size"] and not inflater.eof:
                        payload += inflater.flush(record["size"] + 1 - len(payload))
                    if not inflater.eof:
                        raise ArchiveRefused("archive_corrupt")
                except zlib.error:
                    raise ArchiveRefused("archive_corrupt") from None
            if len(payload) != record["size"] or zlib.crc32(payload) != record["crc"]:
                raise ArchiveRefused("archive_corrupt")
            parts[record["name"]] = payload
        return cls(data, parts, records, comment, bounds)

    def names(self) -> list[str]:
        return list(self._parts)

    def read(self, name: str) -> bytes | None:
        """A part to be parsed as XML, or None when there is none. Raises `ArchiveRefused`
        past `maxAttributes` or `maxNamespaceLookups`."""
        part = self._parts.get(name)
        if part is not None and name not in self._checked:
            self._lookups = tag_limit.check(part, self._limits["maxAttributes"], self._limits["maxNamespaceLookups"], self._lookups)
            self._budget.check(part,name)
            self._checked.add(name)
        return part

    def raw(self, name: str) -> bytes | None:
        """A part that nothing parses, such as a picture."""
        return self._parts.get(name)

    def to_bytes(self) -> bytes:
        return self._original

    def entries(self) -> list[dict[str, Any]]:
        """Verified member records in central-directory order: where each local
        record starts and ends in `to_bytes()` (data descriptor included), and
        where its central record sits. Lets a caller copy a member as raw bytes,
        which is what keeps a part byte-identical without re-encoding it."""
        return [dict(record) for record in self._records]

    def comment(self) -> bytes:
        """The archive comment, verbatim."""
        return self._comment


def _limits(limits: dict[str, Any]) -> dict[str, int]:
    for key, value in limits.items():
        # bool is an int in Python and is not one in PHP: refused, as there.
        if key not in DEFAULTS or isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ArchiveRefused("archive_limits")
    return {**DEFAULTS, **limits}


def _bounds(data: bytes, at: int, size: int, end: int | None = None) -> None:
    if at < 0 or size < 0 or at + size > (len(data) if end is None else end) or at + size > len(data):
        raise ArchiveRefused("archive_corrupt")


def _u16(data: bytes, at: int) -> int:
    _bounds(data, at, 2)
    return struct.unpack_from("<H", data, at)[0]


def _u32(data: bytes, at: int) -> int:
    _bounds(data, at, 4)
    return struct.unpack_from("<I", data, at)[0]


def _u64(data: bytes, at: int) -> int:
    low, high = _u32(data, at), _u32(data, at + 4)
    if high > 0x1FFFFF:
        raise ArchiveRefused("archive_corrupt")
    return low + high * 4294967296


def _directory(data: bytes, end: int) -> tuple[int, int, int]:
    count, size, directory = _u16(data, end + 10), _u32(data, end + 12), _u32(data, end + 16)
    if _u16(data, end + 4) != 0 or _u16(data, end + 6) != 0:
        raise ArchiveRefused("archive_unsupported")
    if end >= 20 and _u32(data, end - 20) == 0x07064B50:
        locator = end - 20
        if _u32(data, locator + 4) != 0 or _u32(data, locator + 16) != 1:
            raise ArchiveRefused("archive_unsupported")
        record = _u64(data, locator + 8)
        _bounds(data, record, 56, locator)
        length = _u64(data, record + 4)
        if _u32(data, record) != 0x06064B50 or length < 44 or record + 12 + length != locator:
            raise ArchiveRefused("archive_corrupt")
        if _u16(data, record + 14) > 45 or _u32(data, record + 16) != 0 or _u32(data, record + 20) != 0:
            raise ArchiveRefused("archive_unsupported")
        actual = [_u64(data, record + offset) for offset in (24, 32, 40, 48)]
        for i, value in enumerate((_u16(data, end + 8), count, size, directory)):
            if value != (0xFFFF if i < 2 else 0xFFFFFFFF) and value != actual[i]:
                raise ArchiveRefused("archive_corrupt")
        if actual[0] != actual[1] or actual[3] + actual[2] != record:
            raise ArchiveRefused("archive_corrupt")
        return actual[1], actual[3], record
    if (_u16(data, end + 8) != count or count == 0xFFFF or size == 0xFFFFFFFF
            or directory == 0xFFFFFFFF or directory + size != end):
        raise ArchiveRefused("archive_corrupt")
    return count, directory, end


def _index(data: bytes, limits: dict[str, int]) -> tuple[list[dict[str, Any]], bytes]:
    length = len(data)
    end = None
    for at in range(length - 22, max(0, length - 65557) - 1, -1):
        if (data[at:at + 4] == b"PK\x05\x06" and at + 22 + _u16(data, at + 20) == length
                and (_u32(data, at + 16) + _u32(data, at + 12) == at
                     or (at >= 20 and _u32(data, at - 20) == 0x07064B50))):
            end = at
            break
    if end is None:
        raise ArchiveRefused("archive_corrupt")
    count, directory, directory_end = _directory(data, end)
    if count > limits["maxEntries"]:
        raise ArchiveRefused("archive_limit", "maxEntries", limits["maxEntries"], count)
    if directory_end - directory < count * 46:
        raise ArchiveRefused("archive_corrupt")
    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    regions: list[tuple[int, int]] = []
    expanded = 0
    at = directory
    for _ in range(count):
        _bounds(data, at, 46, directory_end)
        if _u32(data, at) != 0x02014B50:
            raise ArchiveRefused("archive_corrupt")
        version, flags, method, crc = _u16(data, at + 6), _u16(data, at + 8), _u16(data, at + 10), _u32(data, at + 16)
        name_length, extra_length, comment_length = _u16(data, at + 28), _u16(data, at + 30), _u16(data, at + 32)
        if (flags & ~0x080E) != 0 or method not in (0, 8) or (method == 0 and (flags & 6) != 0) or version > 45:
            raise ArchiveRefused("archive_unsupported")
        _bounds(data, at + 46, name_length + extra_length + comment_length, directory_end)
        raw_name = data[at + 46:at + 46 + name_length]
        name = _name(raw_name, flags)
        if name in seen:
            raise ArchiveRefused("archive_duplicate")
        seen.add(name)
        central64 = _extra(data, at + 46 + name_length, extra_length)
        values = [_u32(data, at + 24), _u32(data, at + 20), _u32(data, at + 42), _u16(data, at + 34)]
        offset = 0
        for key, value in enumerate(values):
            if value == (0xFFFF if key == 3 else 0xFFFFFFFF):
                if central64 is None or version < 45:
                    raise ArchiveRefused("archive_corrupt")
                width = 4 if key == 3 else 8
                _bounds(central64, offset, width)
                values[key] = _u32(central64, offset) if width == 4 else _u64(central64, offset)
                offset += width
        if central64 is not None and offset != len(central64):
            raise ArchiveRefused("archive_corrupt")
        size, compressed, local, disk = values
        if disk != 0:
            raise ArchiveRefused("archive_unsupported")
        expanded += size
        if expanded > 9007199254740991:
            raise ArchiveRefused("archive_corrupt")
        if size > limits["maxPartBytes"]:
            raise ArchiveRefused("archive_limit", "maxPartBytes", limits["maxPartBytes"], size)
        if expanded > limits["maxExpandedBytes"]:
            raise ArchiveRefused("archive_limit", "maxExpandedBytes", limits["maxExpandedBytes"], expanded)
        if size > max(1, compressed) * limits["maxCompressionRatio"]:
            divisor = max(1, compressed)
            raise ArchiveRefused("archive_limit", "maxCompressionRatio", limits["maxCompressionRatio"], (size + divisor - 1) // divisor)
        if method == 0 and compressed != size:
            raise ArchiveRefused("archive_corrupt")
        _bounds(data, local, 30, directory)
        if (_u32(data, local) != 0x04034B50 or _u16(data, local + 4) != version
                or _u16(data, local + 6) != flags or _u16(data, local + 8) != method):
            raise ArchiveRefused("archive_corrupt")
        local_name, local_extra = _u16(data, local + 26), _u16(data, local + 28)
        start = local + 30 + local_name + local_extra
        _bounds(data, local + 30, local_name + local_extra + compressed, directory)
        if data[local + 30:local + 30 + local_name] != raw_name:
            raise ArchiveRefused("archive_corrupt")
        local64 = _extra(data, local + 30 + local_name, local_extra)
        if local64 is not None and (len(local64) != 16 or version < 45):
            raise ArchiveRefused("archive_corrupt")
        streamed = (flags & 8) != 0
        for field, expected in ((14, crc), (18, compressed), (22, size)):
            value = _u32(data, local + field)
            if field != 14 and value == 0xFFFFFFFF:
                if local64 is None:
                    raise ArchiveRefused("archive_corrupt")
                value = _u64(local64, 0 if field == 22 else 8)
            if value != expected and not (streamed and value == 0):
                raise ArchiveRefused("archive_corrupt")
        if local64 is not None:
            for field, expected in ((0, size), (8, compressed)):
                value = _u64(local64, field)
                if value != expected and not (streamed and value == 0):
                    raise ArchiveRefused("archive_corrupt")
        finish = start + compressed
        if streamed:
            finish = _descriptor(data, finish, directory, crc, compressed, size, local64 is not None or central64 is not None)
        records.append({
            "name": name, "size": size, "crc": crc, "compressed": compressed, "start": start,
            "local": local, "finish": finish, "central": at,
            "centralLength": 46 + name_length + extra_length + comment_length,
            "flags": flags, "method": method, "localExtra": local_extra,
        })
        regions.append((local, finish))
        at += 46 + name_length + extra_length + comment_length
    if at != directory_end:
        raise ArchiveRefused("archive_corrupt")
    previous = 0
    for region_start, region_finish in sorted(regions):
        if region_start < previous:
            raise ArchiveRefused("archive_corrupt")
        previous = region_finish
    return records, data[end + 22:end + 22 + _u16(data, end + 20)]


def _name(raw: bytes, flags: int) -> str:
    """The checks PHP makes, in PHP's order: invalid UTF-8 is a path refusal
    before a high byte without the UTF-8 flag is an unsupported one."""
    try:
        name = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ArchiveRefused("archive_path") from None
    if name == "" or name.startswith("/") or chr(92) in name or ":" in name:
        raise ArchiveRefused("archive_path")
    for byte in raw:
        if byte < 32 or byte == 127:
            raise ArchiveRefused("archive_path")
        if byte > 127 and (flags & 0x0800) == 0:
            raise ArchiveRefused("archive_unsupported")
    for part in (name[:-1] if name.endswith("/") else name).split("/"):
        if part in ("", ".", ".."):
            raise ArchiveRefused("archive_path")
    return name


def _extra(data: bytes, start: int, length: int) -> bytes | None:
    finish = start + length
    zip64 = None
    while start < finish:
        _bounds(data, start, 4, finish)
        ident, size = _u16(data, start), _u16(data, start + 2)
        _bounds(data, start + 4, size, finish)
        if ident == 0x9901:
            raise ArchiveRefused("archive_unsupported")
        if ident == 1:
            if zip64 is not None:
                raise ArchiveRefused("archive_corrupt")
            zip64 = data[start + 4:start + 4 + size]
        start += 4 + size
    return zip64


def _same64(data: bytes, at: int, value: int) -> bool:
    return _u32(data, at) == value % 4294967296 and _u32(data, at + 4) == value // 4294967296


def _descriptor(data: bytes, at: int, end: int, crc: int, compressed: int, size: int, zip64: bool) -> int:
    length = 20 if zip64 else 12
    for prefix in (0, 4):
        if (at + prefix + length <= end and (prefix == 0 or _u32(data, at) == 0x08074B50)
                and _u32(data, at + prefix) == crc
                and (_same64(data, at + prefix + 4, compressed) if zip64 else _u32(data, at + prefix + 4) == compressed)
                and (_same64(data, at + prefix + 12, size) if zip64 else _u32(data, at + prefix + 8) == size)):
            return at + prefix + length
    raise ArchiveRefused("archive_corrupt")
