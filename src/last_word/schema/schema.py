"""The LastWord document model -- shared constants + the JSON Schema export.

The model is deliberately JSON-first (plain dicts, camelCase keys) so agents can
emit documents as tool-call arguments and the same shape round-trips through the
PHP (`particle-academy/last-word`) and Node (`@particle-academy/last-word`)
mirrors.
"""

from __future__ import annotations

import math
import re
from typing import Any, ClassVar

from ..helpers.chart import SUPPORTED_TYPES as SUPPORTED_CHART_TYPES
from ..helpers.php import is_numeric, is_php_int, php_float, php_int_round

# PHP `/^\s*([A-Za-z]+)(.*)$/s` and `/\\@\s*(?:"([^"]*)"|(\S+))/`, no `/u`.
_FIELD_WORD = re.compile(r"^\s*([A-Za-z]+)(.*)$", re.DOTALL | re.ASCII)
_FIELD_PICTURE = re.compile(r'\\@\s*(?:"([^"]*)"|(\S+))', re.ASCII)


class Schema:
    """Constants and the JSON Schema export. Mirrors `LastWord\\Schema\\Schema`."""

    #: This package's own version, reported by `last_word.version()`. Each
    #: mirror reports ITS OWN package version -- the document model is shared,
    #: the release cadences are not.
    VERSION = "0.1.0"

    BLOCK_TYPES: tuple[str, ...] = (
        "heading",
        "paragraph",
        "list",
        "table",
        "code",
        "quote",
        "image",
        "chart",
        "pageBreak",
        "hr",
        "toc",
        "columnBreak",
        "shape",
    )

    ALIGNMENTS: tuple[str, ...] = ("left", "center", "right", "justify")

    #: Boolean run flags (all optional).
    RUN_FLAGS: tuple[str, ...] = ("bold", "italic", "underline", "strike", "code", "smallCaps")

    BORDER_STYLES: tuple[str, ...] = ("single", "double", "dashed", "dotted", "none")

    PAGE_SIZES: tuple[str, ...] = ("letter", "legal", "a4")

    #: Page sizes in points, portrait (fine-print's numbers; the writer uses the twip equivalents).
    PAGE_POINTS: ClassVar[dict[str, tuple[float, float]]] = {
        "letter": (612.0, 792.0),
        "legal": (612.0, 1008.0),
        "a4": (595.28, 841.89),
    }

    #: Points from the page edge to the outside of a page frame, by default (fine-print's).
    PAGE_FRAME_INSET = 24.0

    #: Block types a footnote's `blocks` refuse, at any depth: a page break means
    #: nothing at the foot of a page, and a chart's parts are wired to the body.
    #: A footnote inside a footnote is refused too (Word has no such thing).
    #: `portable` is listed because PHP lists it; this port has no portable
    #: node, so here it is an unknown block type either way.
    FOOTNOTE_REFUSED_TYPES: tuple[str, ...] = ("chart", "pageBreak", "portable", "toc", "columnBreak", "shape")

    #: Block types a header or footer's `blocks` refuse, at any depth. The body's own
    #: vocabulary otherwise.
    BAND_REFUSED_TYPES: tuple[str, ...] = ("chart", "pageBreak", "portable", "toc", "columnBreak", "shape")

    #: The page object's own keys, which an agent writes straight on a `pageBreak`
    #: when it means `pageBreak.page`. Each is refused by name rather than ignored
    #: as a decoration: ignored, the document comes out all portrait and looks
    #: fine. Mirrors PHP `Schema::PAGE_BREAK_NEAR_MISS_KEYS`, order included.
    PAGE_BREAK_NEAR_MISS_KEYS: tuple[str, ...] = (
        "size",
        "orientation",
        "margins",
        "header",
        "footer",
        "firstHeader",
        "firstFooter",
        "evenHeader",
        "evenFooter",
        "background",
        "border",
        "columns",
        "start",
    )

    #: The most text columns a section may have: Word's own ceiling. The format sets
    #: none, so this caps what an agent or a file can make the writer do.
    MAX_COLUMNS = 45

    #: The narrowest a column may be, in points. This package's rule, not Word's: it is
    #: what makes "the columns fit the page" a check a count can fail.
    MIN_COLUMN_WIDTH = 18

    #: The gap between columns when `columns.space` does not say: Word's half inch.
    COLUMN_SPACE_DEFAULT = 36.0

    COLUMNS_KEYS: tuple[str, ...] = ("count", "space", "separator", "widths", "spaces")

    #: How a break's section starts (`pageBreak.page.start`, Word's `w:type`).
    SECTION_STARTS: tuple[str, ...] = ("nextPage", "continuous")

    #: What a continuous break may change: the columns, and nothing that needs a new page.
    CONTINUOUS_KEYS: tuple[str, ...] = ("start", "columns")

    #: What a page margin is when the document does not say, in points: one
    #: inch each side, and half an inch from the page edge to the header and to
    #: the footer. The reader OMITS a value equal to these (a page read back
    #: carries only what differs), so a viewer resolves the rest with
    #: `page_margins()`.
    PAGE_MARGIN_DEFAULT = 72.0

    PAGE_BAND_DISTANCE_DEFAULT = 36.0

    #: The page's running bands, in the order the schema lists them and read()
    #: returns them (PHP 0.16.0). `header` / `footer` are every page; with a
    #: `firstHeader` they are every page but the first, and with an
    #: `evenHeader` the odd pages. Each is a one-line band, or `{"blocks": [...]}`.
    PAGE_BANDS: tuple[str, ...] = (
        "header",
        "footer",
        "firstHeader",
        "firstFooter",
        "evenHeader",
        "evenFooter",
    )

    #: A band key => (kind, Word reference type).
    PAGE_BAND_SLOTS: ClassVar[dict[str, tuple[str, str]]] = {
        "header": ("header", "default"),
        "footer": ("footer", "default"),
        "firstHeader": ("header", "first"),
        "firstFooter": ("footer", "first"),
        "evenHeader": ("header", "even"),
        "evenFooter": ("footer", "even"),
    }

    #: The field tokens live in header and footer text, as one regex:
    #: `{page}` `{pages}` `{section}` `{sectionpages}` `{author}` `{title}`
    #: `{filename}`, and `{date}` / `{time}` with an optional `:FORMAT` -- a
    #: Word date-time picture, one or more characters, none of `{`, `}`, `"` or
    #: a backslash. Names are lower-case and exact; anything else in braces is
    #: literal text. Group 1 is a plain name; group 2 a dated name and group 3
    #: its format. PHP `Schema::FIELD_TOKEN`; every excluded character is ASCII,
    #: so matching by codepoint here and by byte there agrees.
    FIELD_TOKEN = re.compile(
        r'\{(?:(page|pages|section|sectionpages|author|title|filename)|(date|time)(?::([^{}"\\]+))?)\}'
    )

    #: Field token name => Word field instruction.
    FIELD_INSTRUCTIONS: ClassVar[dict[str, str]] = {
        "page": "PAGE",
        "pages": "NUMPAGES",
        "section": "SECTION",
        "sectionpages": "SECTIONPAGES",
        "author": "AUTHOR",
        "title": "TITLE",
        "filename": "FILENAME",
        "date": "DATE",
        "time": "TIME",
    }

    @staticmethod
    def is_bookmark_name(name: Any) -> bool:
        """Whether a value is a valid bookmark name (the reserved prefix aside)."""
        return isinstance(name, str) and Schema.BOOKMARK_NAME.fullmatch(name) is not None

    @staticmethod
    def is_field_token(value: Any) -> bool:
        """Whether a value is exactly one field token, the whole string and nothing else:
        what a run's `field` must be."""
        return isinstance(value, str) and Schema.FIELD_TOKEN.fullmatch(value) is not None

    @staticmethod
    def split_field_tokens(text: str) -> list[str | dict[str, str]]:
        """Header/footer text split into literal text and field tokens, in order.

        A string is literal; a dict is a field, `{token, name, instruction}`,
        where `instruction` is the Word field instruction without its
        surrounding spaces (`PAGE`, `DATE \\@ "yyyy-MM-dd"`). Empty pieces are
        dropped. PHP `Schema::splitFieldTokens()`.
        """
        out: list[str | dict[str, str]] = []
        at = 0
        for m in Schema.FIELD_TOKEN.finditer(text):
            if m.start() > at:
                out.append(text[at : m.start()])
            plain = m.group(1) or ""
            name = plain if plain != "" else m.group(2)
            fmt = (m.group(3) or "") if plain == "" else ""
            out.append(
                {
                    "token": m.group(0),
                    "name": name,
                    "instruction": Schema.FIELD_INSTRUCTIONS[name] + (f' \\@ "{fmt}"' if fmt != "" else ""),
                }
            )
            at = m.end()
        if at < len(text):
            out.append(text[at:])
        return out

    @staticmethod
    def field_token_of(instruction: str) -> str | None:
        """A Word field instruction back as its token, or None when it is not one.

        The first word names the field (any case); `\\@ "FORMAT"` (or an unquoted
        `\\@ FORMAT`) is DATE's and TIME's picture; every other switch or argument
        is dropped. A picture the grammar cannot hold reads as the bare
        `{date}` / `{time}`. PHP `Schema::fieldTokenOf()` -- its regexes have no
        `/u`, hence `re.ASCII` (a non-breaking space is not whitespace there).
        """
        m = _FIELD_WORD.match(instruction)
        if m is None:
            return None
        word = m.group(1).upper()
        name = next((k for k, v in Schema.FIELD_INSTRUCTIONS.items() if v == word), None)
        if name is None:
            return None
        if name in ("date", "time"):
            p = _FIELD_PICTURE.search(m.group(2))
            if p is not None:
                fmt = p.group(1) if (p.group(1) or "") != "" else (p.group(2) or "")
                token = "{" + name + ":" + fmt + "}"
                check = Schema.FIELD_TOKEN.search(token)
                if fmt != "" and check is not None and check.group(0) == token:
                    return token
        return "{" + name + "}"

    #: Max heading level in the model (Word tolerates 9; we clamp on read/repair).
    MAX_HEADING_LEVEL = 6

    #: A run's `bookmark`: Word's own grammar, less its hidden `_` names.
    BOOKMARK_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,39}")

    #: The pre-0.2.0 code-language bookmark prefix, still read as a code block's language.
    BOOKMARK_RESERVED_PREFIX = "LastWordCode_"

    MAX_BOOKMARKS = 10000

    MAX_TOCS = 10

    #: The heading levels a `toc` lists when it does not say.
    TOC_LEVELS_DEFAULT = 3

    #: The most columns one table cell may span. Columns are what a span costs:
    #: the writer makes work per grid column, so without a ceiling a few bytes of
    #: JSON could ask for any amount of it. 1000 is the limit HTML puts on
    #: `colspan` and the one this package's `.odt` reader and fine-print already
    #: use. `rowSpan` has no ceiling: nothing costs more than the rows that exist.
    MAX_COL_SPAN = 1000

    @staticmethod
    def col_span(value: Any) -> int:
        """A span from an unvalidated document or a file, as PHP's clamped `(int)`.

        Never throws: an integer no float can hold and an exponent that overflows
        are both ordinary input here, and `int(float("inf"))` raises.
        """
        if isinstance(value, int) and not isinstance(value, bool):
            number = value
        elif not is_numeric(value):
            return 1
        else:
            real = php_float(value)
            if math.isinf(real) or math.isnan(real):
                return 1
            number = int(real)
        return max(1, min(Schema.MAX_COL_SPAN, number))

    @staticmethod
    def json_schema() -> dict[str, Any]:
        """JSON Schema for LLM tool-use registration.

        Draft 2020-12, `$defs`, one `oneOf` branch per block type -- the PHP
        shape. (The ruling table in `.ai/plans/polyglot/parity/documents.md`
        §1.2 makes this the reconciled answer and moves Node to it, so this is
        the side to be on.)
        """
        # After Schema exists: their rules walk runs with it.
        from . import anchor, comments, doc_styles, revisions, shapes

        hex_color: dict[str, Any] = {"type": "string", "pattern": "^#[0-9A-Fa-f]{6}$"}
        points: dict[str, Any] = {"type": "number", "description": "Points."}
        border_ref: dict[str, Any] = {"$ref": "#/$defs/border"}

        border: dict[str, Any] = {
            "type": "object",
            "additionalProperties": False,
            "description": (
                'One border edge. {"style":"none"} REMOVES a border -- '
                "a zero width is not it."
            ),
            "properties": {
                "style": {"enum": list(Schema.BORDER_STYLES)},
                "width": {
                    "type": "number",
                    "exclusiveMinimum": 0,
                    "description": "Points. Defaults to 0.5 (a hairline).",
                },
                "color": hex_color,
            },
        }
        box_borders: dict[str, Any] = {
            "type": "object",
            "additionalProperties": False,
            "description": "Box edges. Anything omitted is left alone rather than reset.",
            "properties": dict.fromkeys(("top", "right", "bottom", "left"), border_ref),
        }
        table_borders: dict[str, Any] = {
            "type": "object",
            "additionalProperties": False,
            "description": "Table edges -- the box, plus the two inside directions.",
            "properties": dict.fromkeys(
                ("top", "right", "bottom", "left", "insideH", "insideV"), border_ref
            ),
        }
        box_sides: dict[str, Any] = {
            "type": "object",
            "additionalProperties": False,
            "description": "Box spacing in points. Anything omitted is left alone.",
            "properties": dict.fromkeys(("top", "right", "bottom", "left"), points),
        }
        band_slot: dict[str, Any] = {
            "type": "string",
            "description": (
                'Text with live Word fields: {page} and {pages} ("Page {page} of {pages}"), '
                "{section}, {sectionpages}, {author} (meta.author), {title} (the document title), "
                "{filename}, {date} and {time} in the reader's locale, or {date:FORMAT} / "
                "{time:FORMAT} with a Word picture such as {date:d MMMM yyyy} or {time:HH:mm}. "
                "Anything else in braces is literal text."
            ),
        }
        band: dict[str, Any] = {
            "type": "object",
            "additionalProperties": False,
            "description": (
                "A running header or footer: one line with a left, a centre and a right slot, "
                'e.g. {"left": "Q3 Board Memo | Confidential", "right": "Page {page} of {pages}"}. '
                "9pt grey unless size/color say otherwise."
            ),
            "properties": {
                "left": band_slot,
                "center": band_slot,
                "right": band_slot,
                "size": {"type": "number", "exclusiveMinimum": 0, "description": "Points; 9 by default."},
                "color": {
                    "type": "string",
                    "pattern": "^#[0-9A-Fa-f]{6}$",
                    "description": "Text colour; #6B7280 by default.",
                },
            },
        }

        # Properties every paragraph-shaped block accepts -- paragraph, heading,
        # list item.
        paragraph_props: dict[str, Any] = {
            "align": {"enum": list(Schema.ALIGNMENTS)},
            "spaceBefore": points,
            "spaceAfter": {
                "type": "number",
                "description": (
                    "Points. Zero is meaningful -- the document default puts 8pt "
                    "under every paragraph."
                ),
            },
            "lineHeight": {
                "type": "number",
                "exclusiveMinimum": 0,
                "description": "A multiple of single spacing.",
            },
            "indentLeft": points,
            "indentRight": points,
            "keepNext": {
                "type": "boolean",
                "description": "Keep on the same page as the block after it.",
            },
            "shading": hex_color,
            "borders": {"$ref": "#/$defs/boxBorders"},
        }

        run: dict[str, Any] = {
            "type": "object",
            "required": ["text"],
            "additionalProperties": False,
            "properties": {
                "text": {"type": "string"},
                "bold": {"type": "boolean"},
                "italic": {"type": "boolean"},
                "underline": {"type": "boolean"},
                "strike": {"type": "boolean"},
                "code": {"type": "boolean"},
                "smallCaps": {"type": "boolean"},
                "link": {
                    "type": "string",
                    "description": (
                        'Hyperlink target URL, or "#name" to jump to the run in this document whose bookmark is "name".'
                    ),
                },
                "bookmark": {
                    "type": "string",
                    "pattern": "^[A-Za-z][A-Za-z0-9_]{0,39}$",
                    "description": (
                        'Names the place this run marks, so a link "#name" can jump to it: {"text": "Results", '
                        '"bookmark": "results"} on a heading, and {"text": "see Results", "link": "#results"} '
                        "elsewhere. A letter, then letters, digits or _, at most 40; unique in the document, "
                        'ignoring case. A run with text "" marks a point. Body text only: not in a header, a '
                        "footer or a footnote, and not on a footnote mark."
                    ),
                },
                "field": {
                    "type": "string",
                    "pattern": (
                        "^\\{(?:page|pages|section|sectionpages|author|title|filename|"
                        '(?:date|time)(?::[^{}"\\\\]+)?)\\}$'
                    ),
                    "description": (
                        "A live Word field in body text, one token: {page}, {pages}, {section}, {sectionpages}, "
                        "{author}, {title}, {filename}, {date}, {time}, or {date:FORMAT} / {time:FORMAT} with a "
                        "Word picture such as {date:d MMMM yyyy}. text is the value shown until Word updates the "
                        'field: {"text": "1", "field": "{page}"}. Braces in plain text stay literal. In a header '
                        "or footer write the token in the text instead."
                    ),
                },
                "color": hex_color,
                "highlight": hex_color,
                "size": {
                    "type": "number",
                    "exclusiveMinimum": 0,
                    "description": (
                        "Font size in points. Half-points are exactly representable."
                    ),
                },
                "font": {"type": "string", "description": "Font family name."},
                "letterSpacing": {
                    "type": "number",
                    "description": "Tracking in points; may be negative.",
                },
                "footnote": {"$ref": "#/$defs/footnote"},
                "comments": comments.run_json_schema(),
                "revision": revisions.run_json_schema(),
            },
        }

        runs: dict[str, Any] = {"type": "array", "items": {"$ref": "#/$defs/run"}}

        list_item: dict[str, Any] = {
            "type": "object",
            "required": ["runs"],
            "additionalProperties": False,
            "properties": {
                "runs": runs,
                "children": {"type": "array", "items": {"$ref": "#/$defs/listItem"}},
                "revision": revisions.paragraph_json_schema(revisions.ITEM_KINDS),
                **paragraph_props,
            },
        }

        block_ref: dict[str, Any] = {"$ref": "#/$defs/block"}

        page_props: dict[str, Any] = {
                        "size": {"enum": list(Schema.PAGE_SIZES)},
                        "orientation": {"enum": ["portrait", "landscape"]},
                        "margins": {"$ref": "#/$defs/pageMargins"},
                        "header": {
                            "oneOf": [{"$ref": "#/$defs/band"}, {"$ref": "#/$defs/blocksBand"}],
                            "description": (
                                "A running header on every page: a one-line band, or blocks (a letterhead "
                                "with a logo). With a firstHeader, every page but the first; with an "
                                "evenHeader, the odd pages."
                            ),
                        },
                        "footer": {
                            "oneOf": [{"$ref": "#/$defs/band"}, {"$ref": "#/$defs/blocksBand"}],
                            "description": (
                                "A running footer on every page -- where a multi-page document "
                                "carries its page numbers. With a firstFooter, every page but the "
                                "first; with an evenFooter, the odd pages."
                            ),
                        },
                        "firstHeader": {
                            "oneOf": [{"$ref": "#/$defs/band"}, {"$ref": "#/$defs/blocksBand"}],
                            "description": (
                                "The header of the FIRST page only, in place of header there (Word's "
                                '"Different first page"): a letterhead on page one, a plainer header '
                                'after. {"blocks": []} leaves page one with no header when header is set.'
                            ),
                        },
                        "firstFooter": {
                            "oneOf": [{"$ref": "#/$defs/band"}, {"$ref": "#/$defs/blocksBand"}],
                            "description": (
                                "The footer of the first page only, in place of footer there. Without "
                                'it the footer is on the first page too. {"blocks": []} leaves page '
                                "one with no footer when footer is set."
                            ),
                        },
                        "evenHeader": {
                            "oneOf": [{"$ref": "#/$defs/band"}, {"$ref": "#/$defs/blocksBand"}],
                            "description": (
                                'The header of even pages (Word\'s "Different odd and even pages"); '
                                "header is then the odd pages'. For a bound, two-sided document."
                            ),
                        },
                        "evenFooter": {
                            "oneOf": [{"$ref": "#/$defs/band"}, {"$ref": "#/$defs/blocksBand"}],
                            "description": (
                                "The footer of even pages; footer is then the odd pages'. Without it "
                                "the footer is on even pages too."
                            ),
                        },
                        "background": {
                            **hex_color,
                            "description": (
                                "Page colour on every page, under everything else, e.g. \"#FDFAF3\". White (none) "
                                "by default. Word shows it on screen and prints it only when \"Print background "
                                "colors\" is on."
                            ),
                        },
                        "border": {
                            "type": "object",
                            "additionalProperties": False,
                            "description": (
                                "A frame around every page, measured from the page edge, so it is the same "
                                "whatever the page holds (a certificate border). e.g. {\"style\": \"double\", "
                                "\"width\": 6, \"color\": \"#B08D57\", \"inset\": 18}. Margins are separate: keep "
                                "them wider than inset + width so text clears the frame."
                            ),
                            "properties": {
                                "style": {
                                    "enum": list(Schema.BORDER_STYLES),
                                    "description": (
                                        "single by default; double draws two rules with a gap, each a third of "
                                        "the width; none draws nothing."
                                    ),
                                },
                                "width": {
                                    "type": "number",
                                    "exclusiveMinimum": 0,
                                    "description": (
                                        "Points, the whole frame (both rules and the gap, for double). 0.5 by "
                                        "default. Word draws at most 12pt per rule."
                                    ),
                                },
                                "color": {**hex_color, "description": "Black by default."},
                                "inset": {
                                    "type": "number",
                                    "minimum": 0,
                                    "description": "Points from the page edge to the outside of the frame. 24 by default.",
                                },
                            },
                        },
                    }
        page_props["columns"] = {"$ref": "#/$defs/columns"}
        blocks: dict[str, Any] = {
            "heading": {
                "type": "object",
                "required": ["type", "level", "runs"],
                "properties": {
                    "type": {"const": "heading"},
                    "level": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": Schema.MAX_HEADING_LEVEL,
                    },
                    "runs": runs,
                    "revision": revisions.paragraph_json_schema(revisions.PARAGRAPH_KINDS),
                    **paragraph_props,
                },
                "description": (
                    "A heading is a paragraph and takes the same properties, so a "
                    "section label can be spaced and aligned without being demoted "
                    "to a bold paragraph."
                ),
            },
            "paragraph": {
                "type": "object",
                "required": ["type", "runs"],
                "properties": {
                    "type": {"const": "paragraph"},
                    "runs": runs,
                    "revision": revisions.paragraph_json_schema(revisions.PARAGRAPH_KINDS),
                    **paragraph_props,
                },
            },
            "list": {
                "type": "object",
                "required": ["type", "items"],
                "properties": {
                    "type": {"const": "list"},
                    "ordered": {"type": "boolean"},
                    "items": {"type": "array", "items": {"$ref": "#/$defs/listItem"}},
                },
            },
            "table": {
                "type": "object",
                "required": ["type", "rows"],
                "properties": {
                    "type": {"const": "table"},
                    "widths": {
                        "type": "array",
                        "items": {"type": "number", "minimum": 0},
                        "description": (
                            "Relative column weights -- [30,40,30] and [3,4,3] are the "
                            "same table. Also fixes the layout so Word honours them."
                        ),
                    },
                    "width": {
                        "type": "number",
                        "exclusiveMinimum": 0,
                        "maximum": 100,
                        "description": "Table width as a percentage of the text column.",
                    },
                    "align": {"enum": ["left", "center", "right"]},
                    "borders": {"$ref": "#/$defs/tableBorders"},
                    "cellPadding": {"$ref": "#/$defs/boxSides"},
                    "rows": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["cells"],
                            "properties": {
                                "header": {"type": "boolean"},
                                "cells": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "required": ["blocks"],
                                        "properties": {
                                            "blocks": {"type": "array", "items": block_ref},
                                            "shading": hex_color,
                                            "borders": {"$ref": "#/$defs/boxBorders"},
                                            "padding": {"$ref": "#/$defs/boxSides"},
                                            "valign": {"enum": ["top", "center", "bottom"]},
                                            "colSpan": {"type": "integer", "minimum": 1, "maximum": Schema.MAX_COL_SPAN},
                                            "rowSpan": {
                                                "type": "integer",
                                                "minimum": 1,
                                                "description": (
                                                    "Written HTML-style: the cell appears "
                                                    "ONCE, and the rows it covers list only "
                                                    "their own remaining cells."
                                                ),
                                            },
                                        },
                                    },
                                },
                            },
                        },
                    },
                },
            },
            "code": {
                "type": "object",
                "required": ["type", "text"],
                "properties": {
                    "type": {"const": "code"},
                    "language": {"type": "string"},
                    "text": {"type": "string"},
                },
            },
            "quote": {
                "type": "object",
                "required": ["type", "blocks"],
                "properties": {
                    "type": {"const": "quote"},
                    "blocks": {"type": "array", "items": block_ref},
                },
            },
            "image": {
                "type": "object",
                "required": ["type", "src"],
                "properties": {
                    "type": {"const": "image"},
                    # RULING PENDING: documents.md §1.2 reconciles the MIME
                    # policy to PNG + JPEG + GIF. The shipped PHP engine rejects
                    # GIF and this port follows it; widening here alone would
                    # make Python the deciding vote on an open ruling.
                    "src": {
                        "type": "string",
                        "pattern": "^data:image/(png|jpe?g);base64,",
                        "description": "PNG or JPEG data URL.",
                    },
                    "widthPx": {"type": "number", "exclusiveMinimum": 0},
                    "heightPx": {"type": "number", "exclusiveMinimum": 0},
                    "alt": {"type": "string"},
                },
            },
            "chart": {
                "type": "object",
                "required": ["type", "option"],
                "description": (
                    "A native Word chart -- editable in Word, with its numbers in an embedded "
                    'workbook ("Edit Data") -- drawn from an Apache ECharts option: the same '
                    "`option` a dark-slide chart element takes, so a chart moves between a deck "
                    "and a report unchanged. Kinds: column (bar series over a category xAxis), "
                    "horizontal bar (bar series over a category yAxis), line, pie. Put a caption "
                    "paragraph above it, as for a table."
                ),
                "properties": {
                    "type": {"const": "chart"},
                    "option": _chart_option_json_schema(),
                    "widthPx": {
                        "type": "number",
                        "exclusiveMinimum": 0,
                        "description": "Width in px at 96 dpi; capped at the text column.",
                    },
                    "heightPx": {
                        "type": "number",
                        "exclusiveMinimum": 0,
                        "description": "Height in px at 96 dpi. Absent, 0.6 of the width.",
                    },
                    "width": {
                        "type": "number",
                        "exclusiveMinimum": 0,
                        "maximum": 100,
                        "description": (
                            "Width as a percentage of the text column, used when widthPx is "
                            "absent. Absent both, the chart spans the column."
                        ),
                    },
                    "numberFormat": {
                        "type": "string",
                        "description": (
                            "An Excel number format for the values, on the value axis, the data "
                            'labels and the workbook: "#,##0", "0.0%", "$#,##0.00". Absent, General.'
                        ),
                    },
                    "alt": {
                        "type": "string",
                        "description": "Alternative text: what the chart shows, for a screen reader.",
                    },
                },
            },
            "pageBreak": {
                "type": "object",
                "required": ["type"],
                "properties": {
                    "type": {"const": "pageBreak"},
                    "page": {
                        "type": "object",
                        "additionalProperties": False,
                        "description": (
                            'Change the page from here on: {"type": "pageBreak", "page": {"orientation": '
                            '"landscape", "margins": {"left": 28.8, "right": 28.8}}}. Pages after the break keep '
                            "every setting until another break names a change; portrait does not come back by "
                            "itself. margins merge side by side, every other key is replaced whole. firstHeader "
                            "and firstFooter are never inherited: here they mean the first page after this "
                            "break. {} starts a new stretch with nothing changed. Only on a top-level break, not "
                            "one in a quote or a table cell. Word: a section break."
                        ),
                        "properties": {
                            "start": {
                                "enum": list(Schema.SECTION_STARTS),
                                "description": (
                                    "How the stretch after this break starts. nextPage (the default) starts a new "
                                    "page. continuous carries on down the same page, so the columns can change "
                                    'there: {"type": "pageBreak", "page": {"start": "continuous", "columns": '
                                    '{"count": 3}}} under a one-column masthead. A continuous break changes only '
                                    "columns; anything else needs a new page. start is never inherited. Word: w:type."
                                ),
                            },
                            **{k: v for k, v in page_props.items() if k != "background"},
                        },
                    },
                },
            },
            "hr": {
                "type": "object",
                "required": ["type"],
                "properties": {"type": {"const": "hr"}},
            },
            "toc": {
                "type": "object",
                "required": ["type"],
                "description": (
                    "A table of contents: Word lists the document's headings here, each linked to its heading, "
                    'and updates it, page numbers included, when the file opens. Put a "Contents" heading or '
                    f"paragraph above it. Top level of the body only, at most {Schema.MAX_TOCS}."
                ),
                "properties": {
                    "type": {"const": "toc"},
                    "levels": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": Schema.MAX_HEADING_LEVEL,
                        "description": "The deepest heading level listed: 3 lists headings 1 to 3. 3 by default.",
                    },
                },
            },
            "columnBreak": {
                "type": "object",
                "required": ["type"],
                "description": (
                    "Ends the current text column: what follows starts at the top of the next one (Word: w:br "
                    'w:type="column"). Only at the top level of the body, in a stretch whose page has columns '
                    "of 2 or more."
                ),
                "properties": {"type": {"const": "columnBreak"}},
            },
            "shape": shapes.json_schema({"$ref": "#/$defs/block"}),
        }

        return {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "title": "LastWord Document",
            "description": (
                "A word-processing document: an optional title plus a flat list of "
                "blocks. Written to .docx by particle-academy/last-word."
            ),
            "type": "object",
            "required": ["blocks"],
            "properties": {
                "title": {
                    "type": "string",
                    "description": (
                        "The document title: docProps/core.xml dc:title, what Word shows in File > "
                        "Info and what a {title} field in a header or footer shows. Not rendered in "
                        "the body; write a heading for that."
                    ),
                },
                "meta": {
                    "type": "object",
                    "additionalProperties": False,
                    "description": "Document properties beyond the title (which is the top-level `title`).",
                    "properties": {
                        "author": {
                            "type": "string",
                            "description": (
                                "docProps/core.xml dc:creator: Word's Author property, and what an "
                                "{author} field in a header or footer shows."
                            ),
                        },
                    },
                },
                "blocks": {"type": "array", "items": block_ref},
                "page": {
                    "type": "object",
                    "additionalProperties": False,
                    "description": (
                        "Section geometry. A one-page business document does not fit "
                        "inside the default one-inch margins."
                    ),
                    "properties": page_props,
                },
                "defaultFont": {
                    "type": "string",
                    "description": "Font every run inherits unless it names its own.",
                },
                "defaultSize": {
                    "type": "number",
                    "exclusiveMinimum": 0,
                    "description": (
                        "Size in points every run inherits unless it names its own."
                    ),
                },
                "styles": doc_styles.json_schema(),
                "comments": {
                    "type": "array",
                    "maxItems": comments.MAX_COMMENTS,
                    "items": {"$ref": "#/$defs/comment"},
                    "description": (
                        "Word review comments. Each is anchored by the body runs that name its id in their "
                        '"comments".'
                    ),
                },
            },
            "$defs": {
                "run": run,
                "comment": comments.json_schema_def(),
                "revisionEntry": revisions.entry_json_schema(),
                "listItem": list_item,
                "border": border,
                "boxBorders": box_borders,
                "tableBorders": table_borders,
                "boxSides": box_sides,
                "columns": {
                    "type": "object",
                    "required": ["count"],
                    "additionalProperties": False,
                    "description": (
                        'Newspaper columns for the page, or for the stretch after a break: {"count": 2} is two '
                        'equal columns half an inch apart; {"count": 3, "space": 12, "separator": true} three with '
                        'a 12pt gap and a line between; {"count": 2, "widths": [312, 138], "space": 18} a main '
                        "column and a sidebar. Text flows down each column and on to the next; a columnBreak block "
                        'moves on early. Inherited by later breaks like every page key; {"count": 1} goes back to '
                        "one column. Columns and gaps must fit the text width, and no column may be narrower than "
                        "18pt. Word: w:cols."
                    ),
                    "properties": {
                        "count": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": Schema.MAX_COLUMNS,
                            "description": f"How many columns, 1 to {Schema.MAX_COLUMNS}. With 1, no other key.",
                        },
                        "space": {
                            "type": "number",
                            "minimum": 0,
                            "description": (
                                "Points between each pair of columns. 36 (half an inch) by default; 0 is allowed."
                            ),
                        },
                        "separator": {"type": "boolean", "description": "A vertical line between the columns."},
                        "widths": {
                            "type": "array",
                            "items": {"type": "number", "minimum": Schema.MIN_COLUMN_WIDTH},
                            "description": (
                                "Unequal columns: each width in points, one per column. Absent, the columns are equal."
                            ),
                        },
                        "spaces": {
                            "type": "array",
                            "items": {"type": "number", "minimum": 0},
                            "description": (
                                "With widths only, instead of space: the gap after each column but the last, "
                                "count - 1 of them."
                            ),
                        },
                    },
                },
                "pageMargins": {
                    "type": "object",
                    "additionalProperties": False,
                    "description": (
                        "Page margins in points, 72 (one inch) each side by default, and the header "
                        "and footer DISTANCES: how far the header sits from the top edge of the page "
                        "and the footer from the bottom edge, 36 by default. Word moves the body down "
                        "(or up) when a header (or footer) is taller than the margin leaves room for. "
                        "Anything omitted is the default."
                    ),
                    "properties": {
                        "top": points,
                        "right": points,
                        "bottom": points,
                        "left": points,
                        "header": {
                            "type": "number",
                            "minimum": 0,
                            "description": "Points from the top edge of the page to the top of the header. 36 by default.",
                        },
                        "footer": {
                            "type": "number",
                            "minimum": 0,
                            "description": "Points from the bottom edge of the page to the bottom of the footer. 36 by default.",
                        },
                    },
                },
                "footnote": {
                    "type": "object",
                    "required": ["blocks"],
                    "additionalProperties": False,
                    "description": (
                        'A footnote, carried by a run whose text is "" and which sits where the '
                        'reference mark goes: {"text": "", "footnote": {"blocks": [{"type": '
                        '"paragraph", "runs": [{"text": "Audited figures, FY2026."}]}]}}. Word numbers '
                        "the marks 1, 2, 3 in document order and sets each footnote at the foot of the "
                        "page that holds its mark. The blocks are the body vocabulary less chart and "
                        "pageBreak, with no footnote inside a footnote. Not in a header or footer."
                    ),
                    "properties": {
                        "blocks": {
                            "type": "array",
                            "items": {
                                "allOf": [
                                    {"$ref": "#/$defs/block"},
                                    {
                                        "not": {
                                            "properties": {"type": {"enum": ["chart", "pageBreak", "toc", "columnBreak", "shape"]}},
                                            "required": ["type"],
                                        }
                                    },
                                ]
                            },
                        },
                    },
                },
                "band": band,
                "blocksBand": {
                    "type": "object",
                    "required": ["blocks"],
                    "additionalProperties": False,
                    "description": (
                        "A running header or footer that holds blocks -- the body's own vocabulary less chart "
                        "and pageBreak (at any depth) -- for what one line cannot: a logo, an address over "
                        'several lines, a table. e.g. {"blocks": [{"type": "image", "src": '
                        '"data:image/png;base64,...", "widthPx": 140}, {"type": "paragraph", "align": "right", '
                        '"runs": [{"text": "Acme Ltd, 1 Example Street", "size": 9}]}]}. In run text the field '
                        "tokens are live fields, as in a band ({page}, {pages}, {date:yyyy-MM-dd} ...). Never "
                        "mixed with left/center/right/size/color. Images: PNG or JPEG data URLs whose bytes "
                        "match, each at most 16 MiB, at most 32 MiB across the header and footer."
                    ),
                    "properties": {
                        "blocks": {
                            "type": "array",
                            "items": {
                                "allOf": [
                                    {"$ref": "#/$defs/block"},
                                    {
                                        "not": {
                                            "properties": {"type": {"enum": ["chart", "pageBreak", "toc", "columnBreak", "shape"]}},
                                            "required": ["type"],
                                        }
                                    },
                                ]
                            },
                        },
                    },
                },
                "block": {"oneOf": list(blocks.values())},
                "anchor": anchor.json_schema(),
            },
        }

    @staticmethod
    def is_page_object(page: Any) -> bool:
        """Whether a break's `page` is a page object: `{}`, which PHP decodes to `[]`, is one."""
        return isinstance(page, dict) or (isinstance(page, list) and not page)

    @staticmethod
    def stretches(doc: dict[str, Any]) -> list[dict[str, Any]]:
        """The document's runs of pages of one setup, in order: what is before the
        first `pageBreak` carrying a `page`, then what follows each one. Word calls
        each a section. A plain break, or one nested in a quote or a table cell, starts
        no stretch. Mirrors PHP `Schema::stretches()`.

        Each has `doc` (the document as that stretch sees it: `page` merged, no
        `blocks`), `blocks` (keyed by their index in the document), `break` (the index
        of the break that starts it, None for the first) and `origins`: a band key ->
        where it was set, so two stretches holding the same band can be told from two
        that were merely given equal ones.
        """
        raw = doc.get("blocks")
        blocks = raw if isinstance(raw, list) else []
        page = doc.get("page") if isinstance(doc.get("page"), dict) else None
        origins = {key: f"page.{key}" for key in Schema.PAGE_BANDS}

        def stretch(current: dict[int, Any], at: int | None) -> dict[str, Any]:
            view = {key: value for key, value in doc.items() if key != "blocks"}
            if page is not None:
                view["page"] = page
            return {"doc": view, "blocks": current, "break": at, "origins": dict(origins)}

        out: list[dict[str, Any]] = []
        current: dict[int, Any] = {}
        at: int | None = None
        for i, block in enumerate(blocks):
            if not (isinstance(block, dict) and block.get("type") == "pageBreak" and Schema.is_page_object(block.get("page"))):
                current[i] = block
                continue
            out.append(stretch(current, at))
            current = {}
            at = i
            origins.pop("firstHeader", None)
            origins.pop("firstFooter", None)
            change = block["page"] if isinstance(block["page"], dict) else {}
            page = Schema._merge_page(page or {}, change)
            for key in Schema.PAGE_BANDS:
                if change.get(key) is not None:
                    origins[key] = f"blocks[{i}].page.{key}"
        out.append(stretch(current, at))
        return out

    @staticmethod
    def _merge_page(page: dict[str, Any], change: dict[str, Any]) -> dict[str, Any]:
        """A break's `page` over the page before it: margins side by side, every other
        key replaced whole, the first-page bands and `start` never carried over. A background has no
        place on a break (validation refuses it) and is ignored here."""
        out = {key: value for key, value in page.items() if key not in ("firstHeader", "firstFooter", "start")}
        for key, value in change.items():
            if value is None or key == "background":
                continue
            if key == "margins" and isinstance(value, dict) and isinstance(out.get("margins"), dict):
                out["margins"] = {**out["margins"], **{k: v for k, v in value.items() if v is not None}}
                continue
            out[key] = value
        return out

    @staticmethod
    def page_size(doc: Any) -> tuple[float, float]:
        """Page width and height in points, after orientation. PHP `Schema::pageSize()`."""
        page = doc.get("page") if isinstance(doc, dict) else None
        page = page if isinstance(page, dict) else {}
        size = page.get("size").lower() if isinstance(page.get("size"), str) else "letter"
        w, h = Schema.PAGE_POINTS.get(size, Schema.PAGE_POINTS["letter"])
        return (h, w) if page.get("orientation") == "landscape" else (w, h)

    @staticmethod
    def page_frame(doc: Any) -> dict[str, Any] | None:
        """The page frame with its defaults filled in, or None when there is none
        (absent, or style "none"). Values that would not validate fall back to their
        defaults; the validator is what refuses them. PHP `Schema::pageFrame()`."""
        page = doc.get("page") if isinstance(doc, dict) else None
        border = page.get("border") if isinstance(page, dict) else None
        if not isinstance(border, (dict, list)):
            return None
        b = border if isinstance(border, dict) else {}
        style = b.get("style") if b.get("style") in Schema.BORDER_STYLES else "single"
        if style == "none":
            return None
        width, inset, color = b.get("width"), b.get("inset"), b.get("color")
        return {
            "style": style,
            "width": float(width) if Schema.is_finite_number(width) and width > 0 else 0.5,
            "color": color if isinstance(color, str) and re.match(r"^#[0-9A-Fa-f]{6}\Z", color) else "#000000",
            "inset": float(inset) if Schema.is_finite_number(inset) and inset >= 0 else Schema.PAGE_FRAME_INSET,
        }

    @staticmethod
    def is_finite_number(value: Any) -> bool:
        """Whether a value is a finite number: an int or a float, not a bool or a numeric string."""
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return False
        try:
            return math.isfinite(float(value))
        except OverflowError:
            return False

    # ─── Columns ─────────────────────────────────────────────────────────

    @staticmethod
    def text_width(doc: Any) -> float:
        """The page width, after orientation, less the left and right margins, in points."""
        width, _ = Schema.page_size(doc)
        margins = Schema.page_margins(doc)
        return width - margins["left"] - margins["right"]

    @staticmethod
    def text_twips(doc: Any) -> int:
        """The same width in twips, rounded as the writer rounds it: the page and each
        margin to the twip, then subtracted. Columns are measured against this, so what
        validates is exactly what the writer can write unscaled."""
        width, _ = Schema.page_size(doc)
        margins = Schema.page_margins(doc)
        return php_int_round(width * 20) - php_int_round(margins["left"] * 20) - php_int_round(margins["right"] * 20)

    @staticmethod
    def column_count(columns: Any) -> int:
        """The count a `columns` value means: 1 for none, or for anything that is no valid count."""
        count = columns.get("count") if isinstance(columns, dict) else None
        return count if is_php_int(count) and 1 <= count <= Schema.MAX_COLUMNS else 1

    @staticmethod
    def column_geometry(columns: dict[str, Any], text_width: float) -> dict[str, list[float]]:
        """Every column's width and every gap, in points, for a valid-shaped `columns`:
        `widths` as given, or equal columns sharing what the gaps leave. Gaps are
        `spaces`, or `space` between each pair. PHP `Schema::columnGeometry()`."""
        count = Schema.column_count(columns)
        if count == 1:
            return {"widths": [text_width], "spaces": []}
        space = columns.get("space")
        given = columns.get("spaces")
        if isinstance(given, list) and len(given) == count - 1:
            spaces = [_float(v) for v in given]
        else:
            spaces = [float(space) if Schema.is_finite_number(space) else Schema.COLUMN_SPACE_DEFAULT] * (count - 1)
        widths = columns.get("widths")
        if isinstance(widths, list) and len(widths) == count:
            return {"widths": [_float(v) for v in widths], "spaces": spaces}
        return {"widths": [(text_width - sum(spaces)) / count] * count, "spaces": spaces}

    @staticmethod
    def columns_fit(columns: dict[str, Any], text_twips: int) -> bool:
        """Whether a valid-shaped `columns` fits a text width in twips: every column at
        least `MIN_COLUMN_WIDTH`, and columns and gaps, each rounded to the twip as the
        writer writes it, no wider than the text. No slack: one twip over is refused,
        because the writer could only write it scaled. PHP `Schema::columnsFit()`."""
        count = Schema.column_count(columns)
        if count == 1:
            return True
        geometry = Schema.column_geometry(columns, text_twips / 20)
        gaps = 0
        for gap in geometry["spaces"]:
            twips = _twips_of(gap)
            if twips is None:
                return False
            gaps += twips
        least = php_int_round(Schema.MIN_COLUMN_WIDTH * 20)
        widths = columns.get("widths")
        if not isinstance(widths, list) or len(widths) != count:
            return max(0, text_twips - gaps) // count >= least and gaps + count * least <= text_twips
        total = gaps
        for width in geometry["widths"]:
            twips = _twips_of(width)
            if twips is None or twips < least:
                return False
            total += twips
        return total <= text_twips

    @staticmethod
    def fit_columns(columns: dict[str, Any], text_twips: int) -> dict[str, Any]:
        """The nearest columns that fit: unequal widths become equal; then the gap shrinks
        to what is left once every column is `MIN_COLUMN_WIDTH`; then, with no gap, as
        many columns as the width holds. The repairer and the reader share it, so a
        hostile file and a hostile agent end up with the same document. Returns
        `columns` itself when it fits. PHP `Schema::fitColumns()`."""
        if Schema.columns_fit(columns, text_twips):
            return columns
        columns = {key: value for key, value in columns.items() if key != "widths"}
        if columns.get("spaces") is not None:
            columns["space"] = Schema.tidy_points(min(_float(v) for v in columns.pop("spaces")))
            if float(columns["space"]) == Schema.COLUMN_SPACE_DEFAULT:
                del columns["space"]
        if Schema.columns_fit(columns, text_twips):
            return columns
        count = Schema.column_count(columns)
        least = php_int_round(Schema.MIN_COLUMN_WIDTH * 20)
        room = text_twips - count * least
        if count > 1 and room >= 0:
            columns["space"] = Schema.tidy_points(room // (count - 1) / 20)
            return columns
        fits = max(0, text_twips) // least
        if fits < 2:
            return {"count": 1}
        out: dict[str, Any] = {"count": min(fits, Schema.MAX_COLUMNS), "space": 0}
        if columns.get("separator") is True:
            out["separator"] = True
        return out

    @staticmethod
    def tidy_points(points: float) -> float | int:
        """A points value as the reader gives it back: an int when it is whole."""
        return int(points) if math.isfinite(points) and abs(points) < 1e15 and points == math.floor(points) else points

    @staticmethod
    def column_text_twips(columns: Any, text_twips: int) -> int:
        """The width a table, chart or image lays itself out against in a section: its
        text width, or with columns the NARROWEST column, since a block may land in any.
        The writer and the reader both ask here. PHP `Schema::columnTextTwips()`."""
        count = Schema.column_count(columns)
        if not isinstance(columns, dict) or count == 1:
            return text_twips
        widths = columns.get("widths")
        if isinstance(widths, list) and len(widths) == count:
            return max(1, min(php_int_round(_float(v) * 20) for v in widths))
        gaps = sum(php_int_round(v * 20) for v in Schema.column_geometry(columns, text_twips / 20)["spaces"])
        return max(1, max(0, text_twips - gaps) // count)

    @staticmethod
    def page_margins(doc: Any) -> dict[str, float]:
        """Every page margin and both header/footer distances, in points, defaults filled in.

        What a paged viewer lays a page out from. `read()` omits a value equal
        to its default (`PAGE_MARGIN_DEFAULT`, `PAGE_BAND_DISTANCE_DEFAULT`),
        and omits `page` altogether when nothing differs, so this is the one
        place the defaults are applied. Mirrors PHP `Schema::pageMargins()`: a
        value that is not a finite number (a string, a boolean, NaN) is the
        default, and every value comes back a float.
        """
        page = doc.get("page") if isinstance(doc, dict) else None
        margins = page.get("margins") if isinstance(page, dict) else None
        m = margins if isinstance(margins, dict) else {}

        def value(key: str, default: float) -> float:
            v = m.get(key)
            return float(v) if Schema.is_finite_number(v) else default

        return {
            "top": value("top", Schema.PAGE_MARGIN_DEFAULT),
            "right": value("right", Schema.PAGE_MARGIN_DEFAULT),
            "bottom": value("bottom", Schema.PAGE_MARGIN_DEFAULT),
            "left": value("left", Schema.PAGE_MARGIN_DEFAULT),
            "header": value("header", Schema.PAGE_BAND_DISTANCE_DEFAULT),
            "footer": value("footer", Schema.PAGE_BAND_DISTANCE_DEFAULT),
        }


def _float(value: Any) -> float:
    """PHP's `(float)` on a document's own value: 0.0 for what is not a number."""
    return php_float(value) if is_numeric(value) else 0.0


def _twips_of(points: float) -> int | None:
    """Points to twips as the writer rounds them, or None for a value no twip count can hold."""
    return php_int_round(points * 20) if math.isfinite(points) and abs(points) < 1e12 else None


def _chart_option_json_schema() -> dict[str, Any]:
    """A chart block's `option`: the subset of an ECharts option this writer reads.

    Described in dark-slide's words wherever the two agree. Mirrors PHP
    `Schema::chartOptionJsonSchema()`. `additionalProperties` stays open -- it IS
    an ECharts option, and a viewer handing it to ECharts may use keys a Word
    chart has no slot for.
    """
    hex_color = {"type": "string", "pattern": "^#[0-9A-Fa-f]{6}$"}
    axis = {
        "type": "object",
        "properties": {
            "type": {"enum": ["category", "value"]},
            "data": {
                "type": "array",
                "items": {"type": ["string", "number"]},
                "description": "The category labels, on the category axis.",
            },
            "name": {"type": "string", "description": "The axis title."},
        },
    }
    return {
        "type": "object",
        "required": ["series"],
        "description": (
            'An Apache ECharts option. Column chart: {"xAxis": {"type": "category", "data": '
            '["Q1", "Q2"]}, "yAxis": {"type": "value"}, "series": [{"type": "bar", "name": '
            '"Revenue", "data": [120, 135]}]}. Swap the two axes for horizontal bars. Pie: '
            '{"series": [{"type": "pie", "data": [{"name": "Payroll", "value": 61}, {"name": '
            '"Cloud", "value": 22}]}]}.'
        ),
        "properties": {
            "series": {
                "type": "array",
                "minItems": 1,
                "description": "The data to plot, every series of one type; a pie takes exactly one.",
                "items": {
                    "type": "object",
                    "required": ["data"],
                    "properties": {
                        "type": {
                            "type": "string",
                            "enum": list(SUPPORTED_CHART_TYPES),
                            "description": (
                                "The chart kind, bar when absent. A bar series draws columns over "
                                "a category xAxis and horizontal bars over a category yAxis. "
                                "scatter, radar, gauge and other ECharts types are not supported "
                                "in a document."
                            ),
                        },
                        "name": {
                            "type": "string",
                            "description": "The series name, shown in the legend and the workbook header.",
                        },
                        "data": {
                            "type": "array",
                            "description": (
                                'The points, one per category: a number, or {"value": number}; for '
                                'a pie, {"name": string, "value": number}, whose names become the '
                                "labels. Colour ONE point to make the finding stand out: "
                                '{"value": 90.7, "itemStyle": {"color": "#DC2626"}}.'
                            ),
                        },
                        "itemStyle": {
                            "type": "object",
                            "properties": {"color": hex_color},
                            "description": (
                                'The series\' own colour: {"color": "#1F3A5F"}. A muted series '
                                "with one highlighted point reads faster than a rainbow."
                            ),
                        },
                        "label": {
                            "type": "object",
                            "properties": {"show": {"type": "boolean"}},
                            "description": 'Data labels: {"show": true} draws each value on the chart, in numberFormat.',
                        },
                        "smooth": {"type": "boolean", "description": "A smoothed line (line series)."},
                        "stack": {"type": "string", "description": "Any name stacks the bar series that carry one."},
                    },
                },
            },
            "xAxis": axis,
            "yAxis": axis,
            "title": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "description": 'The chart title, {"text": "..."}. A report usually captions the chart in a paragraph instead.',
            },
            "legend": {
                "type": "object",
                "properties": {"show": {"type": "boolean"}},
                "description": (
                    "A legend below the chart, drawn when present and show is not false. A single "
                    "series rarely needs one."
                ),
            },
            "color": {
                "type": "array",
                "items": hex_color,
                "description": "The palette series (or pie slices) take in turn. Absent, Office's default accents.",
            },
        },
    }
