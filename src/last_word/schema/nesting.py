"""How deep blocks may nest, so that what is written can be opened again: a part's elements
nest at most `part_xml.MAX_DEPTH` deep, and a reader refuses the whole file past that.

Each block around another adds the levels of its own markup: a quote 2, a table 3, a text
box 9. Together they may add `MAX`; the rest is for the part around them and the deepest
thing inside (a picture or a shape). A footnote and a header are parts of their own and
start again. List items add no markup however they nest, so nesting of every kind together
is held to `MAX_LEVELS` as well, which every walk of a document can follow. Mirrors PHP
`Schema\\Nesting`.
"""

from __future__ import annotations

from typing import Any

from .run_walk import MAX_DEPTH
from .schema import Schema

#: The most levels of markup the blocks around a block may add.
MAX = 240

#: The most blocks, list items and footnotes around a block. A footnote counts for
#: `_NOTE_LEVELS`: a walk goes through that many calls to enter one.
MAX_LEVELS = MAX_DEPTH
_NOTE_LEVELS = 3

_ADDS = {"quote": 2, "table": 3, "shape": 9}

Block = dict[str, Any]


def too_deep(doc: Block) -> list[str]:
    """The paths of the blocks that nest too deep, the outermost of each only."""
    return fit(doc)[1]


def fit(doc: Block) -> tuple[Block, list[str]]:
    """The document with every block that nests too deep replaced by what it holds (the text
    stays, the quote or table around it goes), and their paths in the document as given."""
    walk = _Fit()
    if isinstance(doc.get("blocks"), list):
        doc = _with(doc, "blocks", walk.blocks(doc["blocks"], "blocks", MAX, 0))
    if isinstance(doc.get("page"), dict):
        doc = _with(doc, "page", walk.page(doc["page"], "page"))
    return doc, walk.paths


def _with(holder: Block, key: str, value: Any) -> Block:
    """`holder` itself when nothing changed, else a copy."""
    return holder if holder[key] is value else {**holder, key: value}


def _entries(value: Any) -> list[tuple[Any, Any]]:
    if isinstance(value, list):
        return list(enumerate(value))
    return list(value.items()) if isinstance(value, dict) else []


class _Fit:
    """One walk. What is unchanged stays the one object it was; a header or a footnote that
    sits in several places is walked once."""

    def __init__(self) -> None:
        self.paths: list[str] = []
        #: (id of a part's blocks, level) -> those blocks, kept alive, and what they became.
        self._parts: dict[tuple[int, int], tuple[list[Any], list[Any]]] = {}

    def page(self, page: Block, path: str) -> Block:
        for key in Schema.PAGE_BANDS:
            band = page.get(key)
            if isinstance(band, dict) and isinstance(band.get("blocks"), list):
                page = _with(page, key, _with(band, "blocks", self._part(band["blocks"], f"{path}.{key}.blocks", 0)))
        return page

    def _part(self, blocks: list[Any], path: str, level: int) -> list[Any]:
        key = (id(blocks), level)
        if key not in self._parts:
            self._parts[key] = (blocks, self.blocks(blocks, path, MAX, level))
        return self._parts[key][1]

    def blocks(self, blocks: list[Any], path: str, room: int, level: int) -> list[Any]:
        """`room` is the markup these blocks may still add, `level` how much is around them."""
        out: list[Any] = []
        changed = False
        for i, block in enumerate(blocks):
            if isinstance(block, dict):
                kind = block.get("type")
                left = room - (_ADDS.get(kind, 0) if isinstance(kind, str) else 0)
                if (left < 0 or level >= MAX_LEVELS) and _inner(block) is not None:
                    self.paths.append(f"{path}[{i}]")
                    # None of these holds blocks, so this goes no deeper.
                    out.extend(self.blocks(_leaves(block), f"{path}[{i}]", MAX, level))
                    changed = True
                    continue
                new = self._inside(block, f"{path}[{i}]", left, level + 1)
                changed = changed or new is not block
                block = new
            out.append(block)
        return out if changed else blocks

    def _inside(self, block: Block, at: str, left: int, level: int) -> Block:
        kind = block.get("type")
        if kind == "table":
            rows = block.get("rows")
            for r, row in _entries(rows):
                for c, cell in _entries(row.get("cells")) if isinstance(row, dict) else ():
                    if not isinstance(cell, dict) or not isinstance(cell.get("blocks"), list):
                        continue
                    new = self.blocks(cell["blocks"], f"{at}.rows[{r}].cells[{c}].blocks", left, level)
                    if new is not cell["blocks"]:
                        rows = rows.copy() if rows is block["rows"] else rows
                        rows[r] = {**rows[r], "cells": rows[r]["cells"].copy()}
                        rows[r]["cells"][c] = {**cell, "blocks": new}
            return block if rows is block.get("rows") else {**block, "rows": rows}
        if kind in ("quote", "shape") and isinstance(block.get("blocks"), list):
            return _with(block, "blocks", self.blocks(block["blocks"], f"{at}.blocks", left, level))
        if kind == "list" and isinstance(block.get("items"), list):
            return _with(block, "items", self._items(block["items"], f"{at}.items", level))
        if kind == "pageBreak" and isinstance(block.get("page"), dict):
            return _with(block, "page", self.page(block["page"], f"{at}.page"))
        return self._runs(block, at, level)

    def _items(self, items: list[Any], path: str, level: int) -> list[Any]:
        if level >= MAX_LEVELS and any(isinstance(item, dict) and "children" in item for item in items):
            self.paths.append(path)
            items = _flat_items(items)
        out: list[Any] = []
        changed = False
        for i, item in enumerate(items):
            new = item
            if isinstance(item, dict):
                new = self._runs(item, f"{path}[{i}]", level)
                if isinstance(item.get("children"), list):
                    new = _with(new, "children", self._items(item["children"], f"{path}[{i}].children", level + 1))
            changed = changed or new is not item
            out.append(new)
        return out if changed else items

    def _runs(self, owner: Block, at: str, level: int) -> Block:
        """A footnote is a part of its own: its markup starts again."""
        runs = owner.get("runs")
        if not isinstance(runs, list):
            return owner
        out = runs
        for j, run in enumerate(runs):
            note = run.get("footnote") if isinstance(run, dict) else None
            if not isinstance(note, dict) or not isinstance(note.get("blocks"), list):
                continue
            path = f"{at}.runs[{j}].footnote"
            if level + _NOTE_LEVELS > MAX_LEVELS:
                self.paths.append(path)  # footnotes in footnotes, which nothing can hold
                new = {key: value for key, value in run.items() if key != "footnote"}
            else:
                blocks = self._part(note["blocks"], f"{path}.blocks", level + _NOTE_LEVELS)
                if blocks is note["blocks"]:
                    continue
                new = {**run, "footnote": {**note, "blocks": blocks}}
            out = list(runs) if out is runs else out
            out[j] = new
        return _with(owner, "runs", out)


def _inner(block: Any) -> list[Any] | None:
    """The block lists in a quote, a text box or a table; None for any other block."""
    kind = block.get("type") if isinstance(block, dict) else None
    if kind in ("quote", "shape") and isinstance(block.get("blocks"), list):
        return [block["blocks"]]
    if kind == "table" and isinstance(block.get("rows"), (list, dict)):
        rows = (row for _r, row in _entries(block["rows"]) if isinstance(row, dict))
        cells = (cell for row in rows for _c, cell in _entries(row.get("cells")) if isinstance(cell, dict))
        return [cell["blocks"] for cell in cells if isinstance(cell.get("blocks"), list)]
    return None


def _leaves(block: Block) -> list[Any]:
    """What a block holds that holds no blocks itself, in order, however deep."""
    out: list[Any] = []
    stack: list[Any] = [block]
    while stack:
        one = stack.pop()
        inner = _inner(one)
        if inner is None:
            out.append(one)
        else:
            stack.extend(child for blocks in reversed(inner) for child in reversed(blocks))
    return out


def _flat_items(items: list[Any]) -> list[Any]:
    """List items with the items under them beside them instead, in order, however deep."""
    out: list[Any] = []
    stack = list(reversed(items))
    while stack:
        item = stack.pop()
        if isinstance(item, dict) and "children" in item:
            children = item["children"]
            item = {key: value for key, value in item.items() if key != "children"}
            stack.extend(reversed(children) if isinstance(children, list) else ())
        out.append(item)
    return out
