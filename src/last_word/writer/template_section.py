"""The limits a header or footer's content is held to. Mirrors the constants and
`looksLike()` of PHP `Writer/TemplateSection.php`; carrying a template's section
(PHP's `template` write option) is not in this port.

A header is where a customer's letterhead lives, so its pictures are checked the same
way whether they come from a model or from a file: the bytes must start the way the
declared format starts, under a cap per picture and a cap across the bands.
"""

from __future__ import annotations

#: Largest header/footer XML part read as blocks. A letterhead's is a few KiB.
PART_LIMIT = 2097152

#: Largest single media file in a header or footer.
MEDIA_LIMIT = 16777216

#: Largest total of media across the headers and footers.
MEDIA_TOTAL_LIMIT = 33554432


def looks_like(ext: str, data: bytes) -> bool:
    """Whether bytes start as the named format does (`png`, `jpeg`, `jpg`)."""
    if ext == "png":
        return data.startswith(bytes((0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A)))
    if ext in ("jpeg", "jpg"):
        return data.startswith(bytes((0xFF, 0xD8, 0xFF)))
    return False
