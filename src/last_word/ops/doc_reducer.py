"""Apply `DocOpSchema` ops to a Last Word document, returning a new document.

Mirrors PHP `LastWord\\Ops\\DocReducer` (last-word 0.6.3), which is normative: the
same op on the same document gives the same document in both runtimes, and
`tests/test_doc_ops_parity_php.py` checks it against PHP.

Pure: the input document and the ops are never modified, and the result shares
no mutable structure with either. Internally every level an op changes is
copied on the way down (PHP's copy-on-write, by hand) and the public entry
points deep-copy the result once.

An op whose `path` does not reach a list of the kind it edits, or whose index is
out of range, is skipped, so a replayed history degrades rather than raises.

## Paths

A list op names the LIST it edits with an RFC 6901 JSON Pointer, and the item
by index in it:

| op | path ends in | e.g. |
|---|---|---|
| `blocks.*` | `blocks` | `/blocks`, `/blocks/4/blocks` (a quote), `/blocks/2/rows/1/cells/0/blocks` |
| `items.*` | `items` or `children` | `/blocks/3/items`, `/blocks/3/items/0/children` |
| `rows.*` | `rows` | `/blocks/2/rows` |
| `cells.*` | `cells` | `/blocks/2/rows/1/cells` |

Each kind has `insert {path, index, <value>}`, `remove {path, index}`,
`move {path, from, to}` and `replace {path, index, <value>}`, where the value
key is `block`, `item`, `row` or `cell`. Inserting into a list that is not there
yet (a `children` list, say) creates it.

A list is reached by position only: a path naming a non-empty list by a key
(the second `blocks` in `/blocks/blocks`) does not resolve. An empty list still
takes a name, as in PHP, which cannot tell `[]` from `{}`.

## Positions, keys and names

A position (`index`, `from`, `to`) is an int or a string of digits; an op
carrying anything else -- `True`, `2.0`, `"abc"`, null -- is skipped rather than
read as 0. An absent `index` on an insert appends, and an absent `to` on a move
stays put. An `op` or `path` that is not a string skips the op, and so does a
`doc.set` whose `key` is not a non-empty string or is `blocks`.
"""

from __future__ import annotations

import copy
from typing import Any, Callable

from ._php_array import (
    count,
    ctype_digit,
    digits_to_int,
    get,
    has,
    is_array,
    is_list,
    position,
    values,
    with_key,
    without_key,
)

#: List kind => (the value key its ops carry, the path tokens a list of that kind ends in).
KINDS: dict[str, tuple[str, tuple[str, ...]]] = {
    "blocks": ("block", ("blocks",)),
    "items": ("item", ("items", "children")),
    "rows": ("row", ("rows",)),
    "cells": ("cell", ("cells",)),
}

_ACTIONS = ("insert", "remove", "move", "replace")

#: Why an op was skipped: the closed list of codes `apply_all_with_report`
#: reports, each with what it means. PHP `DocReducer::SKIP_CODES`, word for word.
SKIP_CODES: dict[str, str] = {
    "unknown-op": "`op` is not a string naming an op in the op schema",
    "invalid-doc": "a doc.replace whose `doc` is not an object",
    "invalid-key": "a doc.set whose `key` is not a non-empty string, or is `blocks`",
    "invalid-path": "`path` is not a string holding a JSON Pointer",
    "wrong-list-kind": "`path` ends in a list of another kind than the op edits (an items op at /blocks)",
    "path-unresolved": "`path` leads nowhere in the document, or to a list that is not there for an op other than insert",
    "not-a-list": "`path` leads to a value that is not a list",
    "missing-value": "the op does not carry its value under the key its kind uses (`block`, `item`, `row`, `cell`)",
    "invalid-index": "`index`, `from` or `to` is missing where required, or not a 0-based integer",
    "index-out-of-range": "`index` or `from` is an integer outside the list",
}

#: Why an op was skipped, as (code, reason); None when it applied.
Skip = tuple[str, str]

_UNRESOLVED: Skip = ("path-unresolved", "The path does not lead to a list in this document.")


class _Slot:
    """Where the walk writes why an op was skipped (PHP passes `$skip` by reference)."""

    __slots__ = ("skip",)

    def __init__(self) -> None:
        self.skip: Skip | None = None


class DocReducer:
    """Namespace class, mirroring PHP's static `DocReducer`."""

    KINDS = KINDS
    SKIP_CODES = SKIP_CODES

    @staticmethod
    def apply_all(doc: Any, ops: Any) -> Any:
        """Apply each op in `ops` in order. Returns a new document."""
        return DocReducer.apply_all_with_report(doc, ops)["document"]

    @staticmethod
    def apply_all_with_report(doc: Any, ops: Any) -> dict[str, Any]:
        """`apply_all`, plus each op it skipped: `{document, skipped}`, each
        entry `{index, op, code, reason}`: the op's position in `ops`, its name
        (None when not a string), a code from `SKIP_CODES` and a message. The
        same decision skips the op and writes the entry, so `document` is
        always what `apply_all` returns. PHP `DocReducer::applyAllWithReport()`."""
        _require_array(doc, "doc")
        _require_array(ops, "ops")
        document, skipped = apply_all_shared_with_report(doc, values(ops))
        return {"document": copy.deepcopy(document), "skipped": skipped}

    @staticmethod
    def apply(doc: Any, op: Any) -> Any:
        """Apply one op. Returns a new document."""
        _require_array(doc, "doc")
        return copy.deepcopy(apply_shared(doc, op))

    @staticmethod
    def tokens(pointer: str) -> list[str] | None:
        """RFC 6901 JSON Pointer tokens, or None for a pointer that is not one."""
        return tokens(pointer)


def tokens(pointer: str) -> list[str] | None:
    """RFC 6901 JSON Pointer tokens, or None for a pointer that is not one.

    `~1` is replaced before `~0`, as PHP's `str_replace` with two arrays does, so
    `~01` is `~1` and not `/`.
    """
    if pointer == "" or pointer[0] != "/":
        return None
    return [token.replace("~1", "/").replace("~0", "~") for token in pointer[1:].split("/")]


def apply_all_shared(doc: Any, ops: list[Any]) -> Any:
    """`apply_all` without the final copy: the result may share structure with
    `doc` and the ops. Neither is modified. For callers that only compare."""
    return apply_all_shared_with_report(doc, ops)[0]


def apply_all_shared_with_report(doc: Any, ops: list[Any]) -> tuple[Any, list[dict[str, Any]]]:
    """`apply_all_with_report` without the final copy."""
    skipped: list[dict[str, Any]] = []
    for index, op in enumerate(ops):
        doc, skip = _step(doc, op)
        if skip is not None:
            name = get(op, "op")
            skipped.append({"index": index, "op": name if isinstance(name, str) else None, "code": skip[0], "reason": skip[1]})
    return doc, skipped


def apply_shared(doc: Any, op: Any) -> Any:
    """`apply` without the final copy."""
    return _step(doc, op)[0]


def _step(doc: Any, op: Any) -> tuple[Any, Skip | None]:
    """Apply one op: the document, and None or why the op was skipped. A
    skipped op leaves the document as it was. PHP `DocReducer::step()`."""
    # PHP's `apply(array $doc, array $op)`: anything else is a TypeError there.
    _require_array(op, "op")

    # Strings only: an array cast to string is "Array" and a warning.
    name = get(op, "op")
    name = name if isinstance(name, str) else ""

    if name == "doc.replace":
        replacement = get(op, "doc")
        if is_array(replacement):
            return replacement, None
        return doc, ("invalid-doc", "doc.replace needs a `doc` object.")

    if name == "doc.set":
        # A string key only: `(string) true` is "1", which set a key "1".
        key = get(op, "key")
        key = key if isinstance(key, str) else ""

        if key in ("", "blocks"):
            return doc, ("invalid-key", "doc.set needs a string `key` other than `blocks`.")

        value = get(op, "value")
        if value is None:
            return without_key(doc, key), None
        return with_key(doc, key, value), None

    kind, _, action = name.partition(".")

    if kind not in KINDS or action not in _ACTIONS:
        return doc, ("unknown-op", "Not an op in the op schema.")

    value_key, ends = KINDS[kind]
    path = get(op, "path")
    parts = tokens(path) if isinstance(path, str) else None

    if not parts:
        return doc, ("invalid-path", "`path` is not a JSON Pointer.")

    if parts[-1] not in ends:
        listed = " or ".join(f"/{end}" for end in ends)
        return doc, ("wrong-list-kind", f"{kind} ops edit a list whose path ends in {listed}.")

    slot = _Slot()
    edited = _edit(doc, parts, lambda current: _edit_list(current, name, action, op, value_key, slot), slot)

    return (edited, None) if slot.skip is None else (doc, slot.skip)


def _edit(node: Any, parts: list[str], change: Callable[[list[Any] | None], list[Any] | None], slot: _Slot) -> Any:
    """Walk to the list at `parts` and replace it with `change(list)`. A None
    result (or an unreachable path) leaves the document as it was, and puts
    why in `slot`."""
    token, rest = parts[0], parts[1:]
    node_is_list = is_list(node)

    # A list is reached by position only. A name on a non-empty list (the
    # `blocks` in `/blocks/blocks`) is a path that does not resolve (PHP 0.6.3).
    if node_is_list and count(node) > 0 and not ctype_digit(token):
        slot.skip = _UNRESOLVED
        return node

    key: Any = digits_to_int(token) if node_is_list and ctype_digit(token) else token

    if not rest:
        current = get(node, key)

        if current is not None and not (is_array(current) and is_list(current)):
            slot.skip = ("not-a-list", "The path leads to something that is not a list.")
            return node

        changed = change(None if current is None else values(current))

        return node if changed is None else with_key(node, key, changed)

    child = get(node, key)

    if not is_array(child):
        slot.skip = _UNRESOLVED
        return node

    edited = _edit(child, rest, change, slot)

    return node if edited is child else with_key(node, key, edited)


def _edit_list(current: list[Any] | None, name: str, action: str, op: Any, value_key: str, slot: _Slot) -> list[Any] | None:
    """The edited list, or None with `slot.skip` set to why the op cannot apply."""
    if current is None and action != "insert":
        slot.skip = _UNRESOLVED
        return None

    out = [] if current is None else list(current)
    size = len(out)
    no_value: Skip = ("missing-value", f"{name} carries its value under `{value_key}`.")

    if action == "insert":
        if not has(op, value_key):
            slot.skip = no_value
            return None
        # An absent index appends; one that is present but not a position skips.
        index = position(get(op, "index")) if has(op, "index") else size
        if index is None:
            slot.skip = _not_a_position("index")
            return None
        out.insert(max(0, min(size, index)), get(op, value_key))
        return out

    if action == "remove":
        index = position(get(op, "index"))
        slot.skip = _outside("index", index, size)
        if slot.skip is not None or index is None:
            return None
        del out[index]
        return out

    if action == "replace":
        index = position(get(op, "index"))
        slot.skip = _outside("index", index, size)
        if slot.skip is not None or index is None:
            return None
        if not has(op, value_key):
            slot.skip = no_value
            return None
        out[index] = get(op, value_key)
        return out

    if action == "move":
        source = position(get(op, "from"))
        slot.skip = _outside("from", source, size)
        if slot.skip is not None or source is None:
            return None
        # An absent `to` stays put; one that is present but not a position skips.
        target = position(get(op, "to")) if has(op, "to") else source
        if target is None:
            slot.skip = _not_a_position("to")
            return None
        moved = out.pop(source)
        out.insert(max(0, min(len(out), target)), moved)
        return out

    # Unreachable: _step() only passes the four actions.
    slot.skip = ("unknown-op", "Not an op in the op schema.")
    return None


def _outside(field: str, value: int | None, size: int) -> Skip | None:
    """None when `value` is an index into a list of `size`, else why not."""
    if value is None:
        return _not_a_position(field)
    if value < 0 or value >= size:
        return ("index-out-of-range", f"`{field}` {value} is outside a list of {size}.")
    return None


def _not_a_position(field: str) -> Skip:
    return ("invalid-index", f"`{field}` is not a 0-based integer.")


def _require_array(value: Any, name: str) -> None:
    if not is_array(value):
        raise TypeError(f"[last-word] {name} must be an array (a dict or a list), got {type(value).__name__}")
