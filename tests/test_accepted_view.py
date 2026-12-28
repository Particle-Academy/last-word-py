"""Accepted block counts and bookmarks retained at deleted text's position."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
import last_word
from last_word.schema import revisions
from tests._files import docx
from tests._model_parity import assert_files_read_alike, assert_parity

CASES = json.loads((Path(__file__).parent / "data/accepted-view.json").read_text(encoding="utf-8"))

def bookmarks(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [mark for one in value for mark in bookmarks(one)]
    if not isinstance(value, dict):
        return []
    return ([value] if isinstance(value.get("bookmark"), str) else []) + [mark for one in value.values() for mark in bookmarks(one)]

def test_summary_counts_one_accepted_view_and_keeps_changes_separate() -> None:
    text = last_word.describe(CASES["summary"])
    assert "Blocks: 2\n" in text
    assert "Block types: 1 paragraph, 1 heading\n" in text
    assert "Words: 4\n" in text
    assert "Tracked changes: 1" in text
    clean = copy.deepcopy(CASES["summary"])
    del clean["blocks"][0]["revision"]
    assert "Blocks: 3\nBlock types: 2 paragraph, 1 heading" in last_word.describe(clean)

@pytest.mark.parametrize("mode", ["accepted", "read"])
@pytest.mark.parametrize("case", CASES["models"], ids=lambda case: case["name"])
def test_a_deleted_or_moved_bookmark_is_a_point(case: dict[str, Any], mode: str) -> None:
    doc = case["doc"]
    original = copy.deepcopy(doc)
    assert last_word.validate(doc) == []
    result = revisions.accepted_blocks(doc["blocks"]) if mode == "accepted" else last_word.read(last_word.to_bytes(doc))["blocks"]
    assert bookmarks(result) == [{"text": "", "bookmark": case["point"]}]
    assert result == case["accepted"]
    assert doc == original
    if mode == "read":
        assert last_word.validate({"blocks": result}) == []

@pytest.mark.parametrize("case", CASES["files"], ids=lambda case: case["name"])
def test_reader_keeps_only_supported_bookmarks(case: dict[str, Any]) -> None:
    result = last_word.read(docx(case["body"], case.get("parts")))
    assert bookmarks(result) == case["points"]
    assert "gone" not in json.dumps(result)
    if not case["points"]:
        assert "visible" in json.dumps(result)

@pytest.mark.parity
def test_models_and_files_agree_with_php(php_oracle) -> None:
    assert_parity({"summary": CASES["summary"], **{case["name"]: case["doc"] for case in CASES["models"]}})
    assert_files_read_alike({case["name"]: docx(case["body"], case.get("parts")) for case in CASES["files"]})
