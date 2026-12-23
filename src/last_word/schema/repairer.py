"""Heuristic repair of near-miss agent output.

Applied by `validate_and_repair()` when strict validation fails:

  - missing / non-list `blocks` -> defaults to []
  - bare string entries (in blocks, runs, list items) -> wrapped
  - `"text"` shorthand on run-bearing blocks -> coerced to runs
  - heading levels clamped to 1-6, numeric strings cast
  - unknown block types dropped -- with the drop retained as an error
  - invalid align / color values dropped rather than failed

`repair()` returns both the repaired document and the notes about what changed,
so `validate_and_repair()` can hand the full story back to the agent.

Repairs are non-destructive on the caller's document: every dict is copied
before it is edited. PHP gets this for free (arrays are values); Python does
not, and mutating an agent's input in place is a bug that only shows up when the
caller reuses the document.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

from ..helpers.php import (
    debug_type,
    is_list,
    is_numeric,
    is_php_int,
    is_scalar,
    php_float,
    php_int,
    php_round,
    php_str,
    php_truthy,
)
from ..helpers.chart import label as chart_label
from . import comments, revisions, run_walk
from .schema import Schema
from .validator import _HEX6, _IMAGE_SRC, Validator, is_meta_object


class Repairer:
    """Mirrors `LastWord\\Schema\\Repairer`."""

    def __init__(self) -> None:
        self._notes: list[dict[str, str]] = []
        # 'body', 'band' (a `{blocks}` header or footer) or 'footnote': where a run is
        # being repaired, and so what it may keep.
        self._context = "body"

    def repair(self, doc: Any) -> dict[str, Any]:
        self._notes = []
        self._context = "body"

        out: dict[str, Any] = dict(doc) if isinstance(doc, dict) else {}
        if not isinstance(doc, dict):
            self._note("", "coerced a non-object document to {}")

        if "title" in out and not isinstance(out["title"], str):
            if is_scalar(out["title"]):
                out["title"] = php_str(out["title"])
                self._note("title", "coerced non-string title to string")
            else:
                del out["title"]
                self._note("title", "dropped non-string title")

        if "meta" in out:
            out = self._repair_meta(out)

        if out.get("blocks") is None or not is_list(out.get("blocks")):
            out["blocks"] = []
            self._note("blocks", 'defaulted missing/invalid "blocks" to []')

        out["blocks"] = self._repair_blocks(out["blocks"], "blocks")
        out = comments.repair(out, self._notes)
        out = revisions.repair(out, self._notes)  # only what is safe to fix
        if isinstance(out.get("page"), dict):
            if "start" in out["page"]:
                out["page"] = {key: value for key, value in out["page"].items() if key != "start"}
                self._note("page.start", "removed start from the document page: it says how a break's stretch begins")
            out["page"] = self._repair_page(out["page"], "page")
        self._repair_columns_fit(out)

        return {"doc": self._repair_bookmarks(out), "notes": self._notes}

    def _repair_bookmarks(self, doc: dict[str, Any]) -> dict[str, Any]:
        """The document-wide half of bookmarks and internal links, once every run is
        repaired: past `Schema.MAX_TOCS` a toc is dropped; a bookmark whose name is taken
        or that is past `Schema.MAX_BOOKMARKS` loses its name; an internal link to no
        bookmark loses its link and keeps its text. PHP `repairBookmarks()`."""
        tocs = 0
        kept: list[Any] = []
        for i, block in enumerate(doc["blocks"]):
            if block.get("type") == "toc":
                tocs += 1
                if tocs > Schema.MAX_TOCS:
                    self._note(f"blocks[{i}]", f"dropped a toc: a document holds at most {Schema.MAX_TOCS}")
                    continue
            kept.append(block)
        doc = {**doc, "blocks": kept}

        seen: dict[str, str] = {}

        def names(run: dict[str, Any], path: str, where: str) -> dict[str, Any]:
            name = run.get("bookmark")
            if where != "body" or not Schema.is_bookmark_name(name):
                return run
            key = name.lower()
            if key in seen:
                self._note(f"{path}.bookmark", f'dropped bookmark "{name}": the name is already used at {seen[key]}')
            elif len(seen) >= Schema.MAX_BOOKMARKS:
                self._note(f"{path}.bookmark", f"dropped a bookmark: a document holds at most {Schema.MAX_BOOKMARKS}")
            else:
                seen[key] = path
                return run
            return {k: v for k, v in run.items() if k != "bookmark"}

        def links(run: dict[str, Any], path: str, where: str) -> dict[str, Any]:
            link = run.get("link")
            if isinstance(link, str) and link.startswith("#") and run_walk.ascii_lower(link[1:]) not in seen:
                self._note(f"{path}.link", f'dropped the link to "{link}": no bookmark of that name; the text stays')
                return {k: v for k, v in run.items() if k != "link"}
            return run

        return run_walk.map_runs(run_walk.map_runs(doc, names), links)

    def _repair_toc(self, block: dict[str, Any], path: str) -> dict[str, Any] | None:
        """A table of contents: `levels` coerced and clamped to 1-6 (dropped when it is
        not a number); one nested in a quote or a table cell is dropped."""
        if self._context == "body" and re.fullmatch(r"blocks\[[0-9]+\]", path) is None:
            self._note(path, "dropped a toc: it goes at the top level of the body, not in a quote or a table cell")
            return None
        if "levels" not in block:
            return {"type": "toc"}
        levels = block["levels"]
        if not is_php_int(levels) and not (is_numeric(levels) and php_int(levels) == php_float(levels)):
            self._note(f"{path}.levels", "dropped toc levels that are not a whole number")
            return {"type": "toc"}
        clamped = max(1, min(Schema.MAX_HEADING_LEVEL, php_int(levels)))
        if type(levels) is not int or clamped != levels:
            self._note(f"{path}.levels", f"set toc levels {php_str(levels)} to {clamped}")
        return {"type": "toc", "levels": clamped}

    def _repair_columns_shape(self, columns: Any, path: str) -> dict[str, Any] | None:
        """A `columns` value's shape: not an object, or no usable count, and it goes (None);
        a count past the most is clamped; unknown keys go; a bad gap becomes 0 or the
        default; bad `widths` or `spaces` go, so the columns are equal. Whether it FITS is
        `_repair_columns_fit()`'s question. PHP `repairColumnsShape()`."""
        if not isinstance(columns, dict) or not columns:
            self._note(path, "removed columns that are not an object: one column")
            return None
        count = columns.get("count")
        if isinstance(count, str) and re.match(r"^\s*\d+\s*$", count, re.ASCII):
            count = php_int(count)
        elif isinstance(count, float) and abs(count) < 1e9 and count == math.floor(count):
            count = int(count)
        if not is_php_int(count) or count < 1:
            self._note(path, "removed columns with no whole count of 1 or more: one column")
            return None
        if count > Schema.MAX_COLUMNS:
            self._note(f"{path}.count", f"set columns count {count} to {Schema.MAX_COLUMNS}, the most Word allows")
            count = Schema.MAX_COLUMNS
        unknown = sum(1 for key in columns if key not in Schema.COLUMNS_KEYS)
        if unknown:
            # The keys are the document's own strings: counted, never echoed.
            self._note(
                path,
                f"dropped {unknown} key{'' if unknown == 1 else 's'} columns does not take (count, space, separator, widths, spaces)",
            )
        if count == 1:
            if len(columns) > 1:
                self._note(path, 'one column takes no other key: kept {"count": 1}')
            return {"count": 1}
        out: dict[str, Any] = {"count": count}
        if "space" in columns:
            space = columns["space"]
            if Schema.is_finite_number(space) and space >= 0:
                out["space"] = space
            elif Schema.is_finite_number(space):
                out["space"] = 0
                self._note(f"{path}.space", "set a negative column gap to 0")
            else:
                self._note(f"{path}.space", f"dropped a column gap that is not a number: {php_str(Schema.COLUMN_SPACE_DEFAULT)}pt")
        if "separator" in columns:
            if not isinstance(columns["separator"], bool):
                self._note(f"{path}.separator", "coerced the column separator to true or false")
            if php_truthy(columns["separator"]):
                out["separator"] = True
        widths = columns.get("widths")
        if widths is not None:
            if (
                isinstance(widths, list)
                and len(widths) == count
                and all(Schema.is_finite_number(w) and w >= Schema.MIN_COLUMN_WIDTH for w in widths)
            ):
                out["widths"] = widths
            else:
                self._note(
                    f"{path}.widths",
                    "dropped column widths that are not one number of at least "
                    f"{php_str(Schema.MIN_COLUMN_WIDTH)}pt per column: equal columns",
                )
        if "spaces" in columns:
            spaces = columns["spaces"]
            if (
                "widths" in out
                and "space" not in columns
                and isinstance(spaces, list)
                and len(spaces) == count - 1
                and all(Schema.is_finite_number(gap) and gap >= 0 for gap in spaces)
            ):
                out["spaces"] = spaces
            else:
                self._note(
                    f"{path}.spaces",
                    "dropped column gaps that are not one number of 0 or more per gap, with widths and without space",
                )
        # In the agent's own order: a repair changes values, not the layout of the JSON.
        return {key: out[key] for key in columns if key in out}

    def _repair_columns_fit(self, doc: dict[str, Any]) -> None:
        """What only the whole document can say about columns: each stretch's columns fit
        ITS text width, inherited ones included (fixed on the break that narrows the page),
        and a column break sits in a stretch that has columns. Edits `doc`, which is this
        repair's own copy. PHP `repairColumnsFit()`."""
        blocks = doc["blocks"]
        counts: dict[int, int] = {}
        page = doc.get("page")
        carried = page.get("columns") if isinstance(page, dict) else None
        for stretch in Schema.stretches(doc):
            at = stretch["break"]
            own = page if at is None else blocks[at].get("page")
            columns = own["columns"] if isinstance(own, dict) and "columns" in own else carried
            if isinstance(columns, dict):
                fitted = Schema.fit_columns(columns, Schema.text_twips(stretch["doc"]))
                if fitted != columns:
                    path = "page.columns" if at is None else f"blocks[{at}].page.columns"
                    width = php_str(php_round(Schema.text_width(stretch["doc"]) * 100) / 100)
                    self._note(
                        path,
                        f"set columns to {json.dumps(fitted, separators=(',', ':'))}: as given they do not fit the text width of {width}pt",
                    )
                    # `own` is a copy this repair made, or `[]`, which PHP reads as `{}`.
                    if at is None:
                        doc["page"] = {**own, "columns": fitted}
                    else:
                        blocks[at] = {**blocks[at], "page": {**(own if isinstance(own, dict) else {}), "columns": fitted}}
                    columns = fitted
            carried = columns
            counts.update(dict.fromkeys(stretch["blocks"], Schema.column_count(columns)))
        kept = []
        for i, block in enumerate(blocks):
            if block.get("type") == "columnBreak" and counts.get(i, 1) < 2:
                self._note(f"blocks[{i}]", "dropped a columnBreak: its stretch has one column")
                continue
            kept.append(block)
        doc["blocks"] = kept

    def _repair_page(self, page: dict[str, Any], at: str) -> dict[str, Any]:
        """A page object, the document's or a break's: its decoration, and the blocks of
        its bands. Returns a copy; never edits it. A band that mixes slots and blocks
        keeps both: which half was meant is a guess."""
        page = self._repair_page_decoration(dict(page), at)
        if "columns" in page:
            columns = self._repair_columns_shape(page["columns"], f"{at}.columns")
            if columns is None:
                del page["columns"]
            else:
                page["columns"] = columns
        for kind in Schema.PAGE_BANDS:
            band = page.get(kind)
            if not isinstance(band, dict) or not is_list(band.get("blocks")):
                continue
            path = f"{at}.{kind}.blocks"
            outer, self._context = self._context, "band"
            try:
                blocks = self._drop_refused(self._repair_blocks(band["blocks"], path), path)
            finally:
                self._context = outer
            page[kind] = {**band, "blocks": blocks}
        return page

    def _repair_page_decoration(self, page: dict[str, Any], at: str) -> dict[str, Any]:
        """A page colour or frame that does not validate is removed with a note: a
        document without its frame is better than no document, and guessing a colour
        or a frame is not repair. PHP `repairPageDecoration()`."""
        for key in ("background", "border"):
            if key not in page:
                continue
            probe = {"page": {k: v for k, v in page.items() if k in ("size", "orientation", key)}, "blocks": []}
            bad = [e for e in Validator().validate(probe) if e["path"].startswith("page." + key)]
            if bad:
                del page[key]
                self._note(f"{at}.{key}", f"removed an invalid page {key}: " + bad[0]["message"])
        return page

    def _repair_meta(self, doc: dict[str, Any]) -> dict[str, Any]:
        """`meta` (PHP 0.16.0 `repairMeta()`): `meta.title` moves to the top-level
        `title` when there is none -- first, as PHP's `['title' => ...] + $doc`
        puts it -- and is dropped when there is; a scalar author is coerced to
        text and any other non-text author dropped; a `meta` that is not an
        object is dropped. Each with a note. Copies `meta` before editing it.
        """
        meta = doc["meta"]
        if not is_meta_object(meta):
            del doc["meta"]
            self._note("meta", "dropped a meta that is not an object")
            return doc
        meta = dict(meta) if isinstance(meta, dict) else meta
        if isinstance(meta, dict) and "title" in meta:
            if "title" not in doc and isinstance(meta["title"], str):
                doc = {"title": meta["title"], **doc}
                self._note("meta.title", "moved meta.title to the document title")
            else:
                self._note("meta.title", 'dropped meta.title: the document title is the top-level "title"')
            del meta["title"]
        if isinstance(meta, dict) and "author" in meta and not isinstance(meta["author"], str):
            if is_scalar(meta["author"]):
                meta["author"] = php_str(meta["author"])
                self._note("meta.author", "coerced a non-text author to text")
            else:
                del meta["author"]
                self._note("meta.author", "dropped a non-text author")
        doc["meta"] = meta
        return doc

    # ─── Blocks ──────────────────────────────────────────────────────────

    def _repair_blocks(self, blocks: Any, path: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for i, block in enumerate(blocks):
            repaired = self._repair_block(block, f"{path}[{i}]")
            if repaired is not None:
                out.append(repaired)
        return out

    def _repair_block(self, block: Any, path: str) -> dict[str, Any] | None:
        """None means: drop the block."""
        if isinstance(block, str):
            self._note(path, "coerced bare string block to a paragraph")
            return {"type": "paragraph", "runs": [{"text": block}]}
        if not isinstance(block, dict):
            self._note(path, f"dropped non-object block ({debug_type(block)})")
            return None

        block = dict(block)
        block_type = block.get("type")
        if not isinstance(block_type, str):
            # A run-shaped or text-shaped object without a type -> paragraph.
            if block.get("runs") is not None or block.get("text") is not None:
                block["type"] = "paragraph"
                block_type = "paragraph"
                self._note(f"{path}.type", 'defaulted missing block type to "paragraph"')
            else:
                self._note(path, 'dropped block without a usable "type"')
                return None

        if block_type not in Schema.BLOCK_TYPES:
            self._note(f"{path}.type", f'dropped block with unknown type "{block_type}"')
            return None

        if block_type == "heading":
            return self._repair_heading(block, path)
        if block_type == "paragraph":
            return self._repair_paragraph(block, path)
        if block_type == "list":
            return self._repair_list(block, path)
        if block_type == "table":
            return self._repair_table(block, path)
        if block_type == "code":
            return self._repair_code(block, path)
        if block_type == "quote":
            return self._repair_quote(block, path)
        if block_type == "image":
            return self._repair_image(block, path)
        if block_type == "chart":
            return self._repair_chart(block, path)
        if block_type == "pageBreak":
            return self._repair_page_break(block, path)
        if block_type == "toc":
            return self._repair_toc(block, path)
        if block_type == "columnBreak":
            # One in a stretch with a single column goes in `_repair_columns_fit()`.
            if self._context != "body" or re.fullmatch(r"blocks\[[0-9]+\]", path) is None:
                self._note(path, "dropped a columnBreak: it goes at the top level of the body, not in a quote or a table cell")
                return None
            return {"type": "columnBreak"}
        return {"type": "hr"}

    def _repair_page_break(self, block: dict[str, Any], path: str) -> dict[str, Any]:
        """A page break. `page` stays, and page keys typed on the break itself move into
        it, each with a note: rewriting a break to the bare break would silently undo an
        orientation change and still report success. A background goes, also with a note.
        Anything else on the break is dropped, as it always was. PHP `repairPageBreak()`.
        """
        page = block.get("page")
        moved: dict[str, Any] = {}
        for key in Schema.PAGE_BREAK_NEAR_MISS_KEYS:
            if key not in block:
                continue
            if isinstance(page, dict) and key in page:
                self._note(f"{path}.{key}", f"dropped {key} from the break: its page already says what it is")
                continue
            moved[key] = block[key]
            self._note(f"{path}.{key}", f'moved {key} into the break\'s "page": a break\'s page settings go there')
        if moved:
            page = {**page, **moved} if isinstance(page, dict) else moved
        if page is None:
            return {"type": "pageBreak"}
        if not Schema.is_page_object(page):
            self._note(f"{path}.page", "removed: page on a break must be an object of page settings, {} for a new stretch with nothing changed")
            return {"type": "pageBreak"}
        if re.fullmatch(r"blocks\[\d+\]", path) is None:
            self._note(f"{path}.page", "removed: page settings go on a top-level page break; a break nested in a quote or a table cell cannot change the page")
            return {"type": "pageBreak"}
        if isinstance(page, dict) and "background" in page:
            page = {key: value for key, value in page.items() if key != "background"}
            self._note(f"{path}.page.background", "removed background from the break: a document has one page colour")
        if isinstance(page, dict) and "start" in page:
            if page["start"] not in Schema.SECTION_STARTS:
                page = {key: value for key, value in page.items() if key != "start"}
                self._note(f"{path}.page.start", "removed a start that is not nextPage or continuous: the break starts a new page")
            elif page["start"] == "continuous" and any(
                key in Schema.PAGE_BREAK_NEAR_MISS_KEYS and key not in Schema.CONTINUOUS_KEYS for key in page
            ):
                page = {key: value for key, value in page.items() if key != "start"}
                self._note(
                    f"{path}.page.start",
                    "removed start continuous: the break changes more than columns, so it starts a new page and keeps every change",
                )
        return {"type": "pageBreak", "page": self._repair_page(page, f"{path}.page") if isinstance(page, dict) else page}

    def _repair_heading(self, block: dict[str, Any], path: str) -> dict[str, Any]:
        level = block.get("level", 1)
        if not isinstance(level, int) or isinstance(level, bool):
            level = php_int(level) if is_numeric(level) else 1
            self._note(f"{path}.level", "coerced heading level to an integer")
        clamped = max(1, min(Schema.MAX_HEADING_LEVEL, level))
        if clamped != level:
            self._note(f"{path}.level", f"clamped heading level {level} to {clamped}")
        block["level"] = clamped
        block["runs"] = self._repair_runs(block, path)
        return block

    def _repair_paragraph(self, block: dict[str, Any], path: str) -> dict[str, Any]:
        block["runs"] = self._repair_runs(block, path)
        if block.get("align") is not None and block["align"] not in Schema.ALIGNMENTS:
            self._note(f"{path}.align", "dropped invalid align value")
            del block["align"]
        return block

    def _repair_list(self, block: dict[str, Any], path: str) -> dict[str, Any]:
        items: Any = block.get("items")
        if not is_list(items):
            self._note(f"{path}.items", "defaulted missing list items to []")
            items = []
        block["items"] = self._repair_list_items(items, f"{path}.items")
        if block.get("ordered") is not None and not isinstance(block["ordered"], bool):
            block["ordered"] = php_truthy(block["ordered"])
            self._note(f"{path}.ordered", "coerced ordered flag to boolean")
        return block

    def _repair_list_items(self, items: Any, path: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for i, item in enumerate(items):
            item_path = f"{path}[{i}]"
            if isinstance(item, str):
                self._note(item_path, "coerced bare string list item to {runs}")
                out.append({"runs": [{"text": item}]})
                continue
            if not isinstance(item, dict):
                self._note(item_path, "dropped non-object list item")
                continue
            item = dict(item)
            item["runs"] = self._repair_runs(item, item_path)
            if item.get("children") is not None:
                if is_list(item["children"]):
                    item["children"] = self._repair_list_items(
                        item["children"], f"{item_path}.children"
                    )
                    if item["children"] == []:
                        del item["children"]
                else:
                    del item["children"]
                    self._note(f"{item_path}.children", "dropped invalid children")
            out.append(item)
        return out

    def _repair_table(self, block: dict[str, Any], path: str) -> dict[str, Any]:
        rows: Any = block.get("rows")
        if not is_list(rows):
            self._note(f"{path}.rows", "defaulted missing table rows to []")
            rows = []
        out_rows: list[dict[str, Any]] = []
        for r, row in enumerate(rows):
            row_path = f"{path}.rows[{r}]"
            if not isinstance(row, dict):
                self._note(row_path, "dropped non-object table row")
                continue
            row = dict(row)
            cells: Any = row.get("cells")
            if not is_list(cells):
                self._note(f"{row_path}.cells", "defaulted missing cells to []")
                cells = []
            out_cells: list[dict[str, Any]] = []
            for c, cell in enumerate(cells):
                cell_path = f"{row_path}.cells[{c}]"
                if isinstance(cell, str):
                    self._note(cell_path, "coerced bare string cell to {blocks: [paragraph]}")
                    out_cells.append(
                        {"blocks": [{"type": "paragraph", "runs": [{"text": cell}]}]}
                    )
                    continue
                if not isinstance(cell, dict):
                    self._note(cell_path, "dropped non-object table cell")
                    continue
                cell = dict(cell)
                cell_blocks = cell.get("blocks")
                if not is_list(cell_blocks):
                    if isinstance(cell.get("text"), str):
                        self._note(
                            f"{cell_path}.blocks",
                            'coerced cell "text" shorthand to a paragraph block',
                        )
                        cell_blocks = [
                            {"type": "paragraph", "runs": [{"text": cell["text"]}]}
                        ]
                        del cell["text"]
                    else:
                        self._note(f"{cell_path}.blocks", "defaulted missing cell blocks to []")
                        cell_blocks = []
                cell["blocks"] = self._repair_blocks(cell_blocks, f"{cell_path}.blocks")
                span = cell.get("colSpan")
                if isinstance(span, int) and not isinstance(span, bool) and span > Schema.MAX_COL_SPAN:
                    # `{span}` would raise past 4300 digits, so a span no real
                    # document has is named by its limit, not printed.
                    shown = span if span < 10**18 else "over 10^18"
                    self._note(f"{cell_path}.colSpan", f"clamped colSpan {shown} to {Schema.MAX_COL_SPAN}")
                    cell["colSpan"] = Schema.MAX_COL_SPAN
                out_cells.append(cell)
            row["cells"] = out_cells
            if row.get("header") is not None and not isinstance(row["header"], bool):
                row["header"] = php_truthy(row["header"])
                self._note(f"{row_path}.header", "coerced header flag to boolean")
            out_rows.append(row)
        block["rows"] = out_rows
        return block

    def _repair_code(self, block: dict[str, Any], path: str) -> dict[str, Any]:
        if not isinstance(block.get("text"), str):
            if is_scalar(block.get("text")):
                block["text"] = php_str(block["text"])
                self._note(f"{path}.text", "coerced code text to string")
            else:
                block["text"] = ""
                self._note(f"{path}.text", 'defaulted missing code text to ""')
        if block.get("language") is not None and not isinstance(block["language"], str):
            del block["language"]
            self._note(f"{path}.language", "dropped non-string code language")
        return block

    def _repair_quote(self, block: dict[str, Any], path: str) -> dict[str, Any]:
        blocks: Any = block.get("blocks")
        if not is_list(blocks):
            if isinstance(block.get("text"), str):
                self._note(
                    f"{path}.blocks", 'coerced quote "text" shorthand to a paragraph block'
                )
                blocks = [{"type": "paragraph", "runs": [{"text": block["text"]}]}]
                del block["text"]
            else:
                self._note(f"{path}.blocks", "defaulted missing quote blocks to []")
                blocks = []
        block["blocks"] = self._repair_blocks(blocks, f"{path}.blocks")
        return block

    def _repair_image(self, block: dict[str, Any], path: str) -> dict[str, Any] | None:
        src = block.get("src")
        if not isinstance(src, str) or _IMAGE_SRC.match(src) is None:
            self._note(f"{path}.src", "dropped image without a usable PNG/JPEG data URL src")
            return None
        for dim in ("widthPx", "heightPx"):
            value = block.get(dim)
            if value is not None and (not is_numeric(value) or php_float(value) <= 0):
                del block[dim]
                self._note(f"{path}.{dim}", f"dropped invalid {dim}")
        if block.get("alt") is not None and not isinstance(block["alt"], str):
            del block["alt"]
            self._note(f"{path}.alt", "dropped non-string alt")
        return block

    def _repair_chart(self, block: dict[str, Any], path: str) -> dict[str, Any] | None:
        """A chart block. Mirrors PHP `Repairer::repairChart()`.

        Repairs the SHORTHAND an agent reaches for -- `{chartType, title,
        categories, series: [{name, values, color}]}`, where `chartType` takes
        Word's words (column, bar = horizontal, line, pie) -- into the ECharts
        option it stands for, and `series[].values` into `data`. A chart that
        still cannot be drawn is dropped, with the reason kept.
        """
        if not isinstance(block.get("option"), dict) and isinstance(block.get("series"), list):
            block = _chart_from_shorthand(block)
            self._note(
                f"{path}.option",
                "converted the chart shorthand (chartType / categories / series[].values) to an ECharts option",
            )

        option = block.get("option")
        if isinstance(option, dict) and isinstance(option.get("series"), list):
            option = dict(option)
            series_list = list(option["series"])
            for i, series in enumerate(series_list):
                if isinstance(series, dict) and series.get("data") is None and isinstance(series.get("values"), list):
                    series = {k: v for k, v in series.items() if k != "values"}
                    series["data"] = series_list[i]["values"]
                    series_list[i] = series
                    self._note(
                        f"{path}.option.series[{i}].data",
                        'renamed series "values" to "data", as ECharts names it',
                    )
            option["series"] = series_list
            block["option"] = option

        for dim in ("widthPx", "heightPx"):
            value = block.get(dim)
            if value is not None and (not _is_number(value) or value <= 0):
                del block[dim]
                self._note(f"{path}.{dim}", f"dropped invalid {dim}")
        width = block.get("width")
        if width is not None and (not _is_number(width) or width <= 0 or width > 100):
            del block["width"]
            self._note(f"{path}.width", "dropped invalid chart width")
        number_format = block.get("numberFormat")
        if number_format is not None and (not isinstance(number_format, str) or number_format == ""):
            del block["numberFormat"]
            self._note(f"{path}.numberFormat", "dropped invalid numberFormat")
        if block.get("alt") is not None and not isinstance(block["alt"], str):
            del block["alt"]
            self._note(f"{path}.alt", "dropped non-string alt")

        if Validator().validate({"blocks": [block]}):
            self._note(path, "dropped a chart that cannot be drawn (see Agent::validate() for why)")
            return None
        return block

    # ─── Runs ────────────────────────────────────────────────────────────

    def _repair_runs(self, owner: dict[str, Any], path: str) -> list[dict[str, Any]]:
        """Repair a run-bearing block/item -- including the `"text"` string
        shorthand agents love to emit."""
        runs: Any = owner.get("runs")
        if not is_list(runs):
            if isinstance(owner.get("text"), str):
                self._note(f"{path}.runs", 'coerced "text" string shorthand to runs')
                return [{"text": owner["text"]}]
            if isinstance(runs, str):
                self._note(f"{path}.runs", "coerced string runs to a single run")
                return [{"text": runs}]
            self._note(f"{path}.runs", "defaulted missing runs to []")
            return []

        out: list[dict[str, Any]] = []
        for i, run in enumerate(runs):
            run_path = f"{path}.runs[{i}]"
            if isinstance(run, str):
                self._note(run_path, "coerced bare string run to {text}")
                out.append({"text": run})
                continue
            if not isinstance(run, dict):
                self._note(run_path, "dropped non-object run")
                continue
            run = dict(run)
            if "footnote" in run:
                out.extend(self._repair_footnote_run(run, run_path))
                continue
            if not isinstance(run.get("text"), str):
                if is_scalar(run.get("text")):
                    run["text"] = php_str(run["text"])
                    self._note(f"{run_path}.text", "coerced run text to string")
                else:
                    self._note(run_path, "dropped run without text")
                    continue
            for flag in Schema.RUN_FLAGS:
                if run.get(flag) is not None and not isinstance(run[flag], bool):
                    run[flag] = php_truthy(run[flag])
                    self._note(f"{run_path}.{flag}", f"coerced {flag} flag to boolean")
            for color_key in ("color", "highlight"):
                value = run.get(color_key)
                if value is not None and (
                    not isinstance(value, str) or _HEX6.match(php_str(value)) is None
                ):
                    del run[color_key]
                    self._note(f"{run_path}.{color_key}", f"dropped invalid {color_key}")
            if run.get("link") is not None and not isinstance(run["link"], str):
                del run["link"]
                self._note(f"{run_path}.link", "dropped non-string link")
            if "bookmark" in run:
                name = run["bookmark"]
                if self._context != "body":
                    del run["bookmark"]
                    holder = {"band": "header or footer", "textbox": "text box"}.get(self._context, "footnote")
                    self._note(f"{run_path}.bookmark", f"dropped a bookmark: a {holder} cannot hold one")
                elif not Schema.is_bookmark_name(name) or name.startswith(Schema.BOOKMARK_RESERVED_PREFIX):
                    del run["bookmark"]
                    self._note(
                        f"{run_path}.bookmark",
                        "dropped a bookmark whose name is not a letter, then letters, digits or _, "
                        "at most 40 characters (or is reserved)",
                    )
            if "field" in run:
                field = run.pop("field")
                if not Schema.is_field_token(field):
                    self._note(f"{run_path}.field", "dropped a field that is not exactly one field token; the text stays")
                elif self._context == "band":
                    run["text"] = field
                    self._note(
                        f"{run_path}.field",
                        "moved the field into the text as its token: a header or footer takes the token in its text",
                    )
                else:
                    run["field"] = field
            out.append(run)

        return out

    def _repair_footnote_run(self, run: dict[str, Any], path: str) -> list[dict[str, Any]]:
        """A footnote run, repaired into what it should have been.

        Text the agent typed on the mark moves to a run of its own before it
        (losing nothing), a missing `text` becomes "", a bare string or a bare
        list of blocks is wrapped, and a footnote where Word cannot hold one (a
        header or footer, another footnote) is dropped with a note. `run` is
        already this method's own copy.
        """
        note = run.pop("footnote")
        for key in ("bookmark", "field"):
            if key in run:
                del run[key]
                self._note(f"{path}.{key}", f"dropped {key} from a footnote mark")
        out: list[dict[str, Any]] = []
        if is_scalar(run.get("text")) and php_str(run["text"]) != "":
            run["text"] = php_str(run["text"])
            out.append(run)
            self._note(f"{path}.text", "moved text typed on a footnote mark into a run of its own before it")

        if self._context != "body":
            self._note(
                f"{path}.footnote",
                "dropped a footnote: a header or footer cannot hold one"
                if self._context == "band"
                else "dropped a footnote inside a footnote",
            )
            return out

        if isinstance(note, str) and note != "":
            note = {"blocks": [{"type": "paragraph", "runs": [{"text": note}]}]}
            self._note(f"{path}.footnote", "coerced a string footnote to {blocks: [paragraph]}")
        elif isinstance(note, list) and note != []:
            note = {"blocks": note}
            self._note(f"{path}.footnote", "coerced a list of blocks to {blocks}")
        blocks: Any = note.get("blocks") if isinstance(note, dict) else None
        if isinstance(blocks, str) and blocks != "":
            blocks = [{"type": "paragraph", "runs": [{"text": blocks}]}]
        if not is_list(blocks):
            self._note(f"{path}.footnote", "dropped a footnote without blocks")
            return out

        at = f"{path}.footnote.blocks"
        self._context = "footnote"
        try:
            blocks = self._drop_refused(self._repair_blocks(blocks, at), at)
        finally:
            self._context = "body"
        if blocks == []:
            self._note(f"{path}.footnote", "dropped a footnote with no blocks left")
            return out
        if "text" not in run:
            self._note(f"{path}.text", 'defaulted a footnote run\'s text to ""')
        out.append({"text": "", "footnote": {"blocks": blocks}})
        return out

    def _drop_refused(self, blocks: list[dict[str, Any]], path: str) -> list[dict[str, Any]]:
        """Blocks without what a footnote, or a header or footer, cannot hold (by the
        context they are in), at any depth, each drop noted.

        See `Schema.FOOTNOTE_REFUSED_TYPES` and `Schema.BAND_REFUSED_TYPES`. Builds
        new containers rather than editing the ones it is given.
        """
        in_band = self._context == "band"
        refused = Schema.BAND_REFUSED_TYPES if in_band else Schema.FOOTNOTE_REFUSED_TYPES
        holder = "a header or footer" if in_band else "a footnote"
        out: list[dict[str, Any]] = []
        for i, block in enumerate(blocks):
            at = f"{path}[{i}]"
            block_type = block.get("type")
            if block_type in refused:
                self._note(at, f"dropped a {block_type} block: {holder} cannot hold one")
                continue
            if block_type == "quote" and isinstance(block.get("blocks"), list):
                block = {**block, "blocks": self._drop_refused(block["blocks"], f"{at}.blocks")}
            if block_type == "table" and isinstance(block.get("rows"), list):
                rows = []
                for r, row in enumerate(block["rows"]):
                    cells = row.get("cells") if isinstance(row, dict) else None
                    if isinstance(cells, list):
                        new_cells = []
                        for c, cell in enumerate(cells):
                            if isinstance(cell, dict) and isinstance(cell.get("blocks"), list):
                                cell = {
                                    **cell,
                                    "blocks": self._drop_refused(
                                        cell["blocks"], f"{at}.rows[{r}].cells[{c}].blocks"
                                    ),
                                }
                            new_cells.append(cell)
                        row = {**row, "cells": new_cells}
                    rows.append(row)
                block = {**block, "rows": rows}
            out.append(block)
        return out

    def _note(self, path: str, message: str) -> None:
        self._notes.append({"path": path, "message": message})


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _chart_from_shorthand(block: dict[str, Any]) -> dict[str, Any]:
    """`{chartType, title, categories, series: [{name, values, color}]}` as the chart block it stands for."""
    chart_type = block["chartType"].lower() if isinstance(block.get("chartType"), str) else "column"
    series_type = {"line": "line", "pie": "pie"}.get(chart_type, "bar")
    categories = list(block["categories"]) if isinstance(block.get("categories"), list) else []

    series: list[dict[str, Any]] = []
    for one in block["series"]:
        if not isinstance(one, dict):
            continue
        out: dict[str, Any] = {"type": series_type}
        if one.get("name") is not None:
            out["name"] = one["name"]
        if isinstance(one.get("values"), list):
            values = list(one["values"])
        elif isinstance(one.get("data"), list):
            values = list(one["data"])
        else:
            values = []
        if series_type == "pie":
            data = []
            for i, value in enumerate(values):
                name = chart_label(categories[i]) if i < len(categories) else None
                data.append({"name": name if name is not None else f"Slice {i + 1}", "value": value})
            out["data"] = data
        else:
            out["data"] = values
        if isinstance(one.get("color"), str):
            out["itemStyle"] = {"color": one["color"]}
        series.append(out)

    option: dict[str, Any] = {}
    if isinstance(block.get("title"), str) and block["title"] != "":
        option["title"] = {"text": block["title"]}
    if series_type != "pie":
        category = {"type": "category", "data": categories}
        value_axis = {"type": "value"}
        if chart_type == "bar":
            option["xAxis"] = value_axis
            option["yAxis"] = category
        else:
            option["xAxis"] = category
            option["yAxis"] = value_axis
    option["series"] = series

    out_block: dict[str, Any] = {"type": "chart", "option": option}
    for key in ("widthPx", "heightPx", "width", "numberFormat", "alt"):
        if key in block:
            out_block[key] = block[key]
    return out_block
