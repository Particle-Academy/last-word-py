"""Word tracked changes (revisions) in the model: what each one looks like, the rules the
validator holds them to, and the read-side normalisation that keeps whatever a file holds
inside those rules.

A run carries `revision`, an object with up to five entries:

- `insert`: the run was typed with tracking on (`w:ins`)
- `delete`: the run was deleted; its text is still here (`w:del`, `w:delText`)
- `moveFrom`: the run was moved away from here (`w:moveFrom`)
- `moveTo`: the run was moved here (`w:moveTo`)
- `format`: the formatting changed; `from` is what it was (`w:rPrChange`)

A paragraph or heading carries `revision` with `insert`, `delete` (its paragraph MARK was
inserted or deleted: a new paragraph, or one joined to the next) and `format`
(`w:pPrChange`). A list item carries `insert` and `delete` only.

Every entry has `id`, `author` and optionally `date`; a move entry has `name`, which ties
a move's source to its destination. Runs that carry the same id are ONE revision:
consecutive runs of one paragraph with the same link. The runs of one move name, in one
direction, are consecutive in reading order.

Where: body text and footnotes; a move is body text only. Headers, footers and text boxes
carry none. `author` is display text a person or a file chose, never an identity; it is
held to the same strict alphabet as a review comment's. Mirrors PHP `Schema\\Revisions`.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any, Callable, Collection, Iterator

from ..helpers.php import php_str
from . import borders
from . import comments as review
from ._numbers import finite
from .run_walk import MAX_DEPTH
from .schema import Schema

#: Revisions in one document: distinct ids, every kind together.
MAX_REVISIONS = 10000

#: Characters (code points) in an author.
MAX_AUTHOR = 255

#: The kinds a run may carry, in the order `read()` writes them.
RUN_KINDS = ("insert", "delete", "moveFrom", "moveTo", "format")

#: The kinds a paragraph or heading may carry, and a list item.
PARAGRAPH_KINDS = ("insert", "delete", "format")
ITEM_KINDS = ("insert", "delete")

#: What a run's `format.from` may hold: the run's formatting keys, less `link`.
RUN_FORMAT_KEYS = (
    "bold",
    "italic",
    "underline",
    "strike",
    "code",
    "smallCaps",
    "color",
    "highlight",
    "size",
    "font",
    "letterSpacing",
)

#: What a paragraph's `format.from` may hold.
PARAGRAPH_FORMAT_KEYS = (
    "align",
    "spaceBefore",
    "spaceAfter",
    "lineHeight",
    "indentLeft",
    "indentRight",
    "keepNext",
    "shading",
    "borders",
)

#: What `read()` calls an author it could not keep: absent, or nothing left once cleaned.
UNKNOWN_AUTHOR = "Unknown"

FLAGS = ("bold", "italic", "underline", "strike", "code", "smallCaps")

_ID_PATTERN = "^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"
_HEX = re.compile(r"#[0-9A-Fa-f]{6}")

_NAME_RULE = (
    'a move name is 1-64 ASCII letters, digits, "_", "." or "-", starting with a letter or digit, '
    "and the same on the moveFrom and the moveTo"
)

#: Set on an owner whose mark is deleted, while a list of blocks is being accepted.
_MARK_GONE = "\x00lastword:mark-deleted"

#: Set by the .docx reader on an empty paragraph it kept only because the one before it has a
#: deleted mark: gone again when nothing joins it.
JOIN_TARGET = "\x00lastword:join-target"

#: Marks a run `from_read()` accepted away, for the sweep that removes it.
_GONE = "\x00lastword:revision-gone"

Doc = dict[str, Any]
#: (owner, path, where, kind) -> owner; kind is `paragraph`, `heading` or `item`.
OwnerFn = Callable[[Doc, str, str, str], Doc]
#: (run, path, where, owner path, index) -> run
RunFn = Callable[[Doc, str, str, str, int], Doc]


# ─── JSON Schema ─────────────────────────────────────────────────────────


def entry_json_schema() -> dict[str, Any]:
    """`$defs.revisionEntry`."""
    return {
        "type": "object",
        "required": ["id", "author"],
        "additionalProperties": False,
        "properties": {
            "id": {
                "type": "string",
                "pattern": _ID_PATTERN,
                "description": (
                    "Unique in the document; runs that carry the same id are one revision. read() names them r1, r2 ... "
                    "in reading order."
                ),
            },
            "author": {
                "type": "string",
                "minLength": 1,
                "maxLength": MAX_AUTHOR,
                "description": (
                    "Display name. No control or bidi characters and no leading or trailing space. A label, never an identity."
                ),
            },
            "date": {
                "type": "string",
                "description": (
                    'ISO 8601 date-time, e.g. "2026-11-21T09:30:00Z". Omit it for none: the writer never adds a '
                    "timestamp of its own."
                ),
            },
        },
    }


def run_json_schema() -> dict[str, Any]:
    """A run's `revision`."""

    def entry() -> dict[str, Any]:
        return {"$ref": "#/$defs/revisionEntry"}

    def move() -> dict[str, Any]:
        return {
            "type": "object",
            "required": ["id", "author", "name"],
            "additionalProperties": False,
            "properties": {
                **entry_json_schema()["properties"],
                "name": {
                    "type": "string",
                    "pattern": _ID_PATTERN,
                    "description": "Ties the move's source to its destination: the same name on a moveFrom and a moveTo.",
                },
            },
        }

    return {
        "type": "object",
        "additionalProperties": False,
        "description": (
            "A Word tracked change on this run. insert: typed with tracking on. delete: deleted, its text kept here "
            "(with insert: inserted, then deleted). moveFrom / moveTo: moved away from here / to here, paired by name, "
            'body text only. format: formatting changed, "from" is what it was. Not in a header or footer.'
        ),
        "properties": {
            "insert": entry(),
            "delete": entry(),
            "moveFrom": move(),
            "moveTo": move(),
            "format": _format_json_schema(
                RUN_FORMAT_KEYS,
                "The run's formatting before the change, as run keys: {} for none, {\"italic\": true} for italic. "
                "Only the keys it had.",
            ),
        },
    }


def paragraph_json_schema(kinds: tuple[str, ...]) -> dict[str, Any]:
    """A paragraph's, heading's or list item's `revision`."""
    properties: dict[str, Any] = {
        "insert": {"$ref": "#/$defs/revisionEntry"},
        "delete": {"$ref": "#/$defs/revisionEntry"},
    }
    if "format" in kinds:
        properties["format"] = _format_json_schema(
            PARAGRAPH_FORMAT_KEYS, "The paragraph's properties before the change: {} for none."
        )
    return {
        "type": "object",
        "additionalProperties": False,
        "description": (
            "A Word tracked change on the paragraph MARK. insert: a new paragraph. delete: joined to the next one when accepted."
            + (' format: paragraph properties changed, "from" is what they were.' if "format" in kinds else "")
        ),
        "properties": properties,
    }


def _format_json_schema(keys: tuple[str, ...], from_: str) -> dict[str, Any]:
    return {
        "type": "object",
        "required": ["id", "author", "from"],
        "additionalProperties": False,
        "properties": {
            **entry_json_schema()["properties"],
            "from": {"type": "object", "propertyNames": {"enum": list(keys)}, "description": from_},
        },
    }


# ─── Character rules (a review comment's, exactly) ───────────────────────


def is_id(value: Any) -> bool:
    return review.is_id(value)


def is_author(name: Any) -> bool:
    return review.is_name(name, MAX_AUTHOR)


def clean_author(name: str) -> str:
    """An author cleaned into one `is_author()` accepts, or "" when nothing is left."""
    return review.clean_name(name, MAX_AUTHOR)


def is_date(date: Any) -> bool:
    return review.is_date(date)


# ─── The walk ────────────────────────────────────────────────────────────


def map_doc(doc: Doc, on_owner: OwnerFn | None, on_run: RunFn | None, skip: Collection[int] | None = None) -> Doc:
    """The document with every run-bearing owner (a paragraph, a heading, a list item)
    passed to `on_owner` and every run to `on_run`, in reading order: an owner before its
    runs, a footnote's owners right after the run that carries it, then the page's bands.
    `where` is `body`, `footnote` or `band`. `doc` is untouched as long as the callbacks
    copy what they change.

    `skip` is for the reader, whose documents hold one object in many places: given one, no
    band is walked, and no footnote whose block list's `id()` is in it."""
    walker = _Walker(on_owner, on_run, skip)
    doc = dict(doc)
    if isinstance(doc.get("blocks"), list):
        doc["blocks"] = walker.blocks(doc["blocks"], "blocks", "body", 0)
    if isinstance(doc.get("page"), dict):
        doc["page"] = walker.page(doc["page"], "page")
    return doc


def _entries(value: Any) -> Iterator[tuple[Any, Any]]:
    """A JSON list's or object's entries, as PHP's `foreach` sees them; nothing for anything else."""
    if isinstance(value, list):
        yield from enumerate(value)
    elif isinstance(value, dict):
        yield from value.items()


class _Walker:
    """One walk. A level of nesting is two frames at most, so `MAX_DEPTH` levels fit the
    interpreter's own limit."""

    def __init__(self, on_owner: OwnerFn | None, on_run: RunFn | None, skip: Collection[int] | None) -> None:
        self._on_owner = on_owner
        self._on_run = on_run
        self._skip = skip

    def page(self, page: Doc, at: str) -> Doc:
        page = dict(page)
        for kind in Schema.PAGE_BANDS:
            band = page.get(kind)
            if isinstance(band, dict) and isinstance(band.get("blocks"), list):
                page[kind] = {**band, "blocks": self.blocks(band["blocks"], f"{at}.{kind}.blocks", "band", 0)}
        return page

    def blocks(self, blocks: list[Any], path: str, where: str, depth: int) -> list[Any]:
        if depth > MAX_DEPTH:
            return blocks
        out: list[Any] = []
        for i, block in enumerate(blocks):
            out.append(self._block(block, f"{path}[{i}]", where, depth) if isinstance(block, dict) else block)
        return out

    def _block(self, block: Doc, at: str, where: str, depth: int) -> Doc:
        kind = block.get("type")
        if kind in ("heading", "paragraph"):
            return self._owner(block, at, where, kind, depth)
        if kind == "list" and isinstance(block.get("items"), list):
            return {**block, "items": self._items(block["items"], f"{at}.items", where, depth)}
        if kind == "quote" and isinstance(block.get("blocks"), list):
            return {**block, "blocks": self.blocks(block["blocks"], f"{at}.blocks", where, depth + 1)}
        if kind == "table":
            table = _cells_copied(block)
            for r, c, cell in _cells(table):
                cell["blocks"] = self.blocks(cell["blocks"], f"{at}.rows[{r}].cells[{c}].blocks", where, depth + 1)
            return table
        if kind == "pageBreak" and isinstance(block.get("page"), dict) and self._skip is None:
            return {**block, "page": self.page(block["page"], f"{at}.page")}
        return block

    def _items(self, items: list[Any], path: str, where: str, depth: int) -> list[Any]:
        if depth > MAX_DEPTH:
            return items
        out: list[Any] = []
        for i, item in enumerate(items):
            if isinstance(item, dict):
                at = f"{path}[{i}]"
                item = self._owner(item, at, where, "item", depth)
                if isinstance(item.get("children"), list):
                    item = {**item, "children": self._items(item["children"], f"{at}.children", where, depth + 1)}
            out.append(item)
        return out

    def _owner(self, owner: Doc, at: str, where: str, kind: str, depth: int) -> Doc:
        if self._on_owner is not None:
            owner = self._on_owner(owner, at, where, kind)
        if not isinstance(owner.get("runs"), list):
            return owner
        runs: list[Any] = []
        for j, run in enumerate(owner["runs"]):
            if isinstance(run, dict):
                path = f"{at}.runs[{j}]"
                if self._on_run is not None:
                    run = self._on_run(run, path, where, at, j)
                note = run.get("footnote")
                if isinstance(note, dict) and isinstance(note.get("blocks"), list) and not (self._skip and id(note["blocks"]) in self._skip):
                    inner = "footnote" if where == "body" else where
                    blocks = self.blocks(note["blocks"], f"{path}.footnote.blocks", inner, depth + 1)
                    run = {**run, "footnote": {**note, "blocks": blocks}}
            runs.append(run)
        return {**owner, "runs": runs}


def _cells(table: Doc) -> Iterator[tuple[Any, Any, Doc]]:
    """A table's cells that hold a block list, each with its row and place in it."""
    for r, row in _entries(table.get("rows")):
        for c, cell in _entries(row.get("cells")) if isinstance(row, dict) else ():
            if isinstance(cell, dict) and isinstance(cell.get("blocks"), list):
                yield r, c, cell


def _cells_copied(table: Doc) -> Doc:
    """A table whose rows and cells are its own, so a cell can be given other blocks."""
    if not isinstance(table.get("rows"), (list, dict)):
        return table
    rows = table["rows"].copy()
    for r, row in _entries(table["rows"]):
        if isinstance(row, dict) and isinstance(row.get("cells"), (list, dict)):
            cells = row["cells"].copy()
            for c, cell in _entries(row["cells"]):
                cells[c] = dict(cell) if isinstance(cell, dict) else cell
            rows[r] = {**row, "cells": cells}
    return {**table, "rows": rows}


# ─── Validation ──────────────────────────────────────────────────────────


def _error(path: str, message: str, code: str) -> dict[str, str]:
    return {"path": path, "message": message, "code": code}


class _Validation:
    """Every rule a revision is held to. Linear in the document: each id and each move
    name is looked up in a map, never searched for."""

    def __init__(self) -> None:
        self.errors: list[dict[str, str]] = []
        self._ids: dict[str, dict[str, Any]] = {}
        self._moves: dict[str, dict[str, Any]] = {}
        self._ordinal = 0  # body runs in reading order: what a move range is consecutive in

    def _add(self, path: str, message: str, code: str) -> None:
        self.errors.append(_error(path, message, code))

    def _see_id(
        self, id_: str, sig: tuple[Any, ...], owner: str, index: int, link: str | None, arrival: str | None, run: bool, path: str
    ) -> None:
        seen = self._ids.get(id_)
        if seen is None:
            self._ids[id_] = {"sig": sig, "owner": owner, "index": index, "link": link, "arrival": arrival, "run": run}
            return
        if seen["sig"] != sig or not run or not seen["run"] or sig[0] == "format":
            self._add(path, f'revision id "{id_}" is used by another revision; every revision needs its own id', "revision_id_duplicate")
            return
        if seen["owner"] != owner or seen["index"] != index - 1 or seen["link"] != link or seen["arrival"] != arrival:
            self._add(
                path,
                f'the runs of revision "{id_}" must be consecutive runs of one paragraph with the same link '
                "(and, for a deletion, the same insertion); give this run its own id",
                "revision_range_broken",
            )
            seen["owner"] = ""  # report a break once, not once per run after it
            return
        seen["index"] = index

    def owner(self, owner: Doc, path: str, where: str, kind: str) -> Doc:
        if "revision" not in owner:
            return owner
        at = f"{path}.revision"
        if where == "band":
            self._add(at, "a header or footer cannot carry tracked changes", "revision_in_band")
            return owner
        item = kind == "item"
        rev = owner["revision"]
        if not isinstance(rev, dict) and rev != []:
            self._add(at, "revision must be an object: {insert?, delete?" + ("" if item else ", format?") + "}", "revision_invalid")
            return owner
        for key, entry in _entries(rev):
            if key not in (ITEM_KINDS if item else PARAGRAPH_KINDS):
                self._add(
                    f"{at}.{key}",
                    "a list item's revision holds insert and delete only"
                    if item
                    else "a paragraph's revision holds insert, delete and format only",
                    "revision_invalid",
                )
                continue
            if self._entry(entry, f"{at}.{key}", key, PARAGRAPH_FORMAT_KEYS):
                self._see_id(entry["id"], ("owner",), path, -1, None, None, False, f"{at}.{key}.id")
        if not has_text(owner):
            self._add(at, "a paragraph with a tracked change needs text: an empty one is not read back", "revision_text_empty")
        return owner

    def run(self, run: Doc, path: str, where: str, owner_path: str, index: int) -> Doc:
        if where == "body":
            self._ordinal += 1
        if "revision" not in run:
            return run
        at = f"{path}.revision"
        if where == "band":
            self._add(at, "a header or footer cannot carry tracked changes", "revision_in_band")
            return run
        rev = run["revision"]
        if not isinstance(rev, dict) or rev == {}:
            self._add(
                at, "revision must be an object with at least one of insert, delete, moveFrom, moveTo, format", "revision_invalid"
            )
            return run
        valid: dict[str, dict[str, Any]] = {}
        for key, entry in rev.items():
            if key not in RUN_KINDS:
                self._add(
                    f"{at}.{key}", "a run's revision holds insert, delete, moveFrom, moveTo and format only", "revision_invalid"
                )
                continue
            if self._entry(entry, f"{at}.{key}", key, RUN_FORMAT_KEYS):
                valid[key] = entry
        combination = _combination_problem(run, rev)
        if combination is not None:
            self._add(at, combination, "revision_combination_invalid")
        if "footnote" not in run and run.get("text") == "":
            self._add(at, "a run with a tracked change needs text: an empty one is not read back", "revision_text_empty")
        if ("moveFrom" in rev or "moveTo" in rev) and where != "body":
            self._add(at, "a move is body text only, not a footnote", "revision_move_outside_body")

        link = run["link"] if isinstance(run.get("link"), str) and run["link"] != "" else None
        arrival = valid["insert"]["id"] if "insert" in valid else valid["moveTo"]["id"] if "moveTo" in valid else None
        for key, entry in valid.items():
            sig = (key, entry["author"], entry.get("date"), entry.get("name"))
            inside = arrival if key in ("delete", "moveFrom") else None
            self._see_id(entry["id"], sig, owner_path, index, link, inside, True, f"{at}.{key}.id")
            if key in ("moveFrom", "moveTo") and where == "body":
                self._move(entry["name"], "from" if key == "moveFrom" else "to", f"{at}.{key}", run)
        return run

    def _move(self, name: str, direction: str, at: str, run: Doc) -> None:
        move = self._moves.setdefault(name, {"from": None, "to": None, "broken": False, "text": _digests()})
        last = move[direction]
        if last is not None and last[0] not in (self._ordinal - 1, self._ordinal) and not move["broken"]:
            self._add(
                f"{at}.name",
                f'the runs moved as "{name}" must be consecutive in reading order; use another move',
                "revision_range_broken",
            )
            move["broken"] = True
        move[direction] = (self._ordinal, at)
        _digest(move["text"][direction], run)

    def finish(self) -> list[dict[str, str]]:
        for name, move in self._moves.items():
            if move["from"] is None or move["to"] is None:
                where = (move["from"] or move["to"])[1]
                self._add(f"{where}.name", f'move "{name}" needs both a moveFrom and a moveTo', "revision_move_unpaired")
            elif move["text"]["from"].digest() != move["text"]["to"].digest():
                # A move is one passage in two places: different text is a deletion and an insertion.
                self._add(
                    f"{move['to'][1]}.name",
                    f'move "{name}" arrives with different text than it left with; use a delete and an insert',
                    "revision_move_mismatch",
                )
        if len(self._ids) > MAX_REVISIONS:
            self._add(
                "blocks",
                f"a document holds at most {MAX_REVISIONS} tracked changes; this one has {len(self._ids)}",
                "revision_count_exceeded",
            )
        return self.errors

    def _entry(self, entry: Any, at: str, kind: str, format_keys: tuple[str, ...]) -> bool:
        """Checks one entry; True when it is sound enough to group by id."""
        if not isinstance(entry, dict) and entry != []:
            more = ", from" if kind == "format" else ", name" if kind.startswith("move") else ""
            self._add(at, f"{kind} must be an object: {{id, author, date?{more}}}", "revision_invalid")
            return False
        entry = entry or {}
        keys = _entry_keys(kind)
        for key in entry:
            if key not in keys:
                self._add(f"{at}.{key}", f"{kind} takes {', '.join(keys)} only", "revision_invalid")
        ok = True
        if not is_id(entry.get("id")):
            self._add(
                f"{at}.id",
                'a revision id is 1-64 ASCII letters, digits, "_", "." or "-", starting with a letter or digit',
                "revision_id_invalid",
            )
            ok = False
        if not is_author(entry.get("author")):
            self._add(
                f"{at}.author",
                f"author is required: 1-{MAX_AUTHOR} characters, with no control, bidi or zero-width characters "
                "and no space at either end",
                "revision_author_invalid",
            )
            ok = False
        if "date" in entry and not is_date(entry["date"]):
            self._add(f"{at}.date", 'date is an ISO 8601 date-time, e.g. "2026-11-21T09:30:00Z"', "revision_date_invalid")
        if "name" in keys and not is_id(entry.get("name")):
            self._add(f"{at}.name", _NAME_RULE, "revision_name_invalid")
            ok = False
        if kind == "format":
            problem = _from_problem(entry.get("from"), format_keys)
            if problem is not None:
                self._add(f"{at}.from", problem, "revision_from_invalid")
        return ok


def validate(doc: Doc) -> list[dict[str, str]]:
    check = _Validation()
    map_doc(doc, check.owner, check.run)
    return check.finish()


def _entry_keys(kind: Any) -> tuple[str, ...]:
    if kind in ("moveFrom", "moveTo"):
        return ("id", "author", "date", "name")
    return ("id", "author", "date", "from") if kind == "format" else ("id", "author", "date")


def _combination_problem(run: Doc, rev: Doc) -> str | None:
    if "insert" in rev and "moveTo" in rev:
        return "a run cannot be both inserted and moved here"
    if "delete" in rev and "moveFrom" in rev:
        return "a run cannot be both deleted and moved away"
    if "moveFrom" in rev and ("insert" in rev or "moveTo" in rev):
        return "moved-away text is already gone: moveFrom goes with nothing but format"
    if "footnote" in run and ("moveFrom" in rev or "moveTo" in rev or "format" in rev):
        return "a footnote mark takes insert and delete only"
    if "field" in run and ("delete" in rev or "moveFrom" in rev):
        return (
            "a field cannot be tracked as deleted or moved away: Word keeps a deleted field's code as w:delInstrText, "
            "which this package does not write"
        )
    return None


def _digests() -> dict[str, Any]:
    return {"from": hashlib.sha256(), "to": hashlib.sha256()}


def _digest(into: Any, run: Doc) -> None:
    if isinstance(run.get("text"), str):
        into.update(run["text"].encode("utf-8", "surrogatepass"))


def _from_problem(from_: Any, keys: tuple[str, ...]) -> str | None:
    if not isinstance(from_, dict) and from_ != []:
        return "from is required: an object of the formatting before the change, {} for none"
    for key, value in _entries(from_):
        if key not in keys:
            return f'from holds formatting keys only ({", ".join(keys)}), not "{key}"'
        if not from_value_ok(key, value):
            return f"from.{key} is not a valid {key}"
    return None


def from_value_ok(key: Any, value: Any) -> bool:
    """Whether a value is one a format revision's `from` takes for this key."""
    if key in FLAGS or key == "keepNext":
        return isinstance(value, bool)
    if key in ("color", "highlight", "shading"):
        return isinstance(value, str) and _HEX.fullmatch(value) is not None
    if key == "font":
        return isinstance(value, str) and value != "" and not review.has_refused_name_char(value) and len(value) <= 255
    if key == "align":
        return isinstance(value, str) and value in ("left", "center", "right", "justify")
    if key == "borders":
        return borders.valid(value)
    number = finite(value)
    if number is None:
        return False
    if key in ("size", "lineHeight"):
        return number > 0
    if key in ("letterSpacing", "spaceAfter"):
        return True
    return key in ("spaceBefore", "indentLeft", "indentRight") and number >= 0


def has_text(owner: Doc) -> bool:
    """Whether an owner has anything a revision can be about: text, or a footnote mark."""
    runs = owner.get("runs")
    for run in runs if isinstance(runs, list) else []:
        if isinstance(run, dict) and ("footnote" in run or isinstance(run.get("text"), str) and run["text"] != ""):
            return True
    return False


# ─── Repair ──────────────────────────────────────────────────────────────


def repair(doc: Doc, notes: list[dict[str, str]]) -> Doc:
    """What is safe to repair, and nothing else: an author's refused characters stripped, a
    bad date dropped (it is optional), unknown keys dropped, a missing id given a fresh one.
    Never a revision dropped: dropping a delete would make deleted text live, so anything
    else stays an error."""
    used: set[str] = set()

    def collect(carrier: Doc, *_: Any) -> Doc:
        for _key, entry in _entries(carrier.get("revision")):
            if isinstance(entry, dict) and is_id(entry.get("id")):
                used.add(entry["id"])
        return carrier

    map_doc(doc, collect, collect)
    counter = 0

    def fresh() -> str:
        nonlocal counter
        while True:
            counter += 1
            if f"r{counter}" not in used:
                used.add(f"r{counter}")
                return f"r{counter}"

    def note(path: str, message: str) -> None:
        notes.append({"path": path, "message": message})

    def fix_entry(entry: Doc, kind: str, path: str, format_keys: tuple[str, ...]) -> Doc:
        entry = dict(entry)
        for key in [k for k in entry if k not in _entry_keys(kind)]:
            del entry[key]
            note(f"{path}.{key}", f'dropped unknown revision key "{key}"')
        if "id" not in entry:
            entry = {"id": fresh(), **entry}
            note(f"{path}.id", "gave the revision an id")
        if isinstance(entry.get("author"), str) and not is_author(entry["author"]):
            clean = clean_author(entry["author"])
            if clean != "":
                entry["author"] = clean
                note(f"{path}.author", "removed control, bidi, zero-width or edge-space characters from the author")
        if "date" in entry and not is_date(entry["date"]):
            del entry["date"]
            note(f"{path}.date", "dropped a date that is not an ISO 8601 date-time")
        if kind == "format" and isinstance(entry.get("from"), (dict, list)):
            kept: Doc = {}
            for key, value in _entries(entry["from"]):
                if key in format_keys and from_value_ok(key, value):
                    kept[key] = value
                else:
                    note(f"{path}.from.{key}", "dropped a from key that is not valid formatting")
            entry["from"] = kept
        return entry

    def fix(carrier: Doc, path: str, format_keys: tuple[str, ...]) -> Doc:
        rev = carrier.get("revision")
        if not isinstance(rev, dict) or rev == {}:
            return carrier
        fixed = {
            kind: fix_entry(dict(_entries(entry)), kind, f"{path}.revision.{kind}", format_keys)
            if isinstance(entry, (dict, list))
            else entry
            for kind, entry in rev.items()
        }
        return {**carrier, "revision": fixed}

    return map_doc(
        doc,
        lambda owner, path, where, kind: fix(owner, path, PARAGRAPH_FORMAT_KEYS),
        lambda run, path, where, owner_path, index: fix(run, path, RUN_FORMAT_KEYS),
    )


# ─── Accepting ───────────────────────────────────────────────────────────


def accept_blocks(blocks: list[Any]) -> tuple[list[Any], list[int]]:
    """Blocks with every tracked change accepted, as Word's "Accept All" leaves them: what
    every reader of the model that has no notion of revisions (markdown, describe, the
    default read) must see, so deleted text never reads as live text.

    - A deleted or moved-away run is gone; every other run loses `revision`.
    - A paragraph, heading or list item whose MARK is deleted joins the one after it, and
      the joined paragraph has the FOLLOWING one's properties: a paragraph's properties
      live in its mark, and only the next one's mark survives. The next one may be a
      paragraph, a heading or a list's first item; the last item of a list joins a
      paragraph or heading after the list.
    - Nothing to join (a table or an image next, the end of a cell, a quote, a footnote or
      the body) and the paragraph stays where it is, unless accepting left it with no
      runs, when it goes. A list item with nested items keeps its place.
    - A footnote left with nothing goes, and its mark with it.
    - Past `MAX_DEPTH`, deeper than any file nests, nothing is returned: text this walk never
      reached could be deleted text.

    One entry out per block in: a block joined into the next is None. Also how many
    revisions each block carried."""
    counts: list[int] = []
    for block in blocks:
        ids: set[str] = set()

        def count(carrier: Doc, *_: Any, ids: set[str] = ids) -> Doc:
            for kind, entry in _entries(carrier.get("revision")):
                id_ = entry.get("id") if isinstance(entry, dict) else None
                usable = id_ is not None and not isinstance(id_, (dict, list))
                ids.add(f"{kind}|{id_ if usable else f'#{len(ids)}'}")  # no usable id: counted on its own
            return carrier

        if isinstance(block, dict):
            map_doc({"blocks": [block]}, count, count)
        counts.append(len(ids))
    return _Accept().blocks(blocks, 0), counts


def ids(blocks: list[Any]) -> set[str]:
    """The id of every revision these blocks carry."""
    found: set[str] = set()

    def look(carrier: Doc, *_: Any) -> Doc:
        for entry in (carrier.get("revision") or {}).values():
            found.add(entry["id"])
        return carrier

    map_doc({"blocks": blocks}, look, look)
    return found


def accepted_blocks(blocks: list[Any]) -> list[Any]:
    """`accept_blocks()` with the blocks that joined the next one left out."""
    return _kept(_Accept().blocks(blocks, 0))


def _runs_of(owner: Doc) -> list[Any]:
    runs = owner.get("runs")
    return runs if isinstance(runs, list) else []


class _Accept:
    """One pass of accepting. A footnote's blocks that sit in several places are accepted
    once, and the result shared."""

    def __init__(self) -> None:
        self._notes: dict[int, list[Any]] = {}

    def blocks(self, blocks: list[Any], depth: int) -> list[Any]:
        """One entry out per block in: a block joined into the next is None."""
        if depth > MAX_DEPTH:
            return []
        # Every paragraph, heading, list and list item here is a fresh dict: joined in place below.
        out: list[Any] = []
        for block in blocks:
            out.append(self._one(block, depth) if isinstance(block, dict) else block)
        # The runs on their way to the paragraph they join, joined there in one go.
        carried: list[list[Any]] = []
        for i, block in enumerate(out):
            if not isinstance(block, dict):
                continue
            next_ = out[i + 1] if i + 1 < len(out) and isinstance(out[i + 1], dict) else {}
            next_text = next_.get("type") in ("paragraph", "heading")
            kind = block.get("type")
            if kind in ("paragraph", "heading"):
                gone = block.pop(_MARK_GONE, False)
                if gone and (next_text or _first_item(next_) is not None):
                    carried.append(_runs_of(block))
                    out[i] = None
                    continue
                if carried:
                    block["runs"] = _joined([*carried, _runs_of(block)])
                    carried = []
                if gone and not _runs_of(block):
                    out[i] = None
            elif kind == "list" and isinstance(block.get("items"), list) and block["items"]:
                items = block["items"]
                last = items[-1]
                gone = isinstance(last, dict) and last.pop(_MARK_GONE, False)
                if gone and next_text and len(items) == 1:
                    carried.append(_runs_of(last))
                    out[i] = None
                    continue
                if carried:
                    items[0]["runs"] = _joined([*carried, _runs_of(items[0])])
                    carried = []
                if gone and next_text:
                    carried.append(_runs_of(items.pop()))
                elif gone and not _runs_of(last):
                    items.pop()
                    if not items:
                        out[i] = None
        for i, block in enumerate(out):
            if isinstance(block, dict) and block.pop(JOIN_TARGET, False) and not _runs_of(block):
                out[i] = None  # nothing joined it: the empty paragraph it was
        return out

    def _one(self, block: Doc, depth: int) -> Doc:
        kind = block.get("type")
        if kind in ("paragraph", "heading"):
            return self._owner(block, depth)
        if kind == "list" and isinstance(block.get("items"), list):
            return {**block, "items": self._items(block["items"], depth, True)}
        if kind == "quote" and isinstance(block.get("blocks"), list):
            return {**block, "blocks": _kept(self.blocks(block["blocks"], depth + 1))}
        if kind == "table":
            table = _cells_copied(block)
            for _r, _c, cell in _cells(table):
                cell["blocks"] = _kept(self.blocks(cell["blocks"], depth + 1))
            return table
        return block

    def _owner(self, owner: Doc, depth: int) -> Doc:
        """A paragraph, heading or list item: its runs accepted (a footnote's blocks too), its
        own `revision` gone, and `_MARK_GONE` when its mark was deleted."""
        owner = dict(owner)
        if isinstance(owner.get("runs"), list):
            runs: list[Any] = []
            for run in accept_runs(owner["runs"]):
                note = run.get("footnote") if isinstance(run, dict) else None
                if isinstance(note, dict) and isinstance(note.get("blocks"), list):
                    key = id(note["blocks"])
                    if key not in self._notes:
                        self._notes[key] = _kept(self.blocks(note["blocks"], depth + 1))
                    if note["blocks"] and not self._notes[key]:
                        continue
                    run = {**run, "footnote": {**note, "blocks": self._notes[key]}}
                runs.append(run)
            owner["runs"] = runs
        if "revision" in owner:
            rev = owner.pop("revision")
            if isinstance(rev, dict) and "delete" in rev:
                owner[_MARK_GONE] = True
        return owner

    def _items(self, items: list[Any], depth: int, top: bool) -> list[Any]:
        """List items accepted, each joined to the next sibling when its mark is deleted. The
        last one keeps the flag at the top level, where the list's caller may join it to the
        paragraph after the list."""
        if depth > MAX_DEPTH:
            return []
        out: list[Any] = []
        carried: list[list[Any]] = []
        for k, item in enumerate(items):
            if not isinstance(item, dict):
                out.append(item)
                continue
            item = self._owner(item, depth)
            if isinstance(item.get("children"), list):
                item["children"] = self._items(item["children"], depth + 1, False)
                if not item["children"]:
                    del item["children"]
            gone = _MARK_GONE in item and not item.get("children")  # with nested items it keeps its place
            if gone and k + 1 < len(items) and isinstance(items[k + 1], dict):
                carried.append(_runs_of(item))
                continue
            if carried:
                item["runs"] = _joined([*carried, _runs_of(item)])
                carried = []
            if gone and top and k + 1 == len(items):
                out.append(item)  # the caller may join it to the paragraph after the list
                continue
            item.pop(_MARK_GONE, None)
            if not gone or _runs_of(item):
                out.append(item)
        return out


def _first_item(block: Doc) -> Doc | None:
    """A list's first item, when there is one to join."""
    items = block.get("items") if block.get("type") == "list" else None
    return items[0] if isinstance(items, list) and items and isinstance(items[0], dict) else None


def _joined(parts: list[list[Any]]) -> list[Any]:
    """Run lists as one paragraph's: where two meet, two runs with the same formatting become
    one, as the reader merges them. Linear in the runs and in their text."""
    out: list[Any] = []
    texts: list[str] = []  # what the last run's text is made of, when it is of several
    for runs in parts:
        for j, run in enumerate(runs):
            if j == 0 and out and _alike(out[-1], run):
                texts = texts or [out[-1]["text"]]
                texts.append(run["text"])
                continue
            if texts:
                out[-1] = {**out[-1], "text": "".join(texts)}
                texts = []
            out.append(run)
    if texts:
        out[-1] = {**out[-1], "text": "".join(texts)}
    return out


def _alike(a: Any, b: Any) -> bool:
    """Whether two runs of text differ in nothing but their text."""
    return (
        isinstance(a, dict)
        and isinstance(b, dict)
        and isinstance(a.get("text"), str)
        and isinstance(b.get("text"), str)
        and "footnote" not in a
        and "footnote" not in b
        and {**a, "text": ""} == {**b, "text": ""}
    )


def _kept(blocks: list[Any]) -> list[Any]:
    return [block for block in blocks if block is not None]


def accept_runs(runs: list[Any]) -> list[Any]:
    """Runs accepted: removed text gone, its bookmark kept as a point,
    `revision` off the rest."""
    out: list[Any] = []
    for run in runs:
        if isinstance(run, dict) and "revision" in run:
            rev = run["revision"]
            if isinstance(rev, dict) and ("delete" in rev or "moveFrom" in rev):
                if isinstance(run.get("bookmark"), str):
                    out.append({"text": "", "bookmark": run["bookmark"]})
                continue
            run = {key: value for key, value in run.items() if key != "revision"}
        out.append(run)
    return out


def present(doc: Doc) -> bool:
    """True when the document carries any `revision`."""
    found = False

    def look(carrier: Doc, *_: Any) -> Doc:
        nonlocal found
        found = found or "revision" in carrier
        return carrier

    map_doc(doc, look, look)
    return found


def describe(doc: Doc) -> str | None:
    """ "Tracked changes: 6 (2 insertions, 1 deletion, 1 move, 2 formatting changes)",
    counted as `read()`'s `trackedChanges` counts a file: a move once per name. None
    without any."""
    seen: dict[str, set[Any]] = {"insert": set(), "delete": set(), "move": set(), "format": set()}

    def count(carrier: Doc, *_: Any) -> Doc:
        for kind, entry in _entries(carrier.get("revision")):
            if not isinstance(entry, dict):
                continue
            if kind in ("moveFrom", "moveTo"):
                seen["move"].add(php_str(entry.get("name")))
            elif kind in ("insert", "delete", "format"):
                seen[kind].add(php_str(entry.get("id")))
        return carrier

    map_doc(doc, count, count)
    total = sum(len(ids) for ids in seen.values())
    if total == 0:
        return None
    words = {"insert": "insertion", "delete": "deletion", "move": "move", "format": "formatting change"}
    parts = [f"{len(ids)} {words[kind]}{'' if len(ids) == 1 else 's'}" for kind, ids in seen.items() if ids]
    return f"Tracked changes: {total} ({', '.join(parts)})"


# ─── Reading ─────────────────────────────────────────────────────────────


def from_read(blocks: list[Any], shared: Collection[int] = frozenset()) -> tuple[list[Any], int]:
    """What the reader built, brought inside the rules: run once over the whole body after it
    is read, so ids and move names can be judged across paragraphs. Nothing here drops text a
    revision carries.

    - A move whose source or destination is missing, broken up, or in a footnote becomes
      what it is on its own: moved-away text a deletion, moved-here text an insertion. So
      does text that arrived here and was then moved away.
    - Past `MAX_REVISIONS`, revisions are accepted, as the default read accepts every one.
    - Ids become r1, r2 ... in reading order, split where one element's runs stopped being
      one revision. A move keeps its file name when that is a valid one used by one move,
      else becomes move1, move2 ...
    - Keys come out in a fixed order, so a document read twice is identical.

    `shared` is the `id()` of each footnote block list that sits in several places and
    carries no revision. Also returns how many revisions were changed or accepted here."""
    paired = _paired_moves(blocks, shared)
    degraded: set[str] = set()

    def degrade(run: Doc, *_: Any) -> Doc:
        rev = run.get("revision")
        if not isinstance(rev, dict):
            return run
        for kind, alone in (("moveFrom", "delete"), ("moveTo", "insert")):
            entry = rev.get(kind)
            if not isinstance(entry, dict) or entry.get("name", "") in paired:
                continue
            rev = {k: v for k, v in rev.items() if k != kind}
            degraded.add(f"{kind}|{entry['id']}")
            rev.setdefault(alone, {k: v for k, v in entry.items() if k != "name"})
        return {**run, "revision": rev}

    doc = map_doc({"blocks": blocks}, None, degrade, shared)
    canon = _Canon()
    doc = map_doc(doc, canon.owner, canon.run, shared)
    if canon.over:

        def sweep(owner: Doc, path: str, *_: Any) -> Doc:
            if not isinstance(owner.get("runs"), list):
                return owner
            owner = {**owner, "runs": [r for r in owner["runs"] if not (isinstance(r, dict) and _GONE in r)]}
            if "revision" in owner and not has_text(owner):
                canon.over.update(f"{kind}|{path}" for kind in owner.pop("revision"))  # nothing left for it to be about
            return owner

        doc = map_doc(doc, sweep, None, shared)
    return doc["blocks"], len(degraded) + len(canon.over) + canon.fields


def _paired_moves(blocks: list[Any], shared: Collection[int]) -> set[str]:
    """The move names with a sound source and destination."""
    moves: dict[str, dict[str, Any]] = {}
    ordinal = 0

    def look(run: Doc, path: str, where: str, *_: Any) -> Doc:
        nonlocal ordinal
        if where == "body":
            ordinal += 1
        rev = run.get("revision")
        for kind, direction in (("moveFrom", "from"), ("moveTo", "to")):
            entry = rev.get(kind) if isinstance(rev, dict) else None
            if not isinstance(entry, dict):
                continue
            move = moves.setdefault(entry.get("name", ""), {"from": None, "to": None, "ok": True, "text": _digests()})
            _digest(move["text"][direction], run)
            last = move[direction]
            passing = kind == "moveFrom" and ("insert" in rev or "moveTo" in rev)
            if where != "body" or passing or "footnote" in run or (last is not None and last != ordinal - 1):
                move["ok"] = False
            move[direction] = ordinal
        return run

    map_doc({"blocks": blocks}, None, look, shared)
    return {
        name
        for name, move in moves.items()
        if name != ""
        and move["ok"]
        and move["from"] is not None
        and move["to"] is not None
        and move["text"]["from"].digest() == move["text"]["to"].digest()
    }


class _Canon:
    """Canonical ids, names and key order; the cap."""

    def __init__(self) -> None:
        self.over: set[str] = set()
        self.fields = 0
        self._seen: dict[str, list[Any]] = {}  # temp id -> [canonical id, owner, index, link, arrival temp]
        self._name_map: dict[str, str] = {}  # file name -> model name
        self._names: set[str] = set()  # model names in use
        self._total = 0
        self._last_move = 0  # the last move1, move2 ... tried: a name once taken stays taken

    def _assign(self, temp: str, owner: str, index: int, link: str | None, arrival: str | None) -> str | None:
        seen = self._seen.get(temp)
        if seen is not None and index >= 0 and seen[1:] == [owner, index - 1, link, arrival]:
            seen[2] = index
            return seen[0]
        if self._total >= MAX_REVISIONS:
            return None
        self._total += 1
        self._seen[temp] = [f"r{self._total}", owner, index, link, arrival]
        return f"r{self._total}"

    @staticmethod
    def _ordered(entry: Doc, kind: str) -> Doc:
        return {key: entry[key] for key in _entry_keys(kind) if key in entry}

    def owner(self, owner: Doc, path: str, where: str, kind: str) -> Doc:
        if not isinstance(owner.get("revision"), dict):
            return owner
        rev: Doc = {}
        for k in PARAGRAPH_KINDS:
            entry = owner["revision"].get(k)
            if not isinstance(entry, dict):
                continue
            id_ = self._assign(f"{path}|{k}|{entry['id']}", path, -1, None, None)
            if id_ is None:
                self.over.add(f"{k}|{path}|{entry['id']}")
                continue
            rev[k] = self._ordered({**entry, "id": id_}, k)
        owner = {key: value for key, value in owner.items() if key != "revision"}
        return {**owner, "revision": rev} if rev else owner

    def run(self, run: Doc, path: str, where: str, owner_path: str, index: int) -> Doc:
        old = run.get("revision")
        if not isinstance(old, dict):
            return run
        link = run["link"] if isinstance(run.get("link"), str) else None
        arrival = next((old[k]["id"] for k in ("insert", "moveTo") if k in old), None)
        rev: Doc = {}
        for k in RUN_KINDS:
            entry = old.get(k)
            if not isinstance(entry, dict):
                continue
            temp = f"{k}|{entry['id']}"
            if k == "format":
                id_ = self._assign(f"{temp}|{path}", owner_path, -1, None, None)
            else:
                id_ = self._assign(temp, owner_path, index, link, arrival if k in ("delete", "moveFrom") else None)
            if id_ is None:
                self.over.add(temp)
                continue
            entry = {**entry, "id": id_}
            if "name" in entry:
                entry["name"] = self._name(entry["name"])
            rev[k] = self._ordered(entry, k)
        bare = {key: value for key, value in run.items() if key != "revision"}
        # A deletion past the cap is accepted, as the default read does, so its run goes.
        if any(k in old and k not in rev for k in ("delete", "moveFrom")):
            return {"text": "", _GONE: True}
        if not rev:
            return bare
        if "field" in bare and ("delete" in rev or "moveFrom" in rev):
            del bare["field"]  # a deleted field: its shown text is kept, as deleted text
            self.fields += 1
        return {**bare, "revision": rev}  # always the run's last key

    def _name(self, file: str) -> str:
        if file not in self._name_map:
            model = file if is_id(file) and file not in self._names else None
            while model is None:
                self._last_move += 1
                model = None if f"move{self._last_move}" in self._names else f"move{self._last_move}"
            self._name_map[file] = model
            self._names.add(model)
        return self._name_map[file]
