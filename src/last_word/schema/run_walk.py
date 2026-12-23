"""Every run of a document, wherever it sits, with the path the validator names it by
and where it is: `body`, `footnote`, `band` (a header or footer) or `textbox` (a
shape's blocks). What bookmarks, internal links and comments need: none can be judged
one run at a time.

Order: the body's blocks in order (a footnote's runs where its mark is, a break's bands
where the break is), then the page's bands. Mirrors PHP `Schema\\RunWalk`.
"""

from __future__ import annotations

from typing import Any, Callable, Iterator, NamedTuple

from .schema import Schema

#: The deepest nesting of blocks walked: a part's own limit (`part_xml.MAX_DEPTH`), so
#: nothing a file can hold is past it.
MAX_DEPTH = 257

#: (run, path, where) -> the run to put in its place.
RunFn = Callable[[dict[str, Any], str, str], dict[str, Any]]


class Found(NamedTuple):
    run: dict[str, Any]
    path: str
    where: str


def map_runs(doc: dict[str, Any], fn: RunFn, once: bool = False) -> dict[str, Any]:
    """The document with every run replaced by what `fn` returns for it; `doc` is untouched.

    `once` is for a document that was read, whose headers and footnotes can each be one
    object in many places: it is walked where it is met first, and stays one object."""
    walk = _Walk(fn, False, {} if once else None)
    doc = dict(doc)
    if isinstance(doc.get("blocks"), list):
        doc["blocks"] = walk.blocks(doc["blocks"], "blocks", "body", 0)
    if isinstance(doc.get("page"), dict):
        doc["page"] = walk.page(doc["page"], "page")
    return doc


def map_body_runs(blocks: list[Any], fn: RunFn) -> list[Any]:
    """Blocks with every BODY run replaced by what `fn` returns for it. Footnotes, text boxes
    and a break's bands are left as they are, unvisited."""
    return _Walk(fn, True).blocks(blocks, "blocks", "body", 0)


def all_runs(doc: dict[str, Any]) -> list[Found]:
    """Every run, in walk order."""
    out: list[Found] = []

    def visit(run: dict[str, Any], path: str, where: str) -> dict[str, Any]:
        out.append(Found(run, path, where))
        return run

    map_runs(doc, visit)
    return out


def ascii_lower(value: str) -> str:
    """PHP's `strtolower()`: ASCII letters only, which is how bookmark names are compared."""
    return value.translate(_LOWER)


_LOWER = {c: c + 32 for c in range(ord("A"), ord("Z") + 1)}


def _entries(value: Any) -> Iterator[tuple[Any, Any]]:
    """A JSON list's or object's entries, as PHP's `foreach` sees them; nothing for anything else."""
    if isinstance(value, list):
        yield from enumerate(value)
    elif isinstance(value, dict):
        yield from value.items()


class _Walk:
    """One walk. A level of nesting is two frames at most, so `MAX_DEPTH` levels fit the
    interpreter's own limit."""

    def __init__(self, fn: RunFn, body_only: bool, parts: dict[int, tuple[list[Any], list[Any]]] | None = None) -> None:
        self._fn = fn
        self._body_only = body_only
        self._parts = parts  # id of a header's or footnote's blocks -> them, kept alive, and what they became

    def _part(self, blocks: list[Any], path: str, where: str, depth: int) -> list[Any]:
        if self._parts is None:
            return self.blocks(blocks, path, where, depth)
        if id(blocks) not in self._parts:
            self._parts[id(blocks)] = (blocks, self.blocks(blocks, path, where, depth))
        return self._parts[id(blocks)][1]

    def page(self, page: dict[str, Any], at: str) -> dict[str, Any]:
        page = dict(page)
        for kind in Schema.PAGE_BANDS:
            band = page.get(kind)
            if isinstance(band, dict) and isinstance(band.get("blocks"), list):
                page[kind] = {**band, "blocks": self._part(band["blocks"], f"{at}.{kind}.blocks", "band", 0)}
        return page

    def blocks(self, blocks: list[Any], path: str, where: str, depth: int) -> list[Any]:
        if depth > MAX_DEPTH:
            return blocks
        out: list[Any] = []
        for i, block in enumerate(blocks):
            out.append(self._block(block, f"{path}[{i}]", where, depth) if isinstance(block, dict) else block)
        return out

    def _block(self, block: dict[str, Any], at: str, where: str, depth: int) -> dict[str, Any]:
        kind = block.get("type")
        if kind in ("heading", "paragraph"):
            return self._owner(block, at, where, depth)
        if kind == "list" and isinstance(block.get("items"), list):
            return {**block, "items": self._items(block["items"], f"{at}.items", where, depth)}
        if kind == "quote" and isinstance(block.get("blocks"), list):
            return {**block, "blocks": self.blocks(block["blocks"], f"{at}.blocks", where, depth + 1)}
        if kind == "shape" and isinstance(block.get("blocks"), list) and not self._body_only:
            # A text box's runs: `textbox`, which nothing treats as body text.
            inner = "textbox" if where == "body" else where
            return {**block, "blocks": self.blocks(block["blocks"], f"{at}.blocks", inner, depth + 1)}
        if kind == "table" and isinstance(block.get("rows"), (list, dict)):
            rows = block["rows"].copy()
            for r, row in _entries(block["rows"]):
                if not isinstance(row, dict) or not isinstance(row.get("cells"), (list, dict)):
                    continue
                cells = row["cells"].copy()
                for c, cell in _entries(row["cells"]):
                    if isinstance(cell, dict) and isinstance(cell.get("blocks"), list):
                        inner_path = f"{at}.rows[{r}].cells[{c}].blocks"
                        cells[c] = {**cell, "blocks": self.blocks(cell["blocks"], inner_path, where, depth + 1)}
                rows[r] = {**row, "cells": cells}
            return {**block, "rows": rows}
        if kind == "pageBreak" and isinstance(block.get("page"), dict) and not self._body_only:
            return {**block, "page": self.page(block["page"], f"{at}.page")}
        return block

    def _items(self, items: list[Any], path: str, where: str, depth: int) -> list[Any]:
        if depth > MAX_DEPTH:
            return items
        out: list[Any] = []
        for i, item in enumerate(items):
            if isinstance(item, dict):
                at = f"{path}[{i}]"
                item = self._owner(item, at, where, depth)
                if isinstance(item.get("children"), list):
                    item = {**item, "children": self._items(item["children"], f"{at}.children", where, depth + 1)}
            out.append(item)
        return out

    def _owner(self, owner: dict[str, Any], at: str, where: str, depth: int) -> dict[str, Any]:
        """A run-bearing block or list item."""
        if not isinstance(owner.get("runs"), list):
            return owner
        runs: list[Any] = []
        for j, run in enumerate(owner["runs"]):
            if isinstance(run, dict):
                path = f"{at}.runs[{j}]"
                run = self._fn(run, path, where)
                note = run.get("footnote")
                if isinstance(note, dict) and isinstance(note.get("blocks"), list) and not self._body_only:
                    inner = "footnote" if where == "body" else where
                    run = {**run, "footnote": {**note, "blocks": self._part(note["blocks"], f"{path}.footnote.blocks", inner, depth + 1)}}
            runs.append(run)
        return {**owner, "runs": runs}
