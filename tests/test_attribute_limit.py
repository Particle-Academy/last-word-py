"""How many attributes one XML element of a file may have, and how much work its namespaces may be.

The cases are in ``attribute-limit-cases.json``, one file for the PHP, Node and Python
engines of Last Word and Dark Slide.
"""

from __future__ import annotations

import io
import json
import re
import time
import zipfile
from pathlib import Path
from typing import Any, Callable

import pytest

import last_word
from last_word.archive import tag_limit
from last_word.exceptions import ArchiveRefused, TemplateException

_DATA = Path(__file__).resolve().parent / "data"
FIXTURE = json.loads((_DATA / "attribute-limit-cases.json").read_text(encoding="utf-8"))
NO_LIMIT = 1 << 60
OVER = ("archive_limit", "maxAttributes", 256, 257)
ANSWERS = {"ok": None, "limit": OVER, "encoding": ("archive_unsupported", None, None, None)}


def part(case: dict[str, Any], count: int) -> bytes:
    attributes = "".join(case["attribute"].replace("#", str(i)) for i in range(1, count + 1))
    xml = case["before"] + (case["open"] + attributes + case["close"]) * case["elements"] + case["after"]
    mark = b"" if not case["encoding"].startswith("utf-16") else "\ufeff".encode(case["encoding"])
    return mark + xml.encode(case["encoding"])


def widen(data: bytes, name: str, count: int) -> bytes:
    """The file with `count` attributes on the first element of one part, its own included."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        assert name in source.namelist()
        for member in source.namelist():
            content = source.read(member)
            if member == name:
                tag = re.search(rb"<[A-Za-z][^>]*?(?=/?>)", content)
                assert tag is not None
                more = b"".join(b' more%d="1"' % i for i in range(count - tag.group().count(b"=")))
                content = content[: tag.end()] + more + content[tag.end():]
            target.writestr(member, content, zipfile.ZIP_STORED if member == "mimetype" else zipfile.ZIP_DEFLATED)
    return out.getvalue()


def answer(work: Callable[[], Any]) -> tuple[Any, ...] | None:
    try:
        work()
    except ArchiveRefused as refused:
        return (refused.reason, refused.limit, refused.max, refused.actual)
    return None


@pytest.mark.parametrize("case", FIXTURE["cases"], ids=[c["name"] for c in FIXTURE["cases"]])
def test_counts_the_attributes_of_one_element_as_they_are_written(case: dict[str, Any]) -> None:
    assert answer(lambda: tag_limit.check(part(case, 256), 256, NO_LIMIT)) == ANSWERS[case["at256"]]
    assert answer(lambda: tag_limit.check(part(case, 257), 256, NO_LIMIT)) == ANSWERS[case["at257"]]
    if case["at257"] == "limit":
        assert answer(lambda: tag_limit.check(part(case, 257), 257, NO_LIMIT)) is None


def test_says_which_limit_its_value_and_what_the_file_needs() -> None:
    with pytest.raises(ArchiveRefused) as caught:
        tag_limit.check(b"<a" + b' a="1"' * 1500 + b"/>", 1000, NO_LIMIT)
    assert str(caught.value) == "Source archive refused: archive_limit (maxAttributes is 1,000; this file needs at least 1,500)"


LONG = {
    "attributes": lambda: b"<a" + b' a="1"' * 1000000 + b"/>",
    "tags in a comment": lambda: b"<r><!--" + (b"<a" + b' a="1"' * 300 + b"/>") * 3000 + b"--></r>",
    "tags in CDATA sections": lambda: b"<r>" + (b"<![CDATA[<a" + b' a="1"' * 300 + b"/>]]>") * 3000 + b"</r>",
    "blanks": lambda: b"<a" + b" " * 5000000 + b"/>",
    "a name": lambda: b"<a " + b"a" * 5000000 + b"/>",
    "an open quote": lambda: b"<a" + b' a="1"' * 200 + b' a="' + b" " * 5000000,
    "signs": lambda: b"<" * 5000000,
}


@pytest.mark.parametrize("name", LONG)
def test_checks_a_long_part_in_the_time_its_length_takes(name: str) -> None:
    data = LONG[name]()
    start = time.perf_counter()
    answer(lambda: tag_limit.check(data, 256, NO_LIMIT))
    assert time.perf_counter() - start < 3


FILES = {"docx": last_word.to_bytes(FIXTURE["document"]), "odt": (_DATA / "formats" / "report.odt").read_bytes()}


@pytest.mark.parametrize(("kind", "name"), [(kind, name) for kind in FILES for name in FIXTURE["parts"][kind]])
def test_holds_every_part_it_reads_to_the_limit_and_reads_past_it_when_told(kind: str, name: str) -> None:
    file = FILES[kind]
    past = widen(file, name, 257)
    assert last_word.read(widen(file, name, 256)) == last_word.read(file)
    assert answer(lambda: last_word.read(past)) == OVER
    assert answer(lambda: last_word.from_bytes(past)) == OVER
    assert last_word.read(past, max_attributes=257) == last_word.read(file)
    assert last_word.from_bytes(past, max_attributes=257) == last_word.read(file)


@pytest.mark.parametrize("name", FIXTURE["parts"]["docxTemplate"])
def test_holds_a_template_to_the_limit_and_takes_it_past_it_when_told(name: str, tmp_path: Path) -> None:
    doc = {"blocks": [{"type": "paragraph", "runs": [{"text": "x"}]}]}
    past = widen(FILES["docx"], name, 257)
    options: dict[str, Any] = {"template_parts": ["styles", "headers", "footers", "page"]}
    with pytest.raises(TemplateException) as caught:
        last_word.to_bytes(doc, template=past, **options)
    assert str(caught.value) == "The template is over the limit maxAttributes: it is 256, and this file needs at least 257."
    assert last_word.to_bytes(doc, template=widen(FILES["docx"], name, 256), **options)
    assert last_word.to_bytes(doc, template=past, max_attributes=257, **options)
    assert last_word.write(doc, tmp_path / "x.docx", template=past, max_attributes=257, **options)["bytes"]


@pytest.mark.parametrize(("kind", "name"), [("docx", "[Content_Types].xml"), ("odt", "content.xml"), ("odt", "META-INF/manifest.xml")])
def test_holds_a_conversion_to_the_limit_and_converts_past_it_when_told(kind: str, name: str) -> None:
    past = widen(FILES[kind], name, 257)
    assert answer(lambda: last_word.convert_template(past)) == OVER
    assert answer(lambda: last_word.convert_template(widen(FILES[kind], name, 256))) is None
    assert answer(lambda: last_word.convert_template(past, max_attributes=257)) is None


@pytest.mark.parametrize("value", [0, -1, 1.5, "300", True, None])
def test_refuses_a_limit_that_is_not_a_whole_number_from_1(value: Any) -> None:
    for call in (
        lambda: last_word.read(FILES["docx"], max_attributes=value),
        lambda: last_word.convert_template(FILES["docx"], max_attributes=value),
        lambda: last_word.to_bytes({"blocks": []}, template=FILES["docx"], max_attributes=value),
    ):
        with pytest.raises(ValueError, match="The option max_attributes must be an integer of 1 or more"):
            call()


def pieces(listed: list[Any], encoding: str = "utf-8") -> bytes:
    xml = "".join("".join(text.replace("#", str(i + 1)) for i in range(times)) for text, times in listed)
    return (b"" if encoding == "utf-8" else b"\xff\xfe") + xml.encode(encoding)


def replaced(data: bytes, name: str, content: bytes) -> bytes:
    """The file with other bytes for one part."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for member in source.namelist():
            target.writestr(member, content if member == name else source.read(member), zipfile.ZIP_STORED if member == "mimetype" else zipfile.ZIP_DEFLATED)
    return out.getvalue()


@pytest.mark.parametrize("case", FIXTURE["namespaces"], ids=[c["name"] for c in FIXTURE["namespaces"]])
def test_adds_up_the_namespace_declarations_in_scope(case: dict[str, Any]) -> None:
    data, lookups = pieces(case["pieces"], case["encoding"]), case["lookups"]
    assert tag_limit.check(data, 256, lookups) == lookups
    assert tag_limit.check(data, 256, lookups + 5, 5) == lookups + 5
    assert answer(lambda: tag_limit.check(data, 256, lookups - 1)) == ("archive_limit", "maxNamespaceLookups", lookups - 1, lookups)


@pytest.mark.parametrize(("kind", "name"), [("docx", "word/document.xml"), ("docx", "word/_rels/document.xml.rels"), ("odt", "content.xml")])
def test_refuses_a_part_that_would_keep_a_parser_busy(kind: str, name: str) -> None:
    file = replaced(FILES[kind], name, pieces(FIXTURE["hostile"]["pieces"]))
    refused = answer(lambda: last_word.read(file))
    assert refused is not None and refused[:3] == ("archive_limit", "maxNamespaceLookups", 250_000_000)


@pytest.mark.parametrize("kind", ["odt"])
def test_counts_all_the_parts_of_a_file_together_and_reads_one_past_the_limit_when_told(kind: str) -> None:
    file, lookups = FILES[kind], FIXTURE["lookups"][kind]
    assert last_word.read(file, max_namespace_lookups=lookups) == last_word.read(file)
    assert answer(lambda: last_word.read(file, max_namespace_lookups=lookups - 1)) == ("archive_limit", "maxNamespaceLookups", lookups - 1, lookups)


def test_holds_a_template_and_a_conversion_to_it_too() -> None:
    doc = {"blocks": [{"type": "paragraph", "runs": [{"text": "x"}]}]}
    hostile = pieces(FIXTURE["hostile"]["pieces"])
    with pytest.raises(TemplateException, match="The template is over the limit maxNamespaceLookups: it is 250000000, and this file needs at least "):
        last_word.to_bytes(doc, template=replaced(FILES["docx"], "word/styles.xml", hostile))
    refused = answer(lambda: last_word.convert_template(replaced(FILES["docx"], "[Content_Types].xml", hostile)))
    assert refused is not None and refused[1] == "maxNamespaceLookups"
    with pytest.raises(TemplateException):
        last_word.to_bytes(doc, template=FILES["docx"], max_namespace_lookups=1)
    refused = answer(lambda: last_word.convert_template(FILES["docx"], max_namespace_lookups=1))
    assert refused is not None and refused[1] == "maxNamespaceLookups"
    assert last_word.convert_template(FILES["docx"], max_namespace_lookups=1000)


@pytest.mark.parametrize("value", [0, 1.5, "300", True, None])
def test_refuses_such_a_limit_that_is_not_a_whole_number_from_1(value: Any) -> None:
    with pytest.raises(ValueError, match="The option max_namespace_lookups must be an integer of 1 or more"):
        last_word.read(FILES["docx"], max_namespace_lookups=value)
