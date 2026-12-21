"""`reduce_with_report` (last-word#14), ported case for case from PHP
`tests/Unit/DocOpsReportTest.php`.

`reduce()` skips an op it cannot place and says nothing. The report names each
skipped op by its position in the list, with the same stable code and message
PHP gives. That PHP agrees on every reducer case is
`test_doc_ops_parity_php.py`.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

import last_word
from last_word import DocReducer
from tests.test_doc_ops import lw_ops_doc, p

X = p("x")
UNRESOLVED = "The path does not lead to a list in this document."

#: name => (op, code, reason)
SKIP_CASES: dict[str, tuple[dict[str, Any], str, str]] = {
    # The four cases from the issue.
    "items op at a blocks path": ({"op": "items.replace", "path": "/blocks", "index": 3, "item": {"runs": []}}, "wrong-list-kind", "items ops edit a list whose path ends in /items or /children."),
    "value under the wrong key": ({"op": "items.replace", "path": "/blocks/3/items", "index": 0, "block": {"runs": []}}, "missing-value", "items.replace carries its value under `item`."),
    "replace past the end": ({"op": "blocks.replace", "path": "/blocks", "index": 8, "block": X}, "index-out-of-range", "`index` 8 is outside a list of 8."),
    "remove past the end": ({"op": "blocks.remove", "path": "/blocks", "index": 99}, "index-out-of-range", "`index` 99 is outside a list of 8."),
    "move from past the end": ({"op": "items.move", "path": "/blocks/3/items", "from": 2, "to": 0}, "index-out-of-range", "`from` 2 is outside a list of 2."),
    "unknown op": ({"op": "blocks.frobnicate", "path": "/blocks"}, "unknown-op", "Not an op in the op schema."),
    # The rest of the reducer's skips.
    "op name not a string": ({"op": ["blocks.remove"], "path": "/blocks", "index": 0}, "unknown-op", "Not an op in the op schema."),
    "negative index": ({"op": "blocks.remove", "path": "/blocks", "index": -1}, "index-out-of-range", "`index` -1 is outside a list of 8."),
    "index not a position": ({"op": "blocks.remove", "path": "/blocks", "index": "abc"}, "invalid-index", "`index` is not a 0-based integer."),
    "index missing": ({"op": "rows.replace", "path": "/blocks/4/rows", "row": {"cells": []}}, "invalid-index", "`index` is not a 0-based integer."),
    "insert index not a position": ({"op": "blocks.insert", "path": "/blocks", "index": True, "block": X}, "invalid-index", "`index` is not a 0-based integer."),
    "move to not a position": ({"op": "blocks.move", "path": "/blocks", "from": 0, "to": "end"}, "invalid-index", "`to` is not a 0-based integer."),
    "insert without its value": ({"op": "cells.insert", "path": "/blocks/4/rows/0/cells", "index": 0}, "missing-value", "cells.insert carries its value under `cell`."),
    "path not a pointer": ({"op": "blocks.remove", "path": "blocks", "index": 0}, "invalid-path", "`path` is not a JSON Pointer."),
    "path not a string": ({"op": "blocks.remove", "path": ["/blocks"], "index": 0}, "invalid-path", "`path` is not a JSON Pointer."),
    "path through nothing": ({"op": "blocks.replace", "path": "/nowhere/blocks", "index": 0, "block": X}, "path-unresolved", UNRESOLVED),
    "list reached by name": ({"op": "blocks.insert", "path": "/blocks/blocks", "index": 0, "block": X}, "path-unresolved", UNRESOLVED),
    "remove from a list that is not there": ({"op": "items.remove", "path": "/blocks/3/items/1/children", "index": 0}, "path-unresolved", UNRESOLVED),
    "path to something not a list": ({"op": "blocks.remove", "path": "/blocks/1/blocks", "index": 0}, "path-unresolved", UNRESOLVED),
    "path ends on a value that is not a list": ({"op": "blocks.insert", "path": "/title/blocks", "index": 0, "block": X}, "path-unresolved", UNRESOLVED),
    "doc.replace without a doc": ({"op": "doc.replace", "doc": "x"}, "invalid-doc", "doc.replace needs a `doc` object."),
    "doc.set on blocks": ({"op": "doc.set", "key": "blocks", "value": []}, "invalid-key", "doc.set needs a string `key` other than `blocks`."),
    "doc.set key not a string": ({"op": "doc.set", "key": True, "value": "x"}, "invalid-key", "doc.set needs a string `key` other than `blocks`."),
}


@pytest.mark.parametrize("name", list(SKIP_CASES))
def test_reports_each_skipped_op_with_its_index_op_code_and_reason(name: str) -> None:
    op, code, reason = SKIP_CASES[name]
    d = lw_ops_doc()

    result = last_word.reduce_with_report(d, op)

    assert result["skipped"] == [{"index": 0, "op": op["op"] if isinstance(op["op"], str) else None, "code": code, "reason": reason}]
    assert result["document"] == d
    assert list(result) == ["document", "skipped"]
    assert list(result["skipped"][0]) == ["index", "op", "code", "reason"]


def test_reports_a_value_that_is_not_a_list_at_the_end_of_the_path_as_not_a_list() -> None:
    d = lw_ops_doc()
    d["blocks"][3]["items"][1]["children"] = "not a list"

    result = last_word.reduce_with_report(d, {"op": "items.insert", "path": "/blocks/3/items/1/children", "index": 0, "item": {"runs": []}})

    assert result["skipped"] == [{"index": 0, "op": "items.insert", "code": "not-a-list", "reason": "The path leads to something that is not a list."}]


def test_returns_the_document_reduce_returns_for_every_skip_case_and_all_at_once() -> None:
    d = lw_ops_doc()
    ops = [op for op, _, _ in SKIP_CASES.values()]

    for op in ops:
        assert last_word.reduce_with_report(d, [op])["document"] == last_word.reduce(d, [op])

    # Interleaved with ops that apply, so the skips are judged against the
    # document as it stands at that point.
    mixed: list[dict[str, Any]] = []
    for op in ops:
        mixed += [op, {"op": "blocks.insert", "path": "/blocks", "index": 0, "block": p("added")}]

    assert last_word.reduce_with_report(d, mixed)["document"] == last_word.reduce(d, mixed)
    assert len(last_word.reduce_with_report(d, mixed)["skipped"]) < len(ops)
    assert d == lw_ops_doc()


def test_reports_only_the_ops_it_skipped_by_their_position_in_the_list() -> None:
    d = lw_ops_doc()
    ops = [
        {"op": "blocks.remove", "path": "/blocks", "index": 7},
        {"op": "blocks.remove", "path": "/blocks", "index": 7},
        {"op": "doc.set", "key": "title", "value": "Q4"},
        {"op": "nope"},
    ]

    result = last_word.reduce_with_report(d, ops)

    # The second remove is judged after the first: the list has 7 blocks left.
    assert result["skipped"] == [
        {"index": 1, "op": "blocks.remove", "code": "index-out-of-range", "reason": "`index` 7 is outside a list of 7."},
        {"index": 3, "op": "nope", "code": "unknown-op", "reason": "Not an op in the op schema."},
    ]
    assert result["document"] == last_word.reduce(d, ops)
    assert result["document"]["title"] == "Q4"


def test_reports_nothing_when_every_op_applies() -> None:
    d = lw_ops_doc()
    ops = [
        {"op": "blocks.insert", "path": "/blocks", "index": 999, "block": p("end")},
        {"op": "items.insert", "path": "/blocks/3/items/1/children", "index": 0, "item": {"runs": [{"text": "Retail"}]}},
        {"op": "blocks.move", "path": "/blocks", "from": 0, "to": 99},
        {"op": "doc.replace", "doc": copy.deepcopy(d)},
    ]

    assert last_word.reduce_with_report(d, ops) == {"document": last_word.reduce(d, ops), "skipped": []}
    assert last_word.reduce_with_report(d, []) == {"document": d, "skipped": []}


def test_the_result_shares_nothing_with_the_inputs() -> None:
    d = lw_ops_doc()
    op = {"op": "blocks.remove", "path": "/blocks", "index": 99}

    result = last_word.reduce_with_report(d, op)
    result["document"]["blocks"].clear()

    assert d == lw_ops_doc()


def test_uses_only_codes_from_the_closed_list() -> None:
    codes = {code for _, code, _ in SKIP_CASES.values()} | {"not-a-list"}

    assert set(DocReducer.SKIP_CODES) == codes
