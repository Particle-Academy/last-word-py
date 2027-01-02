from __future__ import annotations
import base64
import json
from pathlib import Path
from typing import Any
import pytest
import last_word as api
from last_word.archive.source_archive import SourceArchive

FIXTURE = json.loads((Path(__file__).parent / "fixtures/streamed-zip64-document.json").read_text(encoding="utf-8"))

@pytest.mark.parametrize("case", FIXTURE["cases"], ids=[row["name"] for row in FIXTURE["cases"]])
def test_reads_zip64_through_the_public_api(case: dict[str, Any]) -> None:
    assert api.read(base64.b64decode(case["base64"])) == api.read(base64.b64decode(FIXTURE["ordinary"]))

@pytest.mark.parametrize("case", FIXTURE["cases"], ids=[row["name"] for row in FIXTURE["cases"]])
def test_converts_zip64_without_changing_other_member_records(case: dict[str, Any]) -> None:
    data = base64.b64decode(case["base64"])
    converted = api.convert_template(data)
    assert api.read(converted) == api.read(api.convert_template(base64.b64decode(FIXTURE["ordinary"])))
    assert api.read(api.convert_template(converted)) == api.read(base64.b64decode(FIXTURE["ordinary"]))
    before, after = SourceArchive.open(data), SourceArchive.open(converted)
    records = {row["name"]: row for row in after.entries()}
    for entry in before.entries():
        if entry["name"] == "[Content_Types].xml":
            continue
        target = records[entry["name"]]
        assert data[entry["local"]:entry["finish"]] == converted[target["local"]:target["finish"]]
