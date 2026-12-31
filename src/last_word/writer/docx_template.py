"""A `.dotx` / `.docx` opened for the parts that carry its LOOK. Mirrors PHP
`Writer/DocxTemplate.php`.

Taken: `word/styles.xml`, with `word/theme/theme1.xml`, because a style saying "the major
heading font, accent 1" resolves against whatever theme is in the package; and, only when
asked for, the section (`TemplateSection`). Never taken: the body, `word/numbering.xml`
(our lists name numbering ids we define) and `word/settings.xml` (revision history, which
would make output depend on a template's editing past).

The styles are passed through as bytes. The one thing read out of them is WHICH style ids
they define, so the writer can supply the ones it needs and the template lacks.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from ..archive import part_xml
from ..archive.source_archive import DEFAULTS, SourceArchive
from ..exceptions import ArchiveRefused, TemplateException
from .template_section import KINDS, TemplateSection, checked

#: What `template_parts` may name. `styles` brings the theme with it.
PARTS = ("styles", "headers", "footers", "page")

#: The largest template file read.
_MAX_BYTES = 67108864


class DocxTemplate:
    """An opened template. Build one with `open()`."""

    def __init__(
        self, styles: bytes | None, theme: bytes | None, section: TemplateSection | None, style_ids: set[str] | None = None
    ) -> None:
        self._styles = styles
        self._style_ids = style_ids or set()
        #: `word/theme/theme1.xml`, or None when its styles were not taken or it has none.
        self.theme = theme
        #: The letterhead, or None when no part of it was asked for.
        self.section = section

    @classmethod
    def open(
        cls, template: Any, parts: Any = None, first_page_only: Any = False, max_attributes: int = DEFAULTS["maxAttributes"]
    ) -> DocxTemplate | None:
        """The template options as an opened template, or None when there is no template.

        None and an empty string or bytes are no template, so a blank form field gets the
        built-in look. Anything else unusable raises `TemplateException`: a document that
        silently comes out in the wrong style is what this option exists to end.
        """
        if template is None or template in ("", b""):
            return None
        if not isinstance(template, (str, bytes, bytearray, os.PathLike)):
            raise TemplateException("The template option must be a .dotx/.docx as raw bytes or a filesystem path.")
        if not isinstance(first_page_only, bool):
            raise TemplateException("template_first_page_only must be true or false.")
        taken = _parts(["styles"] if parts is None else parts)
        try:
            return cls._from(SourceArchive.open(_bytes_of(template), {"maxAttributes": max_attributes}), taken, first_page_only)
        except ArchiveRefused as error:
            if error.limit is not None:
                raise TemplateException(
                    f"The template is over the limit {error.limit}: it is {error.max}, and this file needs at least {error.actual}."
                ) from error
            raise TemplateException("The template is not a readable .dotx/.docx package within the archive limits.") from error

    @classmethod
    def _from(cls, archive: SourceArchive, taken: list[str], first_page_only: bool) -> DocxTemplate:
        kinds = [kind for kind in KINDS if f"{kind}s" in taken]
        section = TemplateSection.read(archive, kinds, "page" in taken, first_page_only) if kinds or "page" in taken else None
        if "styles" not in taken:
            return cls(None, None, section)

        styles = archive.read("word/styles.xml")
        if not styles:
            raise TemplateException("The template has no word/styles.xml, so it defines no styles to bind to.")
        theme = archive.read("word/theme/theme1.xml") or None
        # Copied into the output unchanged, so held to what the section's parts are.
        style_ids = _ids_in(checked(styles, "styles"))
        if theme is not None:
            checked(theme, "theme")
        return cls(styles, theme, section, style_ids)

    def has_styles(self) -> bool:
        return self._styles is not None

    def defines(self, style_id: str) -> bool:
        return style_id in self._style_ids

    def styles_with(self, style_xml: str) -> bytes:
        """The template's styles with `style_xml` before the closing `</w:styles>`: a
        splice, so not a byte of the template's own is touched."""
        styles = self._styles or b""
        if style_xml == "":
            return styles
        close = styles.rfind(b"</w:styles>")
        if close < 0:
            raise TemplateException("The template's word/styles.xml has no closing </w:styles> element.")
        return styles[:close] + style_xml.encode("utf-8") + styles[close:]


def _parts(parts: Any) -> list[str]:
    """`template_parts`, checked. A name not on the list raises: a typo such as `header`
    would otherwise quietly produce a document without the letterhead."""
    if not isinstance(parts, (list, tuple)) or len(parts) == 0:
        raise TemplateException(f"template_parts must be a non-empty list of: {', '.join(PARTS)}.")
    if any(not isinstance(part, str) or part not in PARTS for part in parts):
        raise TemplateException(f"template_parts may name only: {', '.join(PARTS)}.")
    return list(parts)


def _bytes_of(template: str | bytes | bytearray | os.PathLike[str]) -> bytes:
    if isinstance(template, (bytes, bytearray)):
        # A zip's local file header; anything else is not a package.
        if template[:4] == b"PK\x03\x04":
            return bytes(template)
    else:
        path = Path(template)
        try:
            if path.is_file():
                with path.open("rb") as handle:
                    data = handle.read(_MAX_BYTES + 1)
                if len(data) > _MAX_BYTES:
                    raise ArchiveRefused("archive_limit")
                if data == b"":
                    raise TemplateException("The template file could not be read, or is empty.")
                return data
        except (OSError, ValueError):
            pass
    raise TemplateException("The template is neither a .dotx/.docx package nor a readable file path.")


def _ids_in(root: ET.Element) -> set[str]:
    """The ids of the styles a `word/styles.xml` defines."""
    return {
        value
        for style in root.iter()
        if style.tag.rpartition("}")[2] == "style"
        for name, value in style.attrib.items()
        if name.rpartition("}")[2] == "styleId"
    }
