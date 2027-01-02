from __future__ import annotations
import base64
import json
from pathlib import Path
from typing import Any
import pytest
from last_word.archive.source_archive import SourceArchive
from last_word.exceptions import ArchiveRefused

CASES: list[dict[str, Any]] = json.loads((Path(__file__).parent / "fixtures/streamed-zip64.json").read_text(encoding="utf-8"))["cases"]

@pytest.mark.parametrize("case", CASES, ids=[row["name"] for row in CASES])
def test_streamed_zip64(case: dict[str, Any]) -> None:
    data = base64.b64decode(case["base64"])
    if "reason" in case:
        with pytest.raises(ArchiveRefused) as caught:
            SourceArchive.open(data, case.get("limits"))
        assert caught.value.reason == case["reason"]
        if "limit" in case:
            assert (caught.value.limit, caught.value.max, caught.value.actual) == (case["limit"], case["max"], case["actual"])
    else:
        source = SourceArchive.open(data, case.get("limits"))
        assert source.to_bytes() == data
        assert source.names() == list(case["parts"])
        for name, value in case["parts"].items():
            assert source.read(name) == value.encode()
        for entry in source.entries():
            assert entry["finish"] > entry["local"]
