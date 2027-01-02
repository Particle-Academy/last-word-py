"""Agent -- the structured-tool surface for LastWord.

Designed for LLM tool-use: validate-then-write semantics, a structured error
format, and a JSON Schema export for tool definitions. The peers expose this as
a class of static methods (`Agent::toBytes`, `Agent.toBytes`); Python's
equivalent of a namespace is a module, so these are module-level functions and
the façade re-exports them:

    import last_word
    last_word.to_bytes(doc)          # or last_word.agent.to_bytes(doc)

Mirrors `HolySheet\\Agent` and `DarkSlide\\Agent` so the three libraries feel
like sibling tools -- "write me an xlsx", "write me a pptx", "write me a docx"
take the same code shape on the caller side. The JSON document model is shared
verbatim with both mirrors.
"""

from __future__ import annotations

from importlib import resources

import os
import re
import stat
from pathlib import Path
from typing import Any

from .archive import office_template
from .archive.source_archive import DEFAULTS
from .exceptions import ArchiveRefused, SchemaException, UnsupportedFormatException
from .helpers.php import PHP_TRIM_CHARS, php_str
from .markdown.from_markdown import FromMarkdown
from .markdown.to_markdown import ToMarkdown
from .ops import DocDiff, DocOpSchema, DocReducer
from .ops._php_array import is_array, is_list_pairs, pairs
from .reader import format as _format
from .reader.doc_reader import DocReader
from .reader.docx_reader import MAX_REPEATED, DocxReader
from .reader.odt_reader import OdtReader
from .reader.rtf_reader import RtfReader
from .schema import comments, doc_styles, nesting, revisions, run_walk
from .schema import shapes as shape_rules
from .schema.repairer import Repairer
from .schema.schema import Schema
from .schema.validator import Validator
from .writer.docx_template import DocxTemplate
from .writer.docx_writer import DocxWriter
from .writer.named_images import NamedImages


def _installed_version() -> str:
    """This package's version, read from the INSTALLED distribution metadata.

    Not a literal. A literal here is a second copy of a number that already
    lives in ``pyproject.toml``, and the two drift with nothing comparing them.
    That is not hypothetical in this estate: ``fancy-flow-py`` shipped
    ``__version__ = "0.1.0"`` against a 0.4.0 distribution for three releases,
    and the runtime's first outside consumer installed 0.4.0, read 0.1.0, and
    reported it.

    Reading from metadata removes the second copy rather than re-syncing it, so
    there is nothing left to drift. The fallback covers a source tree that was
    never installed — a case where ``pyproject.toml`` is the only truth and no
    distribution exists to disagree with it.
    """
    from importlib.metadata import PackageNotFoundError
    from importlib.metadata import version as _distribution_version

    try:
        return _distribution_version("fancy-last-word")
    except PackageNotFoundError:  # pragma: no cover — an uninstalled source tree
        return "0.0.0+unknown"


#: What the XML of a package may hold, unless a caller says otherwise: see `read()`.
MAX_ATTRIBUTES = DEFAULTS["maxAttributes"]
MAX_NAMESPACE_LOOKUPS = DEFAULTS["maxNamespaceLookups"]
VERSION = _installed_version()


# PCRE's `\s` without the /u modifier is ASCII-only, and PHP's word count leans
# on that. `re.ASCII` keeps the two counting the same things.
_WHITESPACE_RUN = re.compile(r"\s+", re.ASCII)

#: Images by name, each PNG or JPEG bytes, a data URL, or `{data, widthPx?, heightPx?, alt?}`.
Images = dict[str, Any] | None
ImageLimits = dict[str, int] | None

#: A house template: a `.dotx` / `.docx` as bytes or a path.
Template = bytes | bytearray | str | os.PathLike[str] | None

_INVALID = (
    "Document failed schema validation. "
    "Call validate_and_repair() for a recoverable form."
)


def validate(doc: Any, *, images: Images = None, image_limits: ImageLimits = None) -> list[dict[str, str]]:
    """Validate a document without writing anything.

    Returns a structured error list -- empty when the document is valid. Pass
    the JSON Schema from `json_schema()` to your LLM tool registration to give
    the agent field-level hints up front.

    `images` and `image_limits`, as `to_bytes()` takes them, check an `image:<name>` src
    against the images the host registered. A bad registration raises `ImageRefused`.
    """
    return _validator(NamedImages.from_options(images, image_limits)).validate(doc)


def _validator(named: NamedImages | None) -> Validator:
    return Validator(named.names() if named is not None else [])


def validate_and_repair(doc: Any, *, images: Images = None, image_limits: ImageLimits = None) -> dict[str, Any]:
    """Validate + apply heuristic repairs.

    Returns:
      - `ok=True, schema=<doc>, errors=[]`      -- valid as-is
      - `ok=True, schema=<repaired>, errors=[…]` -- recoverable issues; `errors`
        lists what changed (including any dropped unknown blocks)
      - `ok=False, schema=<repaired>, errors=[…]` -- could not be repaired safely

    Repair heuristics: bare strings coerced to runs/paragraphs, `"text"`
    shorthand coerced to runs, heading levels clamped to 1-6, unknown block
    types dropped (with the drop retained as an error), missing `blocks`
    defaulted to [].

    Built for agentic feedback loops: hand the agent back the errors when not
    ok, so it can correct its next emission.

    `images` and `image_limits`: see `validate()`. Repair never drops a named image, so an
    unknown name leaves `ok=False` with an `image_unknown` error to correct.
    """
    validator = _validator(NamedImages.from_options(images, image_limits))
    errors = validator.validate(doc)
    if not errors:
        return {"ok": True, "schema": doc, "errors": []}

    repaired = Repairer().repair(doc)
    remaining = validator.validate(repaired["doc"])

    return {
        "ok": not remaining,
        "schema": repaired["doc"],
        "errors": [*repaired["notes"], *remaining],
    }


def _writable(doc: dict[str, Any], images: Images, image_limits: ImageLimits) -> dict[str, Any]:
    """The document the writer is given: validated, its named images resolved into data
    URLs, and validated once more, because a header's image bytes count towards its limits
    whether they came as a name or not."""
    named = NamedImages.from_options(images, image_limits)
    validator = _validator(named)
    errors = validator.validate(doc)
    if not errors and named is not None:
        doc = named.resolve(doc)
        errors = validator.validate(doc)
    if errors:
        raise SchemaException(_INVALID, errors)
    return doc


def _xml_limits(max_attributes: int, max_namespace_lookups: int, max_structure_elements: int, max_styles: int, max_total_attributes: int, max_model_elements: int) -> dict[str, int]:
    values = {"max_attributes": max_attributes, "max_namespace_lookups": max_namespace_lookups,
              "max_structure_elements": max_structure_elements, "max_styles": max_styles, "max_total_attributes": max_total_attributes, "max_model_elements": max_model_elements}
    for name, value in values.items():
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"The option {name} must be an integer of 1 or more.")
    return {"maxAttributes": max_attributes, "maxNamespaceLookups": max_namespace_lookups,
            "maxStructureElements": max_structure_elements, "maxStyles": max_styles, "maxTotalAttributes": max_total_attributes, "maxModelElements": max_model_elements}


def to_bytes(
    doc: dict[str, Any],
    *,
    template: Template = None,
    template_parts: list[str] | None = None,
    template_first_page_only: bool = False,
    images: Images = None,
    image_limits: ImageLimits = None,
    max_attributes: int = MAX_ATTRIBUTES,
    max_namespace_lookups: int = MAX_NAMESPACE_LOOKUPS,
    max_structure_elements: int = 2_000_000,
    max_styles: int = 100_000,
    max_total_attributes: int = 2_500_000,
    max_model_elements: int = 400_000,
) -> bytes:
    """Return the DOCX bytes for a document.

    Raises `SchemaException` on validation errors -- call
    `validate_and_repair()` first for a recoverable form.

    Deterministic: the same document always yields the same bytes.

    `template` is a `.dotx` / `.docx`, as bytes or a path, the document is written onto, so
    it comes out in a house look. `template_parts` names what is taken from it: `styles`
    (with the theme; the default), `headers`, `footers` and `page`, the last three its
    letterhead. The document's own bands and page settings win. With
    `template_first_page_only` the letterhead is on the first page alone. A template that
    cannot be used raises `TemplateException`; None or empty is no template. `max_attributes`
    and `max_namespace_lookups` limit its XML, as for `read()`.

    `images` registers images by name -- PNG or JPEG bytes, a data URL, or `{"data": ...,
    "widthPx"?, "heightPx"?, "alt"?}` -- and the document places one with `{"type":
    "image", "src": "image:logo"}`, in the body, a footnote, or a header or footer that
    holds `blocks`. `image_limits` changes the defaults `{"maxBytes": 5242880,
    "maxWidthPx": 4096, "maxHeightPx": 4096, "maxImages": 32}`. A bad registration raises
    `ImageRefused`.
    """
    doc = _writable(doc, images, image_limits)
    return DocxWriter(DocxTemplate.open(template, template_parts, template_first_page_only, _xml_limits(max_attributes, max_namespace_lookups, max_structure_elements, max_styles, max_total_attributes, max_model_elements))).to_bytes(doc)


def write(
    doc: dict[str, Any],
    path: str | os.PathLike[str],
    *,
    template: Template = None,
    template_parts: list[str] | None = None,
    template_first_page_only: bool = False,
    images: Images = None,
    image_limits: ImageLimits = None,
    max_attributes: int = MAX_ATTRIBUTES,
    max_namespace_lookups: int = MAX_NAMESPACE_LOOKUPS,
    max_structure_elements: int = 2_000_000,
    max_styles: int = 100_000,
    max_total_attributes: int = 2_500_000,
    max_model_elements: int = 400_000,
) -> dict[str, Any]:
    """Write a document to disk as a DOCX file.

    **Synchronous**, unlike the Node mirror -- its `write` is async only because
    browsers have no synchronous filesystem, and that constraint does not exist
    here. Returns `{"path": …, "bytes": …, "blocks": …}`.

    Raises `SchemaException` on validation errors. The options are `to_bytes()`'s.
    """
    doc = _writable(doc, images, image_limits)
    return DocxWriter(DocxTemplate.open(template, template_parts, template_first_page_only, _xml_limits(max_attributes, max_namespace_lookups, max_structure_elements, max_styles, max_total_attributes, max_model_elements))).write(doc, path)


def read(
    bytes_or_path: bytes | bytearray | str | os.PathLike[str],
    *,
    refuse_tracked_changes: bool = False,
    preserve_tracked_changes: bool = False,
    max_repeated_bytes: int = MAX_REPEATED,
    max_attributes: int = MAX_ATTRIBUTES,
    max_namespace_lookups: int = MAX_NAMESPACE_LOOKUPS,
    max_structure_elements: int = 2_000_000,
    max_styles: int = 100_000,
    max_total_attributes: int = 2_500_000,
    max_model_elements: int = 400_000,
    max_archive_bytes: int = DEFAULTS["maxArchiveBytes"],
    max_entries: int = DEFAULTS["maxEntries"],
    max_part_bytes: int = DEFAULTS["maxPartBytes"],
    max_expanded_bytes: int = DEFAULTS["maxExpandedBytes"],
    max_compression_ratio: int = DEFAULTS["maxCompressionRatio"],
) -> dict[str, Any]:
    """Parse a document back into the Doc model.

    Takes the raw bytes or, as a convenience, a filesystem path -- the same dual
    behaviour as the PHP mirror -- and decides the format from the CONTENT:
    .docx, legacy .doc (Word 97-2003), .odt and .rtf all return the same shape.
    Best-effort on Word-authored files: headings, runs with formatting,
    hyperlinks, nested lists, tables, images and page breaks come through;
    unknown constructs degrade to plain paragraphs.

    Tracked changes in a .docx are ACCEPTED as it reads: an insertion's text is kept, a
    deletion's dropped, a formatting change keeps the new formatting. The result then
    carries `trackedChanges`, `{present: True, insertions, deletions, moves,
    formatChanges}`, absent when the file holds none. Writing such a result back erases
    the pending changes. `refuse_tracked_changes=True` raises `TrackedChangesRefused`
    instead; `preserve_tracked_changes=True` keeps them in the model, each run and
    paragraph carrying its `revision`, which the writer writes back as tracked changes.
    The two cannot both be true. The other formats' readers do not detect revisions.

    A .docx may show one header, footer, footnote or chart in many places. The first is free;
    each more costs its size in the model (as compact JSON, picture data left out) against
    `max_repeated_bytes`, 20,000,000 by default. Past that it is left out and counted in
    `unrepresented`. Derived chart text shares it. ODT counts additional row/cell
    copies and explicit spaces; legacy DOC counts repeated source bytes and
    additional record shells. Those formats refuse the file with ArchiveRefused,
    reason archive_limit, limit maxRepeatedBytes, past it.

    A .docx or .odt with more than `max_attributes` attributes (256 by default) on one XML
    element raises `ArchiveRefused`, whose `limit` says so. So does one with more than
    `max_namespace_lookups` namespace lookups (250,000,000): the namespace declarations in
    scope, added up over its elements and attributes.

    Raises `UnsupportedFormatException` (a `ValueError`) for bytes that are none
    of those formats, naming what they are when that is knowable (`xls`, `pptx`,
    ...), and `RuntimeError` for a file in a supported format that is damaged.
    """
    if not isinstance(refuse_tracked_changes, bool):
        raise ValueError("The read option refuse_tracked_changes must be a boolean.")
    if not isinstance(preserve_tracked_changes, bool):
        raise ValueError("The read option preserve_tracked_changes must be a boolean.")
    if refuse_tracked_changes and preserve_tracked_changes:
        raise ValueError(
            "The read options refuse_tracked_changes and preserve_tracked_changes cannot both be true: "
            "one refuses revisions, the other keeps them."
        )
    if isinstance(max_repeated_bytes, bool) or not isinstance(max_repeated_bytes, int) or max_repeated_bytes < 1:
        raise ValueError("The read option max_repeated_bytes must be an integer of 1 or more.")
    limits = _xml_limits(max_attributes, max_namespace_lookups, max_structure_elements, max_styles, max_total_attributes, max_model_elements)
    limits.update(_read_archive_limits({
        "max_archive_bytes": max_archive_bytes,
        "max_entries": max_entries,
        "max_part_bytes": max_part_bytes,
        "max_expanded_bytes": max_expanded_bytes,
        "max_compression_ratio": max_compression_ratio,
    }))
    data = _bounded_bytes(bytes_or_path, max_archive_bytes, caller="read")

    detected = _format.detect(data)
    if detected == _format.DOCX:
        return _settled(DocxReader(refuse_tracked_changes, preserve_tracked_changes, max_repeated_bytes, limits).read(data))
    if detected == _format.ODT:
        return _settled(OdtReader(limits, max_repeated_bytes).read(data))
    if detected == _format.RTF:
        return _settled(RtfReader().read(data))
    if detected == _format.DOC:
        # A compound file: DocReader reads a Word document and names anything
        # else (.xls, .ppt, .msg) itself, because only the container knows.
        return _settled(DocReader(max_repeated_bytes).read(data))
    if detected == _format.UNKNOWN:
        raise UnsupportedFormatException(
            _format.UNKNOWN,
            "read() could not recognise these bytes as a document. "
            "It reads .docx, .doc (Word 97-2003), .odt and .rtf.",
        )
    raise UnsupportedFormatException(
        detected,
        f"This is a .{detected} file, not a word-processing document. "
        "read() reads .docx, .doc (Word 97-2003), .odt and .rtf.",
    )


def _settled(doc: dict[str, Any]) -> dict[str, Any]:
    """A read document without what only the whole of it shows to be more than the model
    holds: blocks nested deeper than can be written (`schema.nesting`), where a quote or a
    table is replaced by what it holds, and links to nowhere. Both are counted."""
    doc, cut = nesting.fit(doc)
    if cut:
        doc = {**doc, "unrepresented": [*doc.get("unrepresented", []), {"where": "/blocks", "kind": "nested-block", "count": len(cut)}]}
    return _without_dangling_links(doc)


def _without_dangling_links(doc: dict[str, Any]) -> dict[str, Any]:
    """A read document without internal links to bookmarks it does not have.

    Word files link to Word's hidden bookmarks (`_Toc`, `_Ref`), to ones whose names the
    model cannot hold, or to nothing at all; and the .odt, .rtf and .doc readers read no
    bookmarks. Such a link keeps its text and loses its `link`, counted in
    `unrepresented` as kind `link` (at `/blocks` for the body and footnotes, `/page` for
    a header or footer), so what is read always validates and writes. One that names a
    bookmark in another case is spelt as the bookmark is. PHP `withoutDanglingLinks()`.
    """
    names: dict[str, str] = {}

    def name(run: dict[str, Any], path: str, where: str) -> dict[str, Any]:
        if Schema.is_bookmark_name(run.get("bookmark")):
            names.setdefault(run["bookmark"].lower(), run["bookmark"])
        return run

    run_walk.map_body_runs(doc.get("blocks") or [], name)
    dropped: dict[str, int] = {}

    def resolve(run: dict[str, Any], path: str, where: str) -> dict[str, Any]:
        link = run.get("link")
        if not isinstance(link, str) or not link.startswith("#"):
            return run
        found = names.get(run_walk.ascii_lower(link[1:]))
        if found is not None:
            return {**run, "link": "#" + found}
        at = "/page" if where == "band" else "/blocks"
        dropped[at] = dropped.get(at, 0) + 1
        # Its underline and black are said only against the style a link is written in.
        against = {"underline": False, "color": "#000000"}
        return {key: value for key, value in run.items() if key != "link" and (key not in against or value != against[key])}

    doc = run_walk.map_runs(doc, resolve, once=True)
    if dropped:
        doc["unrepresented"] = [
            *doc.get("unrepresented", []),
            *({"where": where, "kind": "link", "count": count} for where, count in dropped.items()),
        ]
    return doc


#: PHP `Reader\FileInput::MAX_BYTES`: a path is read no further than this.
_MAX_INPUT_BYTES = 67108864


def _bounded_bytes(bytes_or_path: bytes | bytearray | str | os.PathLike[str],
                   max_bytes: int = _MAX_INPUT_BYTES, *, caller: str = "convert_template") -> bytes:
    """Read a regular local file without allocating the configured ceiling."""
    if isinstance(bytes_or_path, (bytes, bytearray)):
        return bytes(bytes_or_path)
    if isinstance(bytes_or_path, (str, os.PathLike)):
        candidate = Path(bytes_or_path)
        try:
            is_file = candidate.is_file()
        except (OSError, ValueError):
            is_file = False
        if is_file:
            with candidate.open("rb") as handle:
                info = os.fstat(handle.fileno())
                if not stat.S_ISREG(info.st_mode):
                    raise ArchiveRefused("archive_path")
                if info.st_size > max_bytes:
                    raise ArchiveRefused("archive_limit", "maxArchiveBytes", max_bytes, info.st_size)
                chunks: list[bytes] = []
                total = 0
                while True:
                    chunk = handle.read(min(65536, max_bytes - total) + 1)
                    if not chunk:
                        return b"".join(chunks)
                    total += len(chunk)
                    if total > max_bytes:
                        raise ArchiveRefused("archive_limit", "maxArchiveBytes", max_bytes, total)
                    chunks.append(chunk)
    if caller == "read":
        raise ValueError("read() expects document bytes or a path to a document file.")
    raise ValueError("convert_template() expects package bytes or a path to a package file.")


def _read_archive_limits(options: dict[str, int]) -> dict[str, int]:
    names = {
        "max_archive_bytes": "maxArchiveBytes",
        "max_entries": "maxEntries",
        "max_part_bytes": "maxPartBytes",
        "max_expanded_bytes": "maxExpandedBytes",
        "max_compression_ratio": "maxCompressionRatio",
    }
    for name, value in options.items():
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"The option {name} must be an integer of 1 or more.")
    return {names[name]: value for name, value in options.items()}


def convert_template(
    bytes_or_path: bytes | bytearray | str | os.PathLike[str], to: str | None = None, *,
    max_attributes: int = MAX_ATTRIBUTES, max_namespace_lookups: int = MAX_NAMESPACE_LOOKUPS,
    max_structure_elements: int = 2_000_000,
    max_styles: int = 100_000,
    max_total_attributes: int = 2_500_000,
    max_model_elements: int = 400_000,
) -> bytes:
    """Turn a Word `.dotx` / LibreOffice `.ott` template into its `.docx` / `.odt`
    twin, or back. `to` is `"document"`, `"template"`, or None to flip.

    Only the declaration moves: the main part's content type in
    `[Content_Types].xml`, or the ODF `mimetype` entry together with the
    manifest's root media-type (ODF 1.3 requires them to agree). Every other
    member is copied as its original zip record, byte for byte; no reader or
    writer is in the path, so nothing is reflowed or lost.

    Macro-enabled packages (.dotm, .docm) are refused, never converted.

    Raises `OfficeTemplateRefused`, `ArchiveRefused`, and
    `UnsupportedFormatException` for anything that is not a Word or ODF text
    package -- as PHP's `Agent::convertTemplate()`. The two limits: see `read()`.
    """
    data = _bounded_bytes(bytes_or_path)
    detected = _format.detect(data)
    if detected not in (_format.DOCX, _format.ODT):
        raise UnsupportedFormatException(
            detected,
            "convert_template() converts Word (.dotx/.docx) and OpenDocument text (.ott/.odt) packages"
            + ("; these bytes are neither." if detected == _format.UNKNOWN else f"; this is a .{detected} file."),
        )
    return office_template.convert(data, to, _xml_limits(max_attributes, max_namespace_lookups, max_structure_elements, max_styles, max_total_attributes, max_model_elements))


def from_bytes(
    data: bytes | bytearray,
    *,
    refuse_tracked_changes: bool = False,
    preserve_tracked_changes: bool = False,
    max_repeated_bytes: int = MAX_REPEATED,
    max_attributes: int = MAX_ATTRIBUTES,
    max_namespace_lookups: int = MAX_NAMESPACE_LOOKUPS,
    max_structure_elements: int = 2_000_000,
    max_styles: int = 100_000,
    max_total_attributes: int = 2_500_000,
    max_model_elements: int = 400_000,
    max_archive_bytes: int = DEFAULTS["maxArchiveBytes"],
    max_entries: int = DEFAULTS["maxEntries"],
    max_part_bytes: int = DEFAULTS["maxPartBytes"],
    max_expanded_bytes: int = DEFAULTS["maxExpandedBytes"],
    max_compression_ratio: int = DEFAULTS["maxCompressionRatio"],
) -> dict[str, Any]:
    """Alias of `read()` for symmetry with `to_bytes()`."""
    return read(
        data,
        refuse_tracked_changes=refuse_tracked_changes,
        preserve_tracked_changes=preserve_tracked_changes,
        max_repeated_bytes=max_repeated_bytes,
        max_attributes=max_attributes,
        max_namespace_lookups=max_namespace_lookups,
        max_structure_elements=max_structure_elements,
        max_styles=max_styles,
        max_total_attributes=max_total_attributes,
        max_model_elements=max_model_elements,
        max_archive_bytes=max_archive_bytes,
        max_entries=max_entries,
        max_part_bytes=max_part_bytes,
        max_expanded_bytes=max_expanded_bytes,
        max_compression_ratio=max_compression_ratio,
    )


def styles(doc: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """Every size and spacing a document is written with, by kind of text: its own `styles` over
    the defaults, and without a document the defaults.

    In points; `lineHeight` is a multiple. The answer has the shape of `styles`, so an app can
    show it, change a value and set it on the document; set unchanged, it changes nothing. The
    size of body text is the document's `defaultSize`.
    """
    return doc_styles.effective(doc or {})


def describe(doc: dict[str, Any]) -> str:
    """Plain-text summary of a document -- title, block counts by type, word
    count.

    Useful as an agent tool that "describes" a document without dumping the full
    JSON back to the model.
    """
    title = doc.get("title")
    title = title if isinstance(title, str) else ("Untitled" if title is None else php_str(title))
    raw_blocks = doc.get("blocks")
    blocks: list[Any] = raw_blocks if isinstance(raw_blocks, list) else []

    # Blocks and words use the same accepted view; pending changes keep their
    # own line below.
    view = {**doc, "blocks": revisions.accepted_blocks(blocks)} if revisions.present(doc) else doc
    shown = view.get("blocks") if isinstance(view.get("blocks"), list) else []
    counts = _block_counts(shown)
    words = _count_words(view)

    lines = [f"Document: {title}"]
    # A document whose page setup changes partway, as fine-print's describe() says it.
    stretches = Schema.stretches({**doc, "blocks": blocks})
    if len(stretches) > 1:
        shapes = ["landscape" if (s["doc"].get("page") or {}).get("orientation") == "landscape" else "portrait" for s in stretches]
        lines.append(f"Stretches: {len(stretches)} ({', '.join(shapes)})")
    # Columns by stretch, so an agent editing a newsletter knows where the column breaks
    # mean something; absent when the document has none.
    column_counts = [Schema.column_count((s["doc"].get("page") or {}).get("columns")) for s in stretches]
    continuous = sum(
        1
        for b in blocks
        if isinstance(b, dict)
        and b.get("type") == "pageBreak"
        and isinstance(b.get("page"), dict)
        and b["page"].get("start") == "continuous"
    )
    if max(column_counts) > 1 or "columnBreak" in counts or continuous > 0:
        lines.append(
            f"Columns: {', '.join(str(n) for n in column_counts)} (by stretch); "
            f"column breaks: {counts.get('columnBreak', 0)}; continuous breaks: {continuous}"
        )
    styled = doc_styles.describe(doc)
    if styled is not None:
        lines.append(styled)
    lines.append(f"Blocks: {len(shown)}")
    if counts:
        lines.append("Block types: " + ", ".join(f"{n} {t}" for t, n in counts.items()))
    lines.append(f"Words: {words}")

    # Bookmarks, internal links and body fields: not counted as blocks, and what an
    # agent editing the document must not break.
    runs = run_walk.all_runs({**doc, "blocks": blocks})
    bookmarks = [run["bookmark"] for run, _, where in runs if where == "body" and isinstance(run.get("bookmark"), str)]
    links = sum(1 for run, _, _ in runs if isinstance(run.get("link"), str) and run["link"].startswith("#"))
    fields = sum(1 for run, _, _ in runs if isinstance(run.get("field"), str))
    if bookmarks or links > 0 or fields > 0:
        shown = f" ({', '.join(bookmarks[:10])}{', ...' if len(bookmarks) > 10 else ''})" if bookmarks else ""
        lines.append(f"Bookmarks: {len(bookmarks)}{shown}; internal links: {links}; fields: {fields}")

    # A header or footer that holds blocks -- a letterhead's logo and address -- so an
    # agent knows it is there without the JSON.
    page = doc.get("page")
    for kind in Schema.PAGE_BANDS:
        band = page.get(kind) if isinstance(page, dict) else None
        band_blocks = band.get("blocks") if isinstance(band, dict) else None
        if isinstance(band_blocks, dict):
            band_blocks = list(band_blocks.values())
        if isinstance(band_blocks, list):
            kinds = _block_counts(band_blocks)
            lines.append(
                f"Page {kind}: {len(band_blocks)} blocks" + (f" ({', '.join(f'{n} {t}' for t, n in kinds.items())})" if kinds else "")
            )

    drawn = shape_rules.describe(blocks)
    if drawn is not None:
        lines.append(drawn)
    review = comments.describe(doc)
    if review is not None:
        lines.append(review)
    tracked = revisions.describe(doc)
    if tracked is not None:
        lines.append(tracked)

    # What read() flattened, in PHP's words. Section settings get their own line.
    raw_notes = doc.get("unrepresented")
    section_notes = 0
    others: list[str] = []
    for note in raw_notes if isinstance(raw_notes, list) else []:
        if (
            isinstance(note, dict)
            and isinstance(note.get("where"), str)
            and isinstance(note.get("kind"), str)
            and isinstance(note.get("count"), int)
            and not isinstance(note["count"], bool)
        ):
            if note["kind"] == "layout-not-preserved":
                section_notes += note["count"]
            else:
                others.append(f"{note['where']}: {note['count']} {note['kind']}")
    if others:
        lines.append("Not represented (kept only by writing onto the original as a template): " + ", ".join(others))
    if section_notes > 0:
        lines.append(
            f"Layout not preserved: {section_notes} section setting"
            f"{'' if section_notes == 1 else 's'} dropped (odd or even starts, what a continuous break "
            "changes besides columns, columns or column breaks the model cannot hold, page-number "
            "restarts, unknown paper)"
        )

    return "\n".join(lines)


def to_markdown(doc: dict[str, Any]) -> str:
    """Doc model -> GFM markdown -- the Editor bridge.

    Headings, emphasis, inline code, links, nested lists, tables, fenced code,
    blockquotes, images and hr all map; underline / colors / alignment are
    dropped (markdown has no slot for them).
    """
    return ToMarkdown().convert(doc)


def from_markdown(markdown: str) -> dict[str, Any]:
    """GFM markdown -> Doc model -- the Editor bridge's inverse.

    Hand-rolled parser, no markdown dependency.
    """
    return FromMarkdown().convert(markdown)


def json_schema(*, images: Images = None, image_limits: ImageLimits = None) -> dict[str, Any]:
    """JSON Schema export for LLM tool-use registration. With `images` registered, the image
    block's `src` takes exactly those names; without, the schema is unchanged."""
    named = NamedImages.from_options(images, image_limits)
    return Schema.json_schema() if named is None else named.patch_schema(Schema.json_schema())


def version() -> str:
    """This PACKAGE's version.

    It used to return ``Schema.VERSION``, which is the version of the document
    MODEL — a separate number that moves when the shape of a ``Doc`` changes,
    not when the package ships. Tying them meant the two could only agree by
    coincidence, and the PHP and Node twins had already drifted apart on exactly
    that (``last-word`` reported 0.2.0 from a 0.4.x release).

    ``Schema.VERSION`` still exists and still means what it says; ask for it by
    name when you want the model version.
    """
    return VERSION


# ─── Document versions as ops ────────────────────────────────────────────


def diff(a: dict[str, Any], b: dict[str, Any]) -> list[dict[str, Any]]:
    """The ops that turn document `a` into document `b`.

    - `reduce(a, diff(a, b))` equals `b` (key order aside). The ops are verified
      by replaying them; if they do not reproduce `b`, the diff is one
      `doc.replace`.
    - Documents that write the same file diff to `[]`, so
      `diff(d, read(to_bytes(d))) == []`: a save without a change records
      nothing.
    - Rewording one paragraph is one `blocks.replace` at its own path, even
      inside a table cell, a quote or a list; moving one is one `blocks.move`.

    Store `diff(new, old)` to keep a version as the ops that restore it. Both
    documents must be valid: the "same file" check writes them, and raises
    `SchemaException` otherwise. A value JSON cannot hold (NaN, a lone
    surrogate) raises `ValueError`.

    The PHP reference (`Agent::diff`, last-word 0.6.3) and the Node port return
    the same ops in the same order for the same input.
    """
    return DocDiff.diff(a, b)


def reduce(doc: dict[str, Any], op_or_ops: dict[str, Any] | list[dict[str, Any]]) -> dict[str, Any]:
    """Apply one op, or a list of them, to a document; returns a new document.

    An op whose path, position or key does not resolve is skipped. Nothing
    passed in is modified, and the result shares no mutable structure with the
    inputs.
    """
    return DocReducer.apply_all(doc, _op_list(op_or_ops, "reduce"))


def reduce_with_report(doc: dict[str, Any], op_or_ops: dict[str, Any] | list[dict[str, Any]]) -> dict[str, Any]:
    """`reduce()`, plus each op it skipped and why: `{document, skipped}`.

    Each entry of `skipped` is `{index, op, code, reason}`: the op's position
    in the list (0 for a single op), its name (None when it is not a string), a
    stable code and a message. `document` is exactly what `reduce()` returns:
    the report comes from the same decision that skips the op. The codes
    (`DocReducer.SKIP_CODES`) and messages are PHP `Agent::reduceWithReport`'s.
    """
    return DocReducer.apply_all_with_report(doc, _op_list(op_or_ops, "reduce_with_report"))


def _op_list(op_or_ops: Any, caller: str) -> list[Any]:
    if not is_array(op_or_ops):
        raise TypeError(f"[last-word] {caller}() takes an op or a list of ops, got {type(op_or_ops).__name__}")
    items = pairs(op_or_ops)
    # PHP: `$opOrOps === [] || array_is_list($opOrOps) ? $opOrOps : [$opOrOps]`.
    return [op for _, op in items] if is_list_pairs(items) else [op_or_ops]


def op_schema() -> dict[str, Any]:
    """JSON Schema for one document op, for validating ops on the wire or
    registering the op vocabulary as an LLM tool."""
    return DocOpSchema.json_schema()


def equivalent(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Whether two documents write the same file: runs the reader merges, a
    header row's bold and an empty paragraph the writer drops do not make them
    different."""
    return DocDiff.equivalent(a, b)


def _block_counts(blocks: list[Any]) -> dict[str, int]:
    """Blocks by type, in the order each type first appears."""
    counts: dict[str, int] = {}
    for block in blocks:
        block_type = block.get("type", "unknown") if isinstance(block, dict) else "unknown"
        if not isinstance(block_type, str):
            block_type = php_str(block_type)
        counts[block_type] = counts.get(block_type, 0) + 1
    return counts


# ─── Word counting ───────────────────────────────────────────────────────


def _count_words(doc: dict[str, Any]) -> int:
    text: list[str] = []
    if isinstance(doc.get("title"), str):
        text.append(doc["title"])
    _collect_text(doc.get("blocks"), text)

    joined = " ".join(text).strip(PHP_TRIM_CHARS)
    if joined == "":
        return 0
    return len(_WHITESPACE_RUN.split(joined))


def _collect_text(blocks: Any, text: list[str]) -> None:
    if not isinstance(blocks, list):
        return
    for block in blocks:
        if not isinstance(block, dict):
            continue
        _collect_runs(block.get("runs"), text)
        if isinstance(block.get("text"), str):
            text.append(block["text"])
        _collect_text(block.get("blocks"), text)
        _collect_items(block.get("items"), text)
        rows = block.get("rows")
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict) and isinstance(row.get("cells"), list):
                    for cell in row["cells"]:
                        if isinstance(cell, dict):
                            _collect_text(cell.get("blocks"), text)


def _collect_items(items: Any, text: list[str]) -> None:
    if not isinstance(items, list):
        return
    for item in items:
        if isinstance(item, dict):
            _collect_runs(item.get("runs"), text)
            _collect_items(item.get("children"), text)


def _collect_runs(runs: Any, text: list[str]) -> None:
    if not isinstance(runs, list):
        return
    for run in runs:
        if isinstance(run, dict) and isinstance(run.get("text"), str):
            text.append(run["text"])


def guide(*, images: Images = None, image_limits: ImageLimits = None) -> str:
    """The agent guide: what makes this kind of file professional, and the schema
    idioms that produce it. Give it to a model with the schema; it works with any
    agent loop. Byte-identical to the PHP package's agent-guide/professional-documents.md
    (tests/test_agent_guide.py pins the hash). With `images` registered, a section listing
    their names, types, sizes and alt text is appended, so the model places them rather
    than inventing images."""
    named = NamedImages.from_options(images, image_limits)
    text = resources.files(__package__).joinpath("agent_guide.md").read_text("utf-8")
    return text if named is None else text + named.guide_section()
