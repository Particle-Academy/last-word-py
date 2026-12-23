"""Every run of a document, wherever it sits, with the path the validator names it by
and where it is: `body`, `footnote`, `band` (a header or footer) or `textbox` (a
shape's blocks). What bookmarks, internal links and comments need: none can be judged
one run at a time.

Order: the body's blocks in order (a footnote's runs where its mark is, a break's bands
where the break is), then the page's bands. Nesting deeper than `MAX_DEPTH` is not
walked, as the band and footnote checks do. Mirrors PHP `Schema\\RunWalk`.
"""

from __future__ import annotations

from typing import Any, Callable, Iterator, NamedTuple

from .schema import Schema

#: PHP `Portable::MAX_DEPTH`.
MAX_DEPTH = 64

#: (run, path, where) -> the run to put in its place.
RunFn = Callable[[dict[str, Any], str, str], dict[str, Any]]


class Found(NamedTuple):
    run: dict[str, Any]
    path: str
    where: str


def map_runs(doc: dict[str, Any], fn: RunFn) -> dict[str, Any]:
    """The document with every run replaced by what `fn` returns for it; `doc` is untouched."""
    doc = dict(doc)
    if isinstance(doc.get("blocks"), list):
        doc["blocks"] = _blocks(doc["blocks"], "blocks", "body", fn, 0)
    if isinstance(doc.get("page"), dict):
        doc["page"] = _page(doc["page"], "page", fn)
    return doc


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


def _page(page: dict[str, Any], at: str, fn: RunFn) -> dict[str, Any]:
    page = dict(page)
    for kind in Schema.PAGE_BANDS:
        band = page.get(kind)
        if isinstance(band, dict) and isinstance(band.get("blocks"), list):
            page[kind] = {**band, "blocks": _blocks(band["blocks"], f"{at}.{kind}.blocks", "band", fn, 0)}
    return page


def _blocks(blocks: list[Any], path: str, where: str, fn: RunFn, depth: int) -> list[Any]:
    if depth > MAX_DEPTH:
        return blocks
    out: list[Any] = []
    for i, block in enumerate(blocks):
        out.append(_block(block, f"{path}[{i}]", where, fn, depth) if isinstance(block, dict) else block)
    return out


def _block(block: dict[str, Any], at: str, where: str, fn: RunFn, depth: int) -> dict[str, Any]:
    kind = block.get("type")
    if kind in ("heading", "paragraph"):
        return _owner(block, at, where, fn, depth)
    if kind == "list" and isinstance(block.get("items"), list):
        return {**block, "items": _items(block["items"], f"{at}.items", where, fn, depth)}
    if kind == "quote" and isinstance(block.get("blocks"), list):
        return {**block, "blocks": _blocks(block["blocks"], f"{at}.blocks", where, fn, depth + 1)}
    if kind == "shape" and isinstance(block.get("blocks"), list):
        # A text box's runs: `textbox`, which nothing treats as body text.
        inner = "textbox" if where == "body" else where
        return {**block, "blocks": _blocks(block["blocks"], f"{at}.blocks", inner, fn, depth + 1)}
    if kind == "table" and isinstance(block.get("rows"), (list, dict)):
        rows = block["rows"].copy()
        for r, row in _entries(block["rows"]):
            if not isinstance(row, dict) or not isinstance(row.get("cells"), (list, dict)):
                continue
            cells = row["cells"].copy()
            for c, cell in _entries(row["cells"]):
                if isinstance(cell, dict) and isinstance(cell.get("blocks"), list):
                    inner_path = f"{at}.rows[{r}].cells[{c}].blocks"
                    cells[c] = {**cell, "blocks": _blocks(cell["blocks"], inner_path, where, fn, depth + 1)}
            rows[r] = {**row, "cells": cells}
        return {**block, "rows": rows}
    if kind == "pageBreak" and isinstance(block.get("page"), dict):
        return {**block, "page": _page(block["page"], f"{at}.page", fn)}
    return block


def _items(items: list[Any], path: str, where: str, fn: RunFn, depth: int) -> list[Any]:
    if depth > MAX_DEPTH:
        return items
    out: list[Any] = []
    for i, item in enumerate(items):
        if isinstance(item, dict):
            at = f"{path}[{i}]"
            item = _owner(item, at, where, fn, depth)
            if isinstance(item.get("children"), list):
                item = {**item, "children": _items(item["children"], f"{at}.children", where, fn, depth + 1)}
        out.append(item)
    return out


def _owner(owner: dict[str, Any], at: str, where: str, fn: RunFn, depth: int) -> dict[str, Any]:
    """A run-bearing block or list item."""
    if not isinstance(owner.get("runs"), list):
        return owner
    runs: list[Any] = []
    for j, run in enumerate(owner["runs"]):
        if isinstance(run, dict):
            path = f"{at}.runs[{j}]"
            run = fn(run, path, where)
            note = run.get("footnote")
            if isinstance(note, dict) and isinstance(note.get("blocks"), list):
                inner = "footnote" if where == "body" else where
                run = {**run, "footnote": {**note, "blocks": _blocks(note["blocks"], f"{path}.footnote.blocks", inner, fn, depth + 1)}}
        runs.append(run)
    return {**owner, "runs": runs}
