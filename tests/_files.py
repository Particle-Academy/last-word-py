"""Files no engine wrote: a package built from a written document with parts replaced or added."""

from __future__ import annotations

import io
import zipfile
from typing import Any, Callable, Union

import last_word

Edit = Union[str, bytes, Callable[[str], str]]

NS = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture" '
    'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
    'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" '
    'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml" '
    'xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office"'
)


def part(raw: bytes, name: str) -> str:
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        return archive.read(name).decode("utf-8") if name in archive.namelist() else ""


def with_parts(raw: bytes, edits: dict[str, Edit]) -> bytes:
    """The package with each named part replaced (a string, bytes, or a function of the old text) or added."""
    out = io.BytesIO()
    left = dict(edits)
    with zipfile.ZipFile(io.BytesIO(raw)) as source, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for name in source.namelist():
            data: Any = source.read(name)
            if name in left:
                edit = left.pop(name)
                data = edit(data.decode("utf-8")) if callable(edit) else edit
            target.writestr(zipfile.ZipInfo(name), data)
        for name, edit in left.items():
            target.writestr(zipfile.ZipInfo(name), edit("") if callable(edit) else edit)
    return out.getvalue()


def docx(body: str, extra: dict[str, Edit] | None = None, base: dict[str, Any] | None = None) -> bytes:
    """A .docx whose `w:body` is `body`."""
    raw = last_word.to_bytes(base or {"blocks": []})
    document = f'<?xml version="1.0" encoding="UTF-8"?><w:document {NS}><w:body>{body}</w:body></w:document>'
    return with_parts(raw, {"word/document.xml": document, **(extra or {})})
