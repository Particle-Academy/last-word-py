"""Exceptions raised by the public façade."""

from __future__ import annotations

from typing import Any


class SchemaException(RuntimeError):
    """Raised by `to_bytes()` / `write()` when the document cannot be written.

    Carries the structured error list from the Validator so a caller can render
    per-field feedback without re-running validation -- the same contract as
    PHP's `LastWord\\Exceptions\\SchemaException` and Node's `SchemaException`.
    """

    def __init__(self, message: str, errors: list[dict[str, Any]]) -> None:
        super().__init__(message)
        self.errors = errors


class UnsupportedFormatException(ValueError):
    """The bytes are a document we recognise and cannot read.

    Mirrors PHP `UnsupportedFormatException` (an `InvalidArgumentException`) and
    Node's. Deliberately distinct from the `RuntimeError` a damaged file raises,
    because the two need different things said to a person: "this file is
    damaged" and "this is a format we do not read, save it as .docx" lead to
    different actions.

    `format` names what was detected, so a host can branch without parsing the
    message: `doc`, `xls`, `ppt`, `msg`, `cfb`, `xlsx`, `pptx`, `ods`, `odp`,
    `unknown`.
    """

    def __init__(self, format: str, message: str) -> None:  # noqa: A002 - the peers' name
        super().__init__(message)
        self.format = format


class ArchiveRefused(RuntimeError):
    """A source archive refused by the bounded reader, with a constant `reason`.

    Mirrors PHP `LastWord\\Exceptions\\ArchiveRefused` and Node's: the message never
    echoes archive names or document content. Branch on `reason`:
    `archive_limit`, `archive_path`, `archive_duplicate`, `archive_corrupt`,
    `archive_unsupported`, `archive_limits`, `archive_io`. A `RuntimeError`, as a
    damaged file always was here.
    """

    def __init__(
        self,
        reason: str,
        limit: str | None = None,
        maximum: int | None = None,
        actual: int | None = None,
        detail: str | None = None,
    ) -> None:
        if detail is None and limit is not None and maximum is not None and actual is not None:
            detail = f"{limit} is {maximum:,}; this file needs at least {actual:,}"
        super().__init__("Source archive refused: " + reason + ("" if detail is None else f" ({detail})"))
        self.reason = reason
        #: The limit it is over (``maxAttributes``, ``maxNamespaceLookups``), its value and what the file needs, so an
        #: app can tell what to raise. None for a refusal that names no limit.
        self.limit = limit
        self.max = maximum
        self.actual = actual


class ImageRefused(ValueError):
    """A named image the HOST registered (`images` / `image_limits`) was refused.

    Mirrors PHP `LastWord\\Exceptions\\ImageRefused`. Branch on `reason`, a stable code:
    `image_option_invalid`, `image_name_invalid`, `image_data_invalid`,
    `image_type_unsupported`, `image_too_large`, `image_dimensions_unreadable`,
    `image_dimensions_too_large`, `image_count_exceeded`, `image_limits_invalid`. `image`
    is the name it was registered under, when there is a valid one.
    """

    def __init__(self, reason: str, message: str, image: str | None = None) -> None:
        super().__init__(f"Image refused ({reason}): {message}")
        self.reason = reason
        self.image = image


class TemplateException(RuntimeError):
    """A `template` passed to `to_bytes()` or `write()` cannot be used: not a package, no
    styles, an unknown `template_parts` name, or a letterhead that cannot be carried safely.

    It refuses rather than falling back to the built-in look, so a host can check a
    customer's template at upload by writing onto it. Mirrors PHP
    `LastWord\\Exceptions\\TemplateException`.
    """


class TrackedChangesRefused(RuntimeError):
    """A .docx read with `refuse_tracked_changes` holds revision markup.

    A plain `read()` accepts revisions, and writing that result back erases the pending
    changes; a caller that must not do that asks for this refusal instead. Branch on
    `reason` (always `tracked_changes_present`) and the counts: `insertions`,
    `deletions`, `moves`, `format_changes`. The message never holds document text.
    Mirrors PHP `LastWord\\Exceptions\\TrackedChangesRefused`.
    """

    def __init__(self, insertions: int, deletions: int, moves: int, format_changes: int) -> None:
        self.reason = "tracked_changes_present"
        self.insertions = insertions
        self.deletions = deletions
        self.moves = moves
        self.format_changes = format_changes
        counts = ((insertions, "insertion"), (deletions, "deletion"), (moves, "move"), (format_changes, "formatting change"))
        super().__init__(
            "Document has tracked changes ("
            + ", ".join(f"{n} {word}{'' if n == 1 else 's'}" for n, word in counts)
            + "); refused because refuse_tracked_changes is set. Reading would accept them "
            "and writing the result back would erase them."
        )


_TEMPLATE_MESSAGES = {
    "macro_enabled": "Macro-enabled templates (.dotm) are refused: re-save it as a .dotx in Word.",
    "family_mismatch": "This package declares a template of a different kind than its contents.",
    "already_template": "This package is already a template.",
    "already_document": "This package is already a document.",
    "not_convertible": "This package has no single content-type declaration that can be rewritten.",
    "odf_mimetype": "An OpenDocument package must store its mimetype entry first and uncompressed.",
    "refused_declaration": "This package's content types declare a DOCTYPE, or cannot be read, so what it declares cannot be checked.",
    "bad_target": 'The conversion target must be "document" or "template".',
}


class OfficeTemplateRefused(RuntimeError):
    """An Office or LibreOffice template package refused, with a constant `reason`.

    Mirrors PHP `LastWord\\Exceptions\\OfficeTemplateRefused`: `macro_enabled`,
    `family_mismatch`, `already_template`, `already_document`, `not_convertible`,
    `odf_mimetype`, `bad_target`, `refused_declaration`. Branch on `reason`; the message is for people.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(f"Template refused ({reason}): " + _TEMPLATE_MESSAGES.get(reason, reason))
        self.reason = reason
