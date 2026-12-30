"""Structural validation of the Doc model.

Returns a flat error list -- `{path, message}` dicts, empty when the document is
valid -- designed to hand straight back to an agent so it can correct its next
emission.

Lenient about unknown extra keys (agents decorate), strict about the keys the
writer actually consumes.

RULING PENDING: `documents.md` §1.2 reconciles the error `path` format to JSON
Pointer (`/blocks/0/runs/1/text`) and `message` to sentence case with a trailing
period. Both messages and paths below are the SHIPPED PHP strings, byte for
byte, because they are the only executable reference and a port must not cast
the deciding vote on an open ruling. When U3 lands, this file and its peers
change together.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Iterable
from typing import Any

from ..helpers.chart import SUPPORTED_TYPES as SUPPORTED_CHART_TYPES
from ..helpers.chart import point_value
from ..helpers.php import (
    debug_type,
    finite_number,
    is_list,
    is_php_int,
    php_base64_decode,
    php_int,
    php_round,
    php_str,
)
from ..writer import named_images, template_section
from . import comments, doc_styles, nesting, revisions, run_walk, shapes
from ._numbers import finite
from .schema import Schema

_HEX6 = re.compile(r"^#[0-9A-Fa-f]{6}\Z")
_IMAGE_SRC = re.compile(r"^data:image/(png|jpe?g);base64,")
_HEX_BAND_RE = re.compile(r"^#[0-9A-Fa-f]{6}\Z")
_BAND_IMAGE = re.compile(r"^data:image/(png|jpe?g);base64,(.*)$", re.DOTALL)


def _error(path: str, message: str, code: str | None = None) -> dict[str, str]:
    """One error. `code` is stable and only on the newer refusals, as in PHP."""
    return {"path": path, "message": message} if code is None else {"path": path, "message": message, "code": code}


BORDER_STYLES = ("single", "double", "dashed", "dotted", "none")
BOX_EDGES = ("top", "right", "bottom", "left")
TABLE_EDGES = (*BOX_EDGES, "insideH", "insideV")


def _is_number(value: Any) -> bool:
    """A finite number. An integer past the largest float is not one: JSON gives PHP and Node
    an infinite number for it."""
    return finite(value) is not None


def _check_number(
    value: Any, path: str, label: str, errors: list[dict[str, str]], positive: bool = False
) -> None:
    """A finite number of points, or absent."""
    if value is None:
        return
    if not _is_number(value):
        errors.append(_error(path, f"{label} must be a number of points"))
        return
    if positive and value <= 0:
        errors.append(_error(path, f"{label} must be greater than zero"))


def _check_hex(value: Any, path: str, label: str, errors: list[dict[str, str]]) -> None:
    if value is not None and (not isinstance(value, str) or _HEX6.match(value) is None):
        errors.append(_error(path, f"{label} must be a #RRGGBB hex string"))


def _check_enum(
    value: Any, path: str, label: str, allowed: tuple[str, ...], errors: list[dict[str, str]]
) -> None:
    if value is not None and value not in allowed:
        errors.append(_error(path, f"{label} must be one of: " + ", ".join(allowed)))


def _validate_chart(block: dict, path: str, errors: list[dict[str, str]]) -> None:
    """A chart block. Mirrors PHP `Validator::validateChart()`, messages and paths verbatim.

    Everything `helpers.chart.spec()` needs to draw is checked here, so a valid
    chart is always a drawable one.
    """
    for dim in ("widthPx", "heightPx"):
        value = block.get(dim)
        if value is not None and (not _is_number(value) or value <= 0):
            errors.append(_error(f"{path}.{dim}", f"{dim} must be a positive number of px when present"))
    width = block.get("width")
    if width is not None and (not _is_number(width) or width <= 0 or width > 100):
        errors.append(
            _error(
                f"{path}.width",
                "chart width must be a percentage of the text column, above 0 and at most 100",
            )
        )
    number_format = block.get("numberFormat")
    if number_format is not None and (not isinstance(number_format, str) or number_format == ""):
        errors.append(
            _error(
                f"{path}.numberFormat",
                'numberFormat must be an Excel number format string, e.g. "#,##0" or "0.0%"',
            )
        )
    if block.get("alt") is not None and not isinstance(block["alt"], str):
        errors.append(_error(f"{path}.alt", "alt must be a string when present"))

    option = block.get("option")
    if not isinstance(option, dict):
        errors.append(
            _error(
                f"{path}.option",
                'chart requires an "option" object: an Apache ECharts option, e.g. {"xAxis": '
                '{"type": "category", "data": ["Q1", "Q2"]}, "yAxis": {"type": "value"}, "series": '
                '[{"type": "bar", "name": "Revenue", "data": [120, 135]}]}',
            )
        )
        return
    opt_path = f"{path}.option"

    series = option.get("series")
    if isinstance(series, dict) and series:
        series = [series]
    if not isinstance(series, list) or not series:
        errors.append(
            _error(f"{opt_path}.series", 'chart option requires "series": a list of {type, name, data} objects')
        )
        return

    supported = ", ".join(SUPPORTED_CHART_TYPES)
    kind: str | None = None
    for i, one in enumerate(series):
        ser_path = f"{opt_path}.series[{i}]"
        if not isinstance(one, dict):
            errors.append(_error(ser_path, "a series must be an object ({type, name, data})"))
            continue
        series_type = one.get("type")
        if series_type is None:
            series_type = "bar"
        if not isinstance(series_type, str) or series_type not in SUPPORTED_CHART_TYPES:
            what = f'"{series_type}"' if isinstance(series_type, str) else "that"
            errors.append(
                _error(
                    f"{ser_path}.type",
                    f"series type must be one of: {supported} (a document chart cannot draw {what})",
                )
            )
            continue
        if kind is None:
            kind = series_type
        elif series_type != kind:
            errors.append(
                _error(
                    f"{ser_path}.type",
                    f'every series in a chart must be the same type: this one is "{series_type}", '
                    f'the first is "{kind}"',
                )
            )
        name = one.get("name")
        if name is not None and not isinstance(name, str) and not _is_number(name):
            errors.append(_error(f"{ser_path}.name", "series name must be a string"))
        item_style = one.get("itemStyle")
        _check_hex(
            item_style.get("color") if isinstance(item_style, dict) else None,
            f"{ser_path}.itemStyle.color",
            "series colour",
            errors,
        )

        data = one.get("data")
        if not isinstance(data, list):
            hint = ' (ECharts calls it "data", not "values")' if one.get("values") is not None else ""
            errors.append(_error(f"{ser_path}.data", 'series requires a "data" list of numbers' + hint))
            continue
        for p, point in enumerate(data):
            if point_value(point) is None:
                errors.append(
                    _error(
                        f"{ser_path}.data[{p}]",
                        'a pie point must be {"name": string, "value": number}'
                        if series_type == "pie"
                        else 'a point must be a number, or {"value": number}',
                    )
                )
                continue
            if isinstance(point, dict):
                point_style = point.get("itemStyle")
                _check_hex(
                    point_style.get("color") if isinstance(point_style, dict) else None,
                    f"{ser_path}.data[{p}].itemStyle.color",
                    "point colour",
                    errors,
                )
    if kind == "pie" and len(series) > 1:
        errors.append(_error(f"{opt_path}.series", "a pie chart takes exactly one series"))

    for key in ("xAxis", "yAxis"):
        axis = option.get(key)
        if axis is None:
            continue
        if isinstance(axis, list) and axis:
            axis = axis[0]
        if not isinstance(axis, dict):
            errors.append(_error(f"{opt_path}.{key}", f"{key} must be an object ({{type, data, name}})"))
            continue
        _check_enum(axis.get("type"), f"{opt_path}.{key}.type", f"{key} type", ("category", "value"), errors)
        if axis.get("data") is not None and not isinstance(axis["data"], list):
            errors.append(_error(f"{opt_path}.{key}.data", f"{key}.data must be a list of category labels"))
        for n, label in enumerate(axis["data"] if isinstance(axis.get("data"), list) else []):
            if isinstance(label, (int, float)) and not isinstance(label, bool) and not _is_number(label):
                errors.append(_error(f"{opt_path}.{key}.data[{n}]", "a category label that is a number must be a finite one"))
        if axis.get("name") is not None and not isinstance(axis["name"], str):
            errors.append(_error(f"{opt_path}.{key}.name", f"{key}.name (the axis title) must be a string"))

    colors = option.get("color")
    if colors is not None:
        if not isinstance(colors, list):
            errors.append(_error(f"{opt_path}.color", "option.color must be a list of #RRGGBB colours"))
        else:
            for c, color in enumerate(colors):
                _check_hex(color, f"{opt_path}.color[{c}]", "palette colour", errors)


def _check_sides(value: Any, path: str, label: str, errors: list[dict[str, str]]) -> None:
    if value is None:
        return
    if not isinstance(value, dict):
        errors.append(_error(path, f"{label} must be an object of sides in points"))
        return
    for side in BOX_EDGES:
        _check_number(value.get(side), f"{path}.{side}", side, errors)


def _check_borders(
    value: Any, path: str, label: str, edges: tuple[str, ...], errors: list[dict[str, str]]
) -> None:
    if value is None:
        return
    if not isinstance(value, dict):
        errors.append(_error(path, f"{label} must be an object keyed by edge"))
        return
    for edge in edges:
        border = value.get(edge)
        if border is None:
            continue
        edge_path = f"{path}.{edge}"
        if not isinstance(border, dict):
            errors.append(
                _error(edge_path, "a border must be an object ({style?, width?, color?})")
            )
            continue
        _check_enum(border.get("style"), f"{edge_path}.style", "border style", BORDER_STYLES, errors)
        _check_number(border.get("width"), f"{edge_path}.width", "border width", errors, True)
        _check_hex(border.get("color"), f"{edge_path}.color", "border color", errors)


def _check_paragraph_props(block: dict, path: str, errors: list[dict[str, str]]) -> None:
    """The properties every paragraph-shaped block accepts.

    Shared by ``paragraph``, ``heading`` and a list item, because a heading IS a
    paragraph -- before this, a section label that needed spacing had to be a
    bold paragraph impersonating one.
    """
    _check_enum(block.get("align"), f"{path}.align", "align", Schema.ALIGNMENTS, errors)
    _check_number(block.get("spaceBefore"), f"{path}.spaceBefore", "spaceBefore", errors)
    _check_number(block.get("spaceAfter"), f"{path}.spaceAfter", "spaceAfter", errors)
    _check_number(
        block.get("lineHeight"),
        f"{path}.lineHeight",
        "lineHeight (a multiple of single spacing)",
        errors,
        True,
    )
    _check_number(block.get("indentLeft"), f"{path}.indentLeft", "indentLeft", errors)
    _check_number(block.get("indentRight"), f"{path}.indentRight", "indentRight", errors)
    if block.get("keepNext") is not None and not isinstance(block["keepNext"], bool):
        errors.append(_error(f"{path}.keepNext", "keepNext must be a boolean"))
    _check_hex(block.get("shading"), f"{path}.shading", "shading", errors)
    _check_borders(block.get("borders"), f"{path}.borders", "borders", BOX_EDGES, errors)


#: How deep the walks that refuse a block type follow quotes and cells: as deep as they may go.
_REFUSE_MAX_DEPTH = nesting.MAX_LEVELS


def is_meta_object(meta: Any) -> bool:
    """PHP's `is_array($meta) && ($meta === [] || !array_is_list($meta))`: an
    object, or the empty array PHP decodes `{}` to."""
    return isinstance(meta, dict) or (isinstance(meta, list) and meta == [])


def _validate_meta(meta: Any, errors: list[dict[str, str]]) -> None:
    """`meta` (PHP 0.16.0): an object whose `author` is text. The title is the
    top-level `title`, not `meta.title` -- one slot for dc:title, so the two
    cannot disagree; repair moves a `meta.title` there."""
    if not is_meta_object(meta):
        errors.append(_error("meta", "meta must be an object ({author?})"))
        return
    if not isinstance(meta, dict):
        return
    if "author" in meta and not isinstance(meta["author"], str):
        errors.append(_error("meta.author", "meta author must be text (docProps/core.xml dc:creator)"))
    if "title" in meta:
        errors.append(_error("meta.title", 'the document title is the top-level "title", not meta.title'))


def _validate_page_decoration(page: dict[str, Any], view: dict[str, Any], at: str, errors: list[dict[str, str]]) -> None:
    """The page colour and the frame. PHP `Validator::validatePageDecoration()`."""
    _check_hex(page.get("background"), f"{at}.background", "page background", errors)
    border = page.get("border")
    if border is None:
        return
    if not isinstance(border, dict) and border != []:
        errors.append(_error(f"{at}.border", "page border must be an object ({style?, width?, color?, inset?})"))
        return
    b = border if isinstance(border, dict) else {}
    before = len(errors)
    _check_enum(b.get("style"), f"{at}.border.style", "page border style", BORDER_STYLES, errors)
    _check_frame_number(b.get("width"), f"{at}.border.width", "page border width", True, errors)
    _check_hex(b.get("color"), f"{at}.border.color", "page border color", errors)
    _check_frame_number(b.get("inset"), f"{at}.border.inset", "page border inset", False, errors)
    frame = Schema.page_frame(view)
    if len(errors) == before and frame is not None:
        if 2 * (frame["inset"] + frame["width"]) >= min(Schema.page_size(view)):
            errors.append(_error(f"{at}.border", "page border inset + width must leave room inside the frame on both axes"))


def _check_frame_number(value: Any, path: str, label: str, positive: bool, errors: list[dict[str, str]]) -> None:
    if value is None:
        return
    if not Schema.is_finite_number(value):
        errors.append(_error(path, f"{label} must be a number of points"))
    elif positive and value <= 0:
        errors.append(_error(path, f"{label} must be greater than zero"))
    elif not positive and value < 0:
        errors.append(_error(path, f"{label} must not be negative"))
    elif abs(float(value)) > 10000:
        errors.append(_error(path, f"{label} is out of range"))


def _validate_columns(columns: Any, view: dict[str, Any] | None, path: str, errors: list[dict[str, str]]) -> None:
    """A page's `columns` (Word's `w:cols`): a closed object, a whole `count`, a gap of 0
    or more, `widths` (one per column) and `spaces` (with widths, instead of space, one
    per gap), all of it inside the text width of the page it is on. `view` is the
    document as that page sees it; None checks the shape alone. PHP `validateColumns()`."""

    def bad(where: str, message: str, code: str) -> None:
        errors.append(_error(where, message, code))

    if not isinstance(columns, dict) or not columns:
        bad(path, "columns must be an object ({count, space?, separator?, widths?, spaces?})", "columns_invalid")
        return
    unknown = sum(1 for key in columns if key not in Schema.COLUMNS_KEYS)
    if unknown:
        # The keys are the document's own strings: counted, never echoed.
        bad(
            path,
            f"columns takes only count, space, separator, widths and spaces ({unknown} other key{'' if unknown == 1 else 's'})",
            "columns_invalid",
        )
        return
    count = columns.get("count")
    if not is_php_int(count) or count < 1:
        bad(f"{path}.count", f"columns count must be a whole number from 1 to {Schema.MAX_COLUMNS}", "columns_invalid")
        return
    if count > Schema.MAX_COLUMNS:
        bad(f"{path}.count", f"columns count is at most {Schema.MAX_COLUMNS}, as in Word", "columns_count_exceeded")
        return
    if count == 1:
        if len(columns) > 1:
            bad(path, 'one column takes no other key: {"count": 1}', "columns_invalid")
        return
    before = len(errors)
    if "separator" in columns and not isinstance(columns["separator"], bool):
        bad(f"{path}.separator", "columns separator must be true or false", "columns_invalid")
    if "space" in columns and (not Schema.is_finite_number(columns["space"]) or columns["space"] < 0):
        bad(f"{path}.space", "columns space is the points between columns: a number, 0 or more", "columns_space_invalid")
    widths = columns.get("widths")
    if "spaces" in columns:
        spaces = columns["spaces"]
        if widths is None:
            bad(f"{path}.spaces", "columns spaces go with widths; for equal columns use space", "columns_invalid")
        elif "space" in columns:
            bad(f"{path}.spaces", "columns takes space or spaces, not both", "columns_invalid")
        elif not isinstance(spaces, list) or len(spaces) != count - 1:
            bad(f"{path}.spaces", f"columns spaces must list {count - 1} gaps, one after each column but the last", "columns_space_invalid")
        else:
            for k, gap in enumerate(spaces):
                if not Schema.is_finite_number(gap) or gap < 0:
                    bad(f"{path}.spaces[{k}]", "a column gap is a number of points, 0 or more", "columns_space_invalid")
                    break
    if widths is not None:
        if not isinstance(widths, list) or len(widths) != count:
            bad(f"{path}.widths", f"columns widths must list {count} widths, one per column", "columns_width_invalid")
        else:
            for k, width in enumerate(widths):
                if not Schema.is_finite_number(width) or width < Schema.MIN_COLUMN_WIDTH:
                    bad(
                        f"{path}.widths[{k}]",
                        f"a column width is a number of points, at least {php_str(Schema.MIN_COLUMN_WIDTH)}",
                        "columns_width_invalid",
                    )
                    break
    if view is not None and len(errors) == before and not Schema.columns_fit(columns, Schema.text_twips(view)):
        bad(path, _too_wide(count, Schema.text_width(view)), "columns_too_wide")


def _too_wide(count: int, text_width: float) -> str:
    return (
        f"{count} columns and their gaps do not fit a text width of {php_str(php_round(text_width * 100) / 100)}pt "
        f"with every column at least {php_str(Schema.MIN_COLUMN_WIDTH)}pt"
    )


class Validator:
    """Mirrors `LastWord\\Schema\\Validator`."""

    def __init__(self, image_names: Iterable[str] = ()) -> None:
        # The images the host registered: `image:<name>` may only name one of these.
        self._image_names = list(image_names)
        # Where the blocks being validated live: 'body', 'band' (a `{blocks}` header
        # or footer) or 'footnote'. Word has no footnote in either of the last two.
        self._context = "body"
        # Bytes of the distinct pictures in the document's headers and footers so far, and what
        # is wrong with each: by its data URL, and by its bytes.
        self._band_media = 0
        self._band_sources: dict[str, str | None] = {}
        self._band_images: dict[bytes, str | None] = {}
        # A break's path => the document as its stretch sees it.
        self._stretch_at: dict[str, dict[str, Any]] = {}
        # A top-level block's index => how many columns its stretch has.
        self._columns_at: dict[int, int] = {}

    def validate(self, doc: Any) -> list[dict[str, str]]:
        errors: list[dict[str, str]] = []
        self._context = "body"
        self._band_media = 0
        self._band_sources = {}
        self._band_images = {}

        if not isinstance(doc, dict):
            # PHP's signature takes an array, so this case cannot arise there.
            # Python has no such gate, and returning a structured error beats a
            # TypeError from three frames deeper.
            return [_error("", "document must be an object with a \"blocks\" list")]

        # Before anything walks it: every other rule follows the blocks as deep as they go.
        for path in nesting.too_deep(doc):
            errors.append(
                _error(
                    path,
                    "blocks nest too deep here: the quotes (2 each), tables (3) and text boxes (9) around a block "
                    f"may add up to {nesting.MAX}",
                    "nesting_too_deep",
                )
            )
        if errors:
            return errors

        if "sections" in doc:
            errors.append(_error("sections", "there is no sections key; use pageBreak.page"))

        if "title" in doc and not isinstance(doc["title"], str):
            errors.append(_error("title", "title must be a string when present"))

        if "meta" in doc:
            _validate_meta(doc["meta"], errors)

        if doc.get("defaultFont") is not None and not isinstance(doc["defaultFont"], str):
            errors.append(_error("defaultFont", "defaultFont must be a font family name"))
        _check_number(doc.get("defaultSize"), "defaultSize", "defaultSize", errors, True)
        if doc.get("styles") is not None:
            errors.extend(_error(doc_styles.path_of(at), message) for at, message in doc_styles.problems(doc["styles"]))

        self._stretch_at = {}
        page = doc.get("page")
        if page is not None:
            if not isinstance(page, dict):
                errors.append(
                    _error("page", "page must be an object ({size?, orientation?, margins?})")
                )
            else:
                self._validate_page(page, doc, "page", errors)

        if "blocks" not in doc:
            errors.append(
                _error("blocks", 'missing required key "blocks" (array of block objects)')
            )
            return errors
        if not is_list(doc["blocks"]):
            errors.append(_error("blocks", "blocks must be a list of block objects"))
            return errors

        # Review comments: the list, and every run that anchors one.
        errors.extend(comments.validate(doc))

        # Each break is judged against the document as its stretch sees it: margins
        # it inherits, on the paper it turns to.
        self._columns_at = {}
        for stretch in Schema.stretches(doc):
            if stretch["break"] is not None:
                self._stretch_at[f"blocks[{stretch['break']}]"] = stretch["doc"]
            stretch_page = stretch["doc"].get("page")
            count = Schema.column_count(stretch_page.get("columns") if isinstance(stretch_page, dict) else None)
            self._columns_at.update(dict.fromkeys(stretch["blocks"], count))
            _validate_inherited_columns(stretch, doc, errors)
        self._validate_blocks(doc["blocks"], "blocks", errors)
        _validate_bookmarks(doc, errors)
        drawn = len(shapes.all_shapes(doc["blocks"]))
        if drawn > shapes.MAX_SHAPES:
            message = f"a document holds at most {shapes.MAX_SHAPES} shapes and text boxes (found {drawn})"
            errors.append(_error("blocks", message, "shape_count_exceeded"))
        # Tracked changes: every revision a run or a paragraph carries, across the document.
        errors.extend(revisions.validate(doc))

        return errors

    def _validate_page(self, page: dict[str, Any], view: dict[str, Any], at: str, errors: list[dict[str, str]]) -> None:
        """A page object, wherever it sits: the document's or a break's. `view` is the
        document as this page sees it, so what is judged is what would be drawn."""
        _check_enum(page.get("size"), f"{at}.size", "page size", ("letter", "legal", "a4"), errors)
        _check_enum(page.get("orientation"), f"{at}.orientation", "page orientation", ("portrait", "landscape"), errors)
        _check_sides(page.get("margins"), f"{at}.margins", "page margins", errors)
        margins = page.get("margins")
        for distance in ("header", "footer"):
            value = margins.get(distance) if isinstance(margins, dict) else None
            if value is not None and (not _is_number(value) or not math.isfinite(float(value)) or value < 0):
                errors.append(
                    _error(
                        f"{at}.margins.{distance}",
                        f"page margins {distance} is the distance from the page edge to the "
                        f"{distance}: a number of points, 0 or more (36 by default)",
                    )
                )
        for kind in Schema.PAGE_BANDS:
            band = page.get(kind)
            if band is None:
                continue
            if not isinstance(band, (dict, list)):
                errors.append(
                    _error(f"{at}.{kind}", f"page {kind} must be an object ({{left?, center?, right?, size?, color?}} or {{blocks}})")
                )
                continue
            if isinstance(band, list):
                continue
            if "blocks" in band:
                self._validate_blocks_band(band, kind, at, errors)
                continue
            for slot in ("left", "center", "right"):
                if band.get(slot) is not None and not isinstance(band[slot], str):
                    errors.append(_error(f"{at}.{kind}.{slot}", f"page {kind} {slot} must be text"))
            size = band.get("size")
            if size is not None and (finite_number(size) or 0) <= 0:
                errors.append(_error(f"{at}.{kind}.size", f"page {kind} size must be a positive number of points"))
            color = band.get("color")
            if color is not None and not (isinstance(color, str) and _HEX_BAND_RE.match(color)):
                errors.append(_error(f"{at}.{kind}.color", f"page {kind} color must be #RRGGBB"))
        _validate_page_decoration(page, view, at, errors)
        if at == "page" and "start" in page:
            errors.append(
                _error(
                    "page.start",
                    "start says how a break's stretch begins: put it on a pageBreak's page, not the document's",
                    "section_start_invalid",
                )
            )
        if "columns" in page:
            _validate_columns(page["columns"], view, f"{at}.columns", errors)

    def _validate_blocks_band(self, band: dict, kind: str, at: str, errors: list[dict[str, str]]) -> None:
        """A `{blocks}` header or footer: never mixed with the slot form, the body's
        rules for every block, nothing `Schema.BAND_REFUSED_TYPES` at any depth, and
        every picture's BYTES checked, under a cap each and a cap across the bands.
        PHP `validateBlocksBand()`."""
        mixed = [k for k in ("left", "center", "right", "size", "color") if k in band]
        if mixed:
            errors.append(
                _error(
                    f"{at}.{kind}",
                    f"page {kind} is either {{left, center, right, size, color}} or {{blocks}}, never both "
                    f"(found blocks with {', '.join(mixed)})",
                )
            )
        blocks = band["blocks"]
        path = f"{at}.{kind}.blocks"
        if not is_list(blocks):
            errors.append(_error(path, f"page {kind} blocks must be a list of block objects"))
            return
        outer, self._context = self._context, "band"
        try:
            for i, block in enumerate(blocks):
                if isinstance(block, dict) and block.get("type") in Schema.BAND_REFUSED_TYPES:
                    continue  # refused below; its own rules are beside the point
                self._validate_block(block, f"{path}[{i}]", errors)
        finally:
            self._context = outer
        self._validate_band_content(blocks, path, errors)

    def _validate_band_content(self, blocks: list, path: str, errors: list[dict[str, str]], depth: int = 0) -> None:
        if depth > _REFUSE_MAX_DEPTH:
            return
        for i, block in enumerate(blocks):
            if not isinstance(block, dict):
                continue
            at = f"{path}[{i}]"
            block_type = block.get("type")
            if block_type in Schema.BAND_REFUSED_TYPES:
                errors.append(_error(f"{at}.type", f"a header or footer cannot hold a {block_type} block"))
                continue
            if block_type == "image" and isinstance(block.get("src"), str):
                self._validate_band_image(block["src"], f"{at}.src", errors)
            for inner, inner_at in _inner_blocks(block, at):
                self._validate_band_content(inner, inner_at, errors, depth + 1)

    def _validate_band_image(self, src: str, at: str, errors: list[dict[str, str]]) -> None:
        """Every place that shows a picture is reported, but each distinct one is decoded, and
        counts towards the limit on all of them, once."""
        if src not in self._band_sources:
            self._band_sources[src] = self._band_image_error(src)
        message = self._band_sources[src]
        if message is not None:
            errors.append(_error(at, message))

    def _band_image_error(self, src: str) -> str | None:
        match = _BAND_IMAGE.match(src)
        if match is None:
            return None  # refused as an image already
        data = php_base64_decode(match.group(2))
        if data is None or not template_section.looks_like("png" if match.group(1) == "png" else "jpeg", data):
            return "a header or footer image must be PNG or JPEG bytes matching its data URL type"
        if len(data) > template_section.MEDIA_LIMIT:
            return f"a header or footer image is over {template_section.MEDIA_LIMIT} bytes"
        digest = hashlib.sha256(data).digest()
        if digest not in self._band_images:
            self._band_media += len(data)
            over = self._band_media > template_section.MEDIA_TOTAL_LIMIT
            self._band_images[digest] = (
                f"header and footer images together are over {template_section.MEDIA_TOTAL_LIMIT} bytes" if over else None
            )
        return self._band_images[digest]

    # ─── Blocks ──────────────────────────────────────────────────────────

    def _validate_blocks(self, blocks: Any, path: str, errors: list[dict[str, str]]) -> None:
        for i, block in enumerate(blocks):
            self._validate_block(block, f"{path}[{i}]", errors)

    def _validate_block(self, block: Any, path: str, errors: list[dict[str, str]]) -> None:
        if not isinstance(block, dict):
            errors.append(_error(path, f"block must be an object, got {debug_type(block)}"))
            return
        block_type = block.get("type")
        if not isinstance(block_type, str):
            errors.append(_error(f"{path}.type", 'block is missing its "type" discriminator'))
            return
        if block_type not in Schema.BLOCK_TYPES:
            errors.append(
                _error(
                    f"{path}.type",
                    f'unknown block type "{block_type}" (expected one of: '
                    + ", ".join(Schema.BLOCK_TYPES)
                    + ")",
                )
            )
            return

        if block_type == "heading":
            self._validate_heading(block, path, errors)
        elif block_type == "paragraph":
            self._validate_paragraph(block, path, errors)
        elif block_type == "list":
            self._validate_list(block, path, errors)
        elif block_type == "table":
            self._validate_table(block, path, errors)
        elif block_type == "code":
            self._validate_code(block, path, errors)
        elif block_type == "quote":
            self._validate_quote(block, path, errors)
        elif block_type == "image":
            self._validate_image(block, path, errors)
        elif block_type == "chart":
            _validate_chart(block, path, errors)
        elif block_type == "pageBreak":
            self._validate_page_break(block, path, errors)
        elif block_type == "shape":
            self._validate_shape(block, path, errors)
        elif block_type == "columnBreak":
            self._validate_column_break(path, errors)
        elif block_type == "toc":
            self._validate_toc(block, path, errors)
        # hr carries nothing to check.

    def _validate_shape(self, block: dict[str, Any], path: str, errors: list[dict[str, str]]) -> None:
        """A shape or text box: its own keys, then its blocks under the body's rules less
        what a text box refuses. In a header, footer or footnote it is refused by type
        there, and one inside a text box is `shape_nested`."""
        if self._context in ("band", "footnote"):
            return
        if self._context == "textbox":
            errors.append(_error(path, "a text box cannot hold another shape or text box; put it beside this one", "shape_nested"))
            return
        errors.extend(shapes.validate_own(block, path))
        blocks = block.get("blocks")
        if not isinstance(blocks, list):
            return
        outer, self._context = self._context, "textbox"
        try:
            for i, child in enumerate(blocks):
                if isinstance(child, dict) and child.get("type") in shapes.TEXTBOX_REFUSED_TYPES:
                    continue  # refused below
                self._validate_block(child, f"{path}.blocks[{i}]", errors)
        finally:
            self._context = outer
        errors.extend(shapes.validate_content(blocks, f"{path}.blocks"))

    def _validate_toc(self, block: dict, path: str, errors: list[dict[str, str]]) -> None:
        """A table of contents: `levels` 1-6 when present, and only at the top level of
        the body (a header, a footer and a footnote refuse it by type)."""
        if "levels" in block:
            levels = block["levels"]
            if not is_php_int(levels) or not 1 <= levels <= Schema.MAX_HEADING_LEVEL:
                errors.append(_error(f"{path}.levels", f"toc levels must be an integer from 1 to {Schema.MAX_HEADING_LEVEL}"))
        if self._context == "body" and re.fullmatch(r"blocks\[[0-9]+\]", path) is None:
            errors.append(_error(f"{path}.type", "a toc goes at the top level of the body, not in a quote or a table cell"))

    def _validate_column_break(self, path: str, errors: list[dict[str, str]]) -> None:
        """A column break: top level of the body only (Word breaks a column of the
        section, not of a quote or a cell), in a stretch that has columns."""
        match = re.fullmatch(r"blocks\[([0-9]+)\]", path)
        if self._context != "body" or match is None:
            errors.append(
                _error(
                    f"{path}.type",
                    "a columnBreak goes at the top level of the body, not in a quote or a table cell",
                    "column_break_nested",
                )
            )
        elif self._columns_at.get(int(match.group(1)), 1) < 2:
            errors.append(
                _error(
                    f"{path}.type",
                    'a columnBreak needs columns: this stretch has one; set page.columns ({"count": 2}) or remove the break',
                    "column_break_outside_columns",
                )
            )

    def _validate_page_break(self, block: dict, path: str, errors: list[dict[str, str]]) -> None:
        """A page break, and what it may carry. A page key sitting on the break itself is
        a near-miss: ignored, the agent would think it had turned the page. `page` is a
        page object, on a top-level break, with no background: Word has one page colour
        per document. Mirrors PHP `Validator::validatePageBreak()`, messages and paths
        verbatim.
        """
        for key in Schema.PAGE_BREAK_NEAR_MISS_KEYS:
            if key in block:
                errors.append(_error(f"{path}.{key}", f"a pageBreak has no {key} key; use pageBreak.page"))
        page = block.get("page")
        if page is None:
            return
        if not Schema.is_page_object(page):
            errors.append(
                _error(
                    f"{path}.page",
                    "page on a break must be an object of page settings, {} for a new stretch with nothing changed",
                )
            )
            return
        if re.fullmatch(r"blocks\[\d+\]", path) is None:
            errors.append(
                _error(
                    f"{path}.page",
                    "page settings go on a top-level page break; a break nested in a quote or a "
                    "table cell cannot change the page",
                )
            )
            return
        if not isinstance(page, dict):
            return
        if "background" in page:
            errors.append(
                _error(
                    f"{path}.page.background",
                    "a document has one page colour: set background on the top-level page, not on a break",
                )
            )
            page = {key: value for key, value in page.items() if key != "background"}
        if "start" in page:
            start = page["start"]
            if start not in Schema.SECTION_STARTS:
                errors.append(
                    _error(
                        f"{path}.page.start",
                        'start is "nextPage" (a new page, the default) or "continuous" (the same page, to change columns there)',
                        "section_start_invalid",
                    )
                )
            elif start == "continuous":
                other = [k for k in page if k in Schema.PAGE_BREAK_NEAR_MISS_KEYS and k not in Schema.CONTINUOUS_KEYS]
                if other:
                    errors.append(
                        _error(
                            f"{path}.page",
                            f"a continuous break changes only columns; {', '.join(other)} need a new page: "
                            "drop start, or move them to a break of their own",
                            "section_continuous_invalid",
                        )
                    )
        self._validate_page(page, self._stretch_at.get(path, {"page": page}), f"{path}.page", errors)

    def _validate_heading(self, block: dict, path: str, errors: list[dict[str, str]]) -> None:
        level: Any = block.get("level")
        is_int = isinstance(level, int) and not isinstance(level, bool)
        is_whole_float = isinstance(level, float) and level == php_int(level)
        if not is_int and not is_whole_float:
            errors.append(
                _error(
                    f"{path}.level",
                    f'heading requires an integer "level" (1-{Schema.MAX_HEADING_LEVEL})',
                )
            )
        elif level < 1 or level > Schema.MAX_HEADING_LEVEL:
            errors.append(
                _error(
                    f"{path}.level",
                    f"heading level {_level_text(level)} is out of range "
                    f"1-{Schema.MAX_HEADING_LEVEL}",
                )
            )
        self._validate_runs(block.get("runs"), f"{path}.runs", errors)
        _check_paragraph_props(block, path, errors)

    def _validate_paragraph(self, block: dict, path: str, errors: list[dict[str, str]]) -> None:
        self._validate_runs(block.get("runs"), f"{path}.runs", errors)
        _check_paragraph_props(block, path, errors)

    def _validate_list(self, block: dict, path: str, errors: list[dict[str, str]]) -> None:
        items: Any = block.get("items")
        if not is_list(items):
            errors.append(_error(f"{path}.items", 'list requires an "items" array'))
            return
        self._validate_list_items(items, f"{path}.items", errors)

    def _validate_list_items(
        self, items: Any, path: str, errors: list[dict[str, str]]
    ) -> None:
        for i, item in enumerate(items):
            item_path = f"{path}[{i}]"
            if not isinstance(item, dict):
                errors.append(_error(item_path, 'list item must be an object with "runs"'))
                continue
            self._validate_runs(item.get("runs"), f"{item_path}.runs", errors)
            _check_paragraph_props(item, item_path, errors)
            if item.get("children") is not None:
                if not is_list(item["children"]):
                    errors.append(
                        _error(f"{item_path}.children", "children must be a list of list items")
                    )
                else:
                    self._validate_list_items(
                        item["children"], f"{item_path}.children", errors
                    )

    def _validate_table(self, block: dict, path: str, errors: list[dict[str, str]]) -> None:
        _check_enum(
            block.get("align"), f"{path}.align", "table align", ("left", "center", "right"), errors
        )
        _check_borders(
            block.get("borders"), f"{path}.borders", "table borders", TABLE_EDGES, errors
        )
        _check_sides(block.get("cellPadding"), f"{path}.cellPadding", "table cellPadding", errors)

        width = block.get("width")
        if width is not None and (not _is_number(width) or width <= 0 or width > 100):
            errors.append(
                _error(
                    f"{path}.width",
                    "table width must be a percentage of the text column, "
                    "above 0 and at most 100",
                )
            )

        widths = block.get("widths")
        if widths is not None:
            if not is_list(widths) or not widths:
                errors.append(
                    _error(
                        f"{path}.widths",
                        "table widths must be a non-empty array of relative column weights",
                    )
                )
            else:
                for i, w in enumerate(widths):
                    if not _is_number(w) or w < 0:
                        errors.append(
                            _error(
                                f"{path}.widths[{i}]",
                                "a column weight must be a non-negative number",
                            )
                        )

        rows: Any = block.get("rows")
        if not is_list(rows):
            errors.append(_error(f"{path}.rows", 'table requires a "rows" array'))
            return
        for r, row in enumerate(rows):
            row_path = f"{path}.rows[{r}]"
            if not isinstance(row, dict) or not is_list(row.get("cells")):
                errors.append(_error(f"{row_path}.cells", 'table row requires a "cells" array'))
                continue
            for c, cell in enumerate(row["cells"]):
                cell_path = f"{row_path}.cells[{c}]"
                if not isinstance(cell, dict) or not is_list(cell.get("blocks")):
                    errors.append(
                        _error(f"{cell_path}.blocks", 'table cell requires a "blocks" array')
                    )
                    continue
                _check_hex(cell.get("shading"), f"{cell_path}.shading", "cell shading", errors)
                _check_borders(
                    cell.get("borders"), f"{cell_path}.borders", "cell borders", BOX_EDGES, errors
                )
                _check_sides(cell.get("padding"), f"{cell_path}.padding", "cell padding", errors)
                _check_enum(
                    cell.get("valign"),
                    f"{cell_path}.valign",
                    "cell valign",
                    ("top", "center", "bottom"),
                    errors,
                )
                for span in ("colSpan", "rowSpan"):
                    value = cell.get(span)
                    if value is not None and (
                        not isinstance(value, int) or isinstance(value, bool) or value < 1
                    ):
                        errors.append(
                            _error(
                                f"{cell_path}.{span}", f"{span} must be an integer of 1 or more"
                            )
                        )
                    elif span == "colSpan" and value is not None and value > Schema.MAX_COL_SPAN:
                        errors.append(
                            _error(f"{cell_path}.colSpan", f"colSpan must be at most {Schema.MAX_COL_SPAN}")
                        )
                self._validate_blocks(cell["blocks"], f"{cell_path}.blocks", errors)

    def _validate_code(self, block: dict, path: str, errors: list[dict[str, str]]) -> None:
        if not isinstance(block.get("text"), str):
            errors.append(_error(f"{path}.text", 'code block requires a string "text"'))
        if block.get("language") is not None and not isinstance(block["language"], str):
            errors.append(
                _error(f"{path}.language", "code language must be a string when present")
            )

    def _validate_quote(self, block: dict, path: str, errors: list[dict[str, str]]) -> None:
        blocks: Any = block.get("blocks")
        if not is_list(blocks):
            errors.append(_error(f"{path}.blocks", 'quote requires a "blocks" array'))
            return
        self._validate_blocks(blocks, f"{path}.blocks", errors)

    def _validate_image(self, block: dict, path: str, errors: list[dict[str, str]]) -> None:
        src = block.get("src")
        if not isinstance(src, str):
            errors.append(_error(f"{path}.src", 'image requires a string "src" data URL'))
        elif src.startswith(named_images.PREFIX):
            # A registered image, by name; resolved at write time.
            name = src[len(named_images.PREFIX) :]
            if name not in self._image_names:
                errors.append(named_images.unknown_error(f"{path}.src", name, self._image_names))
        elif _IMAGE_SRC.match(src) is None:
            errors.append(
                _error(
                    f"{path}.src",
                    "image src must be a PNG or JPEG data URL "
                    "(data:image/png;base64,… or data:image/jpeg;base64,…)",
                )
            )
        for dim in ("widthPx", "heightPx"):
            value = block.get(dim)
            if value is not None and (finite_number(value) or 0) <= 0:
                errors.append(
                    _error(f"{path}.{dim}", f"{dim} must be a positive number when present")
                )
        if block.get("alt") is not None and not isinstance(block["alt"], str):
            errors.append(_error(f"{path}.alt", "alt must be a string when present"))

    # ─── Runs ────────────────────────────────────────────────────────────

    def _validate_runs(self, runs: Any, path: str, errors: list[dict[str, str]]) -> None:
        if not is_list(runs):
            errors.append(_error(path, 'missing "runs" (array of {text, …} run objects)'))
            return
        for i, run in enumerate(runs):
            run_path = f"{path}[{i}]"
            if not isinstance(run, dict):
                errors.append(
                    _error(
                        run_path,
                        f'run must be an object with "text", got {debug_type(run)}',
                    )
                )
                continue
            if not isinstance(run.get("text"), str):
                errors.append(
                    _error(
                        f"{run_path}.text",
                        'a footnote run requires "text": "" (Word numbers the mark)'
                        if "footnote" in run
                        else 'run requires a string "text"',
                    )
                )
            if "bookmark" in run:
                self._validate_bookmark(run, run_path, errors)
            if "field" in run:
                if "footnote" in run:
                    errors.append(_error(f"{run_path}.field", "a footnote mark cannot carry a field; put it on a run of its own"))
                elif self._context == "band":
                    errors.append(
                        _error(
                            f"{run_path}.field",
                            'in a header or footer write the token in the text ("Page {page}"); field is for body text',
                        )
                    )
                elif not Schema.is_field_token(run["field"]):
                    errors.append(
                        _error(
                            f"{run_path}.field",
                            "field must be exactly one field token: {page}, {pages}, {section}, {sectionpages}, "
                            "{author}, {title}, {filename}, {date}, {time}, {date:FORMAT} or {time:FORMAT}",
                        )
                    )
            if "footnote" in run:
                self._validate_footnote(run, run_path, errors)
            for flag in Schema.RUN_FLAGS:
                value = run.get(flag)
                if value is not None and not isinstance(value, bool):
                    errors.append(
                        _error(f"{run_path}.{flag}", f'run flag "{flag}" must be a boolean')
                    )
            if run.get("link") is not None and not isinstance(run["link"], str):
                errors.append(_error(f"{run_path}.link", "run link must be a string URL"))
            for color_key in ("color", "highlight"):
                value = run.get(color_key)
                if value is not None and (
                    not isinstance(value, str) or _HEX6.match(value) is None
                ):
                    errors.append(
                        _error(
                            f"{run_path}.{color_key}",
                            f"run {color_key} must be a #RRGGBB hex string",
                        )
                    )
            if run.get("font") is not None and not isinstance(run["font"], str):
                errors.append(_error(f"{run_path}.font", "run font must be a font family name"))
            _check_number(run.get("size"), f"{run_path}.size", "run size", errors, True)
            _check_number(run.get("letterSpacing"), f"{run_path}.letterSpacing", "run letterSpacing", errors)

    def _validate_bookmark(self, run: dict, run_path: str, errors: list[dict[str, str]]) -> None:
        """A run's `bookmark`: a name (`Schema.BOOKMARK_NAME`), not reserved, on a run of
        body text. Uniqueness is the document's, checked once it is all seen."""
        if self._context == "textbox":
            return  # refused with the text box's content
        name = run["bookmark"]
        message = None
        if "footnote" in run:
            message = "a footnote mark cannot carry a bookmark; put it on the run before it"
        elif self._context == "band":
            message = "a bookmark goes in the body, not in a header or footer"
        elif self._context == "footnote":
            message = "a bookmark goes in the body, not in a footnote"
        elif not Schema.is_bookmark_name(name):
            message = "a bookmark name is a letter, then letters, digits or _, at most 40 characters"
        elif name.startswith(Schema.BOOKMARK_RESERVED_PREFIX):
            message = f"bookmark names starting {Schema.BOOKMARK_RESERVED_PREFIX} are reserved"
        if message is not None:
            errors.append(_error(f"{run_path}.bookmark", message))

    def _validate_footnote(self, run: dict, run_path: str, errors: list[dict[str, str]]) -> None:
        """A footnote run: `{"text": "", "footnote": {"blocks": [...]}}`.

        In the body only; its blocks are the body's rules less
        `Schema.FOOTNOTE_REFUSED_TYPES` at any depth.
        """
        at = f"{run_path}.footnote"
        if self._context == "textbox":
            return  # refused with the text box's content
        if self._context == "band":
            errors.append(_error(at, "a header or footer cannot hold a footnote"))
            return
        if self._context == "footnote":
            errors.append(_error(at, "a footnote cannot hold a footnote"))
            return
        if isinstance(run.get("text"), str) and run["text"] != "":
            errors.append(
                _error(
                    f"{run_path}.text",
                    'a footnote run\'s text must be "": Word numbers the mark. '
                    "Put the text it follows in the run before it",
                )
            )
        note = run["footnote"]
        # PHP: `!is_array($note) || ($note !== [] && array_is_list($note))`.
        # An empty JSON array is an (empty) PHP array, so it reaches the
        # "blocks" check below rather than this one.
        if not isinstance(note, (dict, list)) or (isinstance(note, list) and note != []):
            errors.append(
                _error(
                    at,
                    'footnote must be an object: {"blocks": [{"type": "paragraph", "runs": [{"text": "..."}]}]}',
                )
            )
            return
        blocks = note.get("blocks") if isinstance(note, dict) else None
        if not isinstance(blocks, list) or blocks == []:  # is_list(), spelled so mypy narrows
            errors.append(
                _error(
                    f"{at}.blocks",
                    'footnote requires "blocks": a non-empty list of blocks, e.g. '
                    '[{"type": "paragraph", "runs": [{"text": "Source: ..."}]}]',
                )
            )
            return

        outer, self._context = self._context, "footnote"
        try:
            for i, block in enumerate(blocks):
                if isinstance(block, dict) and block.get("type") in Schema.FOOTNOTE_REFUSED_TYPES:
                    continue  # refused below
                self._validate_block(block, f"{at}.blocks[{i}]", errors)
        finally:
            self._context = outer
        self._refuse_in_footnote(blocks, f"{at}.blocks", errors)

    def _refuse_in_footnote(
        self, blocks: list, path: str, errors: list[dict[str, str]], depth: int = 0
    ) -> None:
        if depth > _REFUSE_MAX_DEPTH:
            return
        for i, block in enumerate(blocks):
            if not isinstance(block, dict):
                continue
            at = f"{path}[{i}]"
            block_type = block.get("type")
            if block_type in Schema.FOOTNOTE_REFUSED_TYPES:
                errors.append(_error(f"{at}.type", f"a footnote cannot hold a {block_type} block"))
                continue
            for inner, inner_at in _inner_blocks(block, at):
                self._refuse_in_footnote(inner, inner_at, errors, depth + 1)


def _validate_bookmarks(doc: dict[str, Any], errors: list[dict[str, str]]) -> None:
    """What only the whole document can say: every body bookmark unique (ignoring case, as
    Word compares them), at most `Schema.MAX_BOOKMARKS` of them and `Schema.MAX_TOCS` toc
    blocks, and every internal link (`"#name"`, in the body, a footnote or a header or
    footer) naming one that exists. PHP `validateBookmarks()`."""
    if sum(1 for b in doc["blocks"] if isinstance(b, dict) and b.get("type") == "toc") > Schema.MAX_TOCS:
        errors.append(_error("blocks", f"a document holds at most {Schema.MAX_TOCS} toc blocks"))

    runs = run_walk.all_runs(doc)
    names: dict[str, str] = {}
    seen: dict[str, str] = {}
    for run, path, where in runs:
        name = run.get("bookmark")
        if (
            where != "body"
            or "footnote" in run
            or not Schema.is_bookmark_name(name)
            or name.startswith(Schema.BOOKMARK_RESERVED_PREFIX)
        ):
            continue
        key = name.lower()
        if key in seen:
            errors.append(
                _error(
                    f"{path}.bookmark",
                    f'bookmark "{name}" is already used at {seen[key]} (names are compared ignoring case, as Word does)',
                )
            )
            continue
        seen[key] = path
        names[key] = name
    if len(seen) > Schema.MAX_BOOKMARKS:
        errors.append(_error("blocks", f"a document holds at most {Schema.MAX_BOOKMARKS} bookmarks (found {len(seen)})"))

    known = list(names.values())
    listed = (", ".join(known[:10]) + (", ..." if len(known) > 10 else "")) if known else "none"
    for run, path, _ in runs:
        link = run.get("link")
        if not isinstance(link, str) or not link.startswith("#"):
            continue
        target = link[1:]
        if not Schema.is_bookmark_name(target):
            errors.append(
                _error(
                    f"{path}.link",
                    'an internal link is "#" and a bookmark name: a letter, then letters, digits or _, at most 40 characters',
                )
            )
        elif target.lower() not in names:
            errors.append(
                _error(
                    f"{path}.link",
                    f'no bookmark named "{target}" in the document (bookmarks: {listed}); '
                    f'put "bookmark": "{target}" on the run to jump to',
                    "bookmark_unknown",
                )
            )


def _validate_inherited_columns(stretch: dict[str, Any], doc: dict[str, Any], errors: list[dict[str, str]]) -> None:
    """Columns a stretch takes from before its break are checked against ITS page, which
    may be narrower: landscape widths carried onto a portrait page."""
    at = stretch["break"]
    if at is None:
        return
    own = doc["blocks"][at].get("page")
    page = stretch["doc"].get("page")
    columns = page.get("columns") if isinstance(page, dict) else None
    if (isinstance(own, dict) and "columns" in own) or not isinstance(columns, dict):
        return
    probe: list[dict[str, str]] = []
    _validate_columns(columns, None, "x", probe)
    if probe:
        return  # its own page reports what is wrong with it
    if not Schema.columns_fit(columns, Schema.text_twips(stretch["doc"])):
        errors.append(
            _error(
                f"blocks[{at}].page.columns",
                "the columns this break carries on from before it: "
                + _too_wide(Schema.column_count(columns), Schema.text_width(stretch["doc"]))
                + "; set columns on this break",
                "columns_too_wide",
            )
        )


def _inner_blocks(block: dict, at: str) -> list[tuple[list, str]]:
    """The block lists a quote or a table holds, each with its path."""
    if block.get("type") == "quote" and isinstance(block.get("blocks"), list):
        return [(block["blocks"], f"{at}.blocks")]
    out: list[tuple[list, str]] = []
    if block.get("type") == "table" and isinstance(block.get("rows"), list):
        for r, row in enumerate(block["rows"]):
            cells = row.get("cells") if isinstance(row, dict) else None
            for c, cell in enumerate(cells if isinstance(cells, list) else []):
                if isinstance(cell, dict) and isinstance(cell.get("blocks"), list):
                    out.append((cell["blocks"], f"{at}.rows[{r}].cells[{c}].blocks"))
    return out


def _level_text(level: Any) -> str:
    """Interpolate a heading level the way PHP's string interpolation does."""
    if isinstance(level, float) and level == php_int(level):
        return str(int(level))
    return php_str(level) if type(level) is int else str(level)
