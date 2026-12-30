"""`styles`: a document's own sizes and spacing. The fixture is shared with last-word (PHP) and
last-word-js, byte for byte; each pins its sha256, so a default that moves in one fails in all
three."""

from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any

import pytest

import last_word
from last_word.schema import doc_styles
from tests._files import NS, docx

DS_SHA256 = "d6e95f9373f309ed5bed3d4c1199e04b65c101b3c348050aca2db082bd125908"
_RAW = (Path(__file__).parent / "data" / "doc-styles.json").read_bytes().replace(b"\r\n", b"\n")
FIXTURE: dict[str, Any] = json.loads(_RAW)


def parts_of(raw: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def definitions(xml: str) -> dict[str, str]:
    """Each style's own paragraph and run properties, by id."""
    return {
        style_id: "".join(found.group(0) for tag in ("pPr", "rPr") if (found := re.search(f"<w:{tag}>.*?</w:{tag}>", inner)))
        for style_id, inner in re.findall(r'<w:style [^>]*w:styleId="([^"]+)">(.*?)</w:style>', xml)
    }


def template() -> bytes:
    styles = f'<?xml version="1.0" encoding="UTF-8"?><w:styles {NS}>{FIXTURE["template"]["styles"]}</w:styles>'
    return docx(FIXTURE["template"]["body"] + "<w:sectPr/>", {"word/styles.xml": styles})


def named(cases: list[dict[str, Any]]) -> Any:
    return pytest.mark.parametrize("case", cases, ids=[case["name"] for case in cases])


def test_the_cases_are_the_other_packages() -> None:
    assert hashlib.sha256(_RAW).hexdigest() == DS_SHA256


def test_says_what_it_writes_with_and_takes_it_back_unchanged() -> None:
    doc = FIXTURE["unchanged"]["doc"]
    assert last_word.styles() == FIXTURE["defaults"]
    assert {key: list(limits) for key, limits in doc_styles.LIMITS.items()} == FIXTURE["limits"]
    full = {**doc, "styles": last_word.styles(doc)}
    assert last_word.validate(full) == []
    assert last_word.to_bytes(full) == last_word.to_bytes({**doc, "styles": {}}) == last_word.to_bytes(doc)


def test_writes_a_document_without_styles_as_before_there_were_any() -> None:
    written = parts_of(last_word.to_bytes(FIXTURE["unchanged"]["doc"]))
    before = FIXTURE["unchanged"]["parts"]["python"]
    assert {name: hashlib.sha256(written[name]).hexdigest() for name in before} == before
    # A default size too small for the file's units is not a size of the quote's own.
    tiny = parts_of(last_word.to_bytes({"defaultSize": 0.1, "blocks": []}))["word/styles.xml"].decode()
    assert "w:sz " not in definitions(tiny)["Quote"] + definitions(tiny)["ListParagraph"]


def test_holds_a_size_to_what_the_file_can() -> None:
    block = {"type": "paragraph", "spaceAfter": 1e300, "lineHeight": 1e300, "runs": [{"text": "x", "size": 1e300}]}
    doc = {"defaultSize": 1e300, "blocks": [block]}
    parts = parts_of(last_word.to_bytes(doc))
    styles, body = parts["word/styles.xml"].decode(), parts["word/document.xml"].decode()
    assert last_word.validate(doc) == []
    assert '<w:sz w:val="2147483647"/><w:szCs w:val="2147483647"/></w:rPr></w:rPrDefault>' in styles
    assert "w:sz" not in definitions(styles)["Quote"]
    assert '<w:sz w:val="2147483647"/>' in body
    assert '<w:spacing w:after="2147483647" w:line="2147483647" w:lineRule="auto"/>' in body


@named(FIXTURE["cases"])
def test_writes_styles_into_the_definitions_and_reads_them_back(case: dict[str, Any]) -> None:
    raw = last_word.to_bytes(case["doc"])
    parts = parts_of(raw)
    bullets = re.search('<w:abstractNum w:abstractNumId="0">.*?</w:abstractNum>', parts["word/numbering.xml"].decode())
    assert bullets is not None
    assert last_word.styles(case["doc"]) == case["effective"]
    assert definitions(parts["word/styles.xml"].decode()) == case["definitions"]
    assert re.findall("<w:ind [^>]*>", bullets.group(0)) == case["listIndents"]
    assert last_word.read(raw) == case["doc"]
    assert case["describe"] in last_word.describe(case["doc"]).split("\n")


def test_refuses_what_it_does_not_know_or_word_does_not_take_and_repairs_it() -> None:
    for refused in FIXTURE["refused"]:
        doc = {"styles": refused["styles"], "blocks": []}
        paths = [".".join(["styles", *at]) for at in refused["at"]]
        repaired = last_word.validate_and_repair(doc)
        assert [error["path"] for error in last_word.validate(doc)] == paths, refused
        assert [error["path"] for error in repaired["errors"]] == paths
        assert last_word.validate(repaired["schema"]) == []
    wrong = {"styles": {"quote": {"lineHeight": 133, "size": 9}, "nope": 1}, "blocks": []}
    assert last_word.validate_and_repair(wrong)["schema"]["styles"] == {"quote": {"size": 9}}
    assert last_word.validate({"styles": [], "blocks": []}) == []  # PHP's empty object


@named(FIXTURE["template"]["cases"])
def test_says_them_on_the_text_when_the_template_has_its_own(case: dict[str, Any]) -> None:
    raw = last_word.to_bytes(case["doc"], template=template())
    parts = parts_of(raw)
    body = parts["word/document.xml"].decode().partition("<w:body>")[2].partition("<w:sectPr")[0]
    styles = parts["word/styles.xml"].decode()
    assert body == case["body"]
    assert definitions(styles) == case["definitions"]
    assert FIXTURE["template"]["styles"] in styles  # every byte of its own
    assert last_word.validate(last_word.read(raw)) == []


def test_is_a_property_of_the_schema_and_of_doc_set() -> None:
    doc = {"blocks": [{"type": "paragraph", "runs": [{"text": "x"}]}]}
    done = last_word.reduce(doc, [{"op": "doc.set", "key": "styles", "value": {"list": {"spaceAfter": 3}}}])
    schema = last_word.json_schema()["properties"]["styles"]
    assert done["styles"] == {"list": {"spaceAfter": 3}}
    assert len(last_word.diff(doc, done)) == 1
    assert list(schema["properties"]) == list(doc_styles.DEFAULTS) and schema["additionalProperties"] is False
