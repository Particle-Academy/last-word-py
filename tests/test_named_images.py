"""Named images (PHP 0.21.0): the HOST registers images with the writer and the model
places one with `{"type": "image", "src": "image:logo"}`.

`tests/data/named-images.json` is the fixture the PHP and Node packages share, byte for
byte: the images, the documents, the guide and schema text, the refusal codes, and the
sha256 of every part each document writes. All three assert the same hashes.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import re
import struct
from pathlib import Path
from typing import Any

import pytest

import last_word
from tests import _oracle
from tests._model_parity import assert_parity

FIXTURE = Path(__file__).parent / "data" / "named-images.json"
FIXTURE_SHA256 = "fdeebc4e1fca2c53d89a54bf4c98fbe95d1656cabc354d2a03803b44428679c6"
SHARED: dict[str, Any] = json.loads(FIXTURE.read_text("utf-8"))
IMAGES = SHARED["images"]
LETTER = SHARED["cases"]["letterhead"]["doc"]


def refusal(**options: Any) -> str | None:
    try:
        last_word.to_bytes({"blocks": []}, **options)
    except last_word.ImageRefused as error:
        return error.reason
    return None


def options_of(row: dict[str, Any]) -> dict[str, Any]:
    return {"images": row["images"], "image_limits": row.get("imageLimits")}


def png(width: int, height: int) -> bytes:
    return b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + struct.pack(">II", width, height) + b"\x08\x02\0\0\0"


def test_the_fixture_is_the_shared_one():
    assert hashlib.sha256(FIXTURE.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == FIXTURE_SHA256


@pytest.mark.parametrize("name", sorted(SHARED["cases"]))
def test_every_part_is_the_one_the_shared_hashes_say(name: str):
    case = SHARED["cases"][name]
    before = copy.deepcopy(case["doc"])
    parts = _oracle.per_drawing(_oracle.parts(last_word.to_bytes(case["doc"], images=IMAGES)))
    assert sorted(parts) == case["partNames"]
    assert {part: hashlib.sha256(parts[part]).hexdigest() for part in case["parts"]} == case["parts"]
    assert case["doc"] == before


def test_a_name_writes_exactly_what_its_data_url_writes(tmp_path: Path):
    by_hand = copy.deepcopy(LETTER)
    by_hand["page"]["header"]["blocks"][0] = {"type": "image", "src": IMAGES["logo"]["data"], "widthPx": 150, "heightPx": 50, "alt": "Acme Ltd"}
    by_hand["blocks"][5] = {"type": "image", "src": IMAGES["signature"]["data"], "widthPx": 120, "alt": "Signature of J. Smith"}
    raw = last_word.to_bytes(LETTER, images=IMAGES)
    assert raw == last_word.to_bytes(by_hand)
    last_word.write(LETTER, tmp_path / "letter.docx", images=IMAGES)
    assert (tmp_path / "letter.docx").read_bytes() == raw


@pytest.mark.parametrize("key", ["doc", "bandDoc"])
def test_an_unknown_name_is_refused_with_a_code(key: str):
    doc = SHARED["unknown"][key]
    assert [e["code"] for e in last_word.validate(doc, images=IMAGES)] == [SHARED["unknown"]["code"]]
    with pytest.raises(last_word.SchemaException) as caught:
        last_word.to_bytes(doc, images=IMAGES)
    assert "image:logo" in caught.value.errors[0]["message"]


def test_a_name_without_registered_images_is_an_error_repair_leaves_for_the_model():
    named = {"type": "image", "src": "image:logo", "alt": 1}
    doc = {"page": {"header": {"blocks": [named]}}, "blocks": [named, {"type": "image", "src": "image:"}, {"type": "image", "src": "file:x"}]}
    assert_parity({"named": doc})
    result = last_word.validate_and_repair(doc)
    assert not result["ok"] and result["schema"]["blocks"][0]["src"] == "image:logo"


def test_repair_keeps_registered_names():
    doc = copy.deepcopy(LETTER)
    doc["blocks"].append({"type": "heading", "level": 9, "runs": [{"text": "Clamped"}]})
    result = last_word.validate_and_repair(doc, images=IMAGES)
    assert result["ok"] and result["schema"]["page"]["header"]["blocks"][0]["src"] == "image:logo"


@pytest.mark.parametrize("row", SHARED["refusals"], ids=lambda row: row["title"])
def test_a_bad_registration_is_refused_with_its_reason(row: dict[str, Any]):
    assert refusal(**options_of(row)) == row["reason"]


@pytest.mark.parametrize("row", SHARED["accepted"], ids=lambda row: row["title"])
def test_a_registration_at_its_limits_is_taken(row: dict[str, Any]):
    assert refusal(**options_of(row)) is None


def test_raw_bytes_are_taken_as_well_as_data_urls():
    logo = base64.b64decode(IMAGES["logo"]["data"].partition(",")[2])
    seal = base64.b64decode(IMAGES["seal"].partition(",")[2])
    doc = {"blocks": [{"type": "image", "src": "image:logo"}, {"type": "image", "src": "image:seal"}]}
    raw = {"logo": {**IMAGES["logo"], "data": logo}, "seal": bytearray(seal)}
    assert last_word.to_bytes(doc, images=raw) == last_word.to_bytes(doc, images=IMAGES)


def test_the_default_limits_are_secure():
    fine = png(4096, 4096)
    assert refusal(images={"wide": png(4097, 10)}) == "image_dimensions_too_large"
    assert refusal(images={"fine": fine}) is None
    assert refusal(images={"big": fine + bytes(5 * 1024 * 1024)}) == "image_too_large"
    assert refusal(images={f"i{i}": fine for i in range(33)}) == "image_count_exceeded"
    assert refusal(images={"wide": png(4097, 10)}, image_limits={"maxWidthPx": 5000}) is None
    assert refusal(images={"fine": fine}, image_limits={"maxImages": True}) == "image_limits_invalid"


def test_the_guide_and_the_schema_name_the_images():
    assert last_word.guide(images=IMAGES) == last_word.guide() + SHARED["guideSection"]
    assert last_word.guide(images={}) == last_word.guide()
    assert last_word.json_schema(images={}) == last_word.json_schema()

    def src(schema: dict[str, Any]) -> dict[str, Any]:
        return next(b for b in schema["$defs"]["block"]["oneOf"] if b["properties"]["type"] == {"const": "image"})["properties"]["src"]

    named = src(last_word.json_schema(images=IMAGES))
    assert named["description"] == SHARED["schemaSrcDescription"]
    matches = {text: re.search(named["pattern"], text) is not None for text in ("image:logo", "image:other", "data:image/png;base64,AAAA")}
    assert matches == {"image:logo": True, "image:other": False, "data:image/png;base64,AAAA": True}
    assert src(last_word.json_schema())["pattern"] == "^data:image/(png|jpe?g);base64,"
