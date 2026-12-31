"""Reader budgets are checked before an XML tree or returned model grows."""

from __future__ import annotations
import io
import json
from pathlib import Path
import re
import time
import zipfile
import pytest
from last_word import agent
from last_word.archive.source_archive import SourceArchive
from last_word.exceptions import ArchiveRefused
from last_word.archive import xml_budget

CASES = json.loads(
    (Path(__file__).parent / "fixtures/reader-resource-cases.json").read_text()
)


def zipped(parts: dict[str, str | bytes]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, value in parts.items():
            archive.writestr(name, value)
    return output.getvalue()


def answer(read):
    try:
        read()
    except ArchiveRefused as error:
        return [error.reason, error.limit, error.max, error.actual]
    return [None, None, None, None]


@pytest.mark.parametrize("case", CASES, ids=[x["name"] for x in CASES])
def test_shared_resource_case(case):
    source = SourceArchive.open(zipped(case["parts"]), case["limits"])
    assert (
        answer(lambda: [source.read(name) for name in case["parts"]])
        == case["expected"]
    )


def test_public_budget_and_override():
    data = agent.to_bytes(
        {"blocks": [{"type": "paragraph", "runs": [{"text": "Example"}]}]}
    )
    assert answer(lambda: agent.read(data, max_structure_elements=1)) == [
        "archive_limit",
        "maxStructureElements",
        1,
        2,
    ]
    assert agent.read(data, max_structure_elements=10000) == agent.read(data)


def test_cache_and_reset():
    data = zipped({"part.xml": "<a/>"})
    archive = SourceArchive.open(data, {"maxStructureElements": 1})
    assert archive.read("part.xml") == b"<a/>"
    assert archive.read("part.xml") == b"<a/>"
    assert (
        SourceArchive.open(data, {"maxStructureElements": 1}).read("part.xml")
        == b"<a/>"
    )


def test_refused_part_stays_refused():
    archive = SourceArchive.open(
        zipped({"part.xml": "<a><b/></a>"}), {"maxStructureElements": 1}
    )
    assert answer(lambda: archive.read("part.xml"))[1] == "maxStructureElements"
    assert answer(lambda: archive.read("part.xml"))[1] == "maxStructureElements"


@pytest.mark.parametrize(
    "name,maximum,xml",
    [
        ("maxStructureElements", 2000000, "<r>" + "<q/>" * 2000000 + "</r>"),
        ("maxStyles", 100000, "<styles>" + "<style/>" * 100000 + "</styles>"),
        (
            "maxTotalAttributes",
            2500000,
            '<r one="1">'
            + ("<p" + "".join(f' a{i}="1"' for i in range(250)) + "/>") * 10000
            + "</r>",
        ),
    ],
    ids=["structure-default", "style-default", "attribute-default"],
)
def test_measured_defaults(name, maximum, xml):
    assert answer(
        lambda: SourceArchive.open(zipped({"part.xml": xml})).read("part.xml")
    ) == ["archive_limit", name, maximum, maximum + 1]


@pytest.mark.parametrize(
    "name,value",
    [
        ("max_structure_elements", 0),
        ("max_structure_elements", True),
        ("max_styles", -1),
        ("max_styles", "5000"),
        ("max_total_attributes", 1.5),
    ],
)
def test_public_budget_validation(name, value):
    with pytest.raises(
        ValueError, match=f"The option {name} must be an integer of 1 or more."
    ):
        agent.read(agent.to_bytes({"blocks": []}), **{name: value})


@pytest.mark.parametrize(
    "encoding,bom", [("utf-16le", b"\xff\xfe"), ("utf-16be", b"\xfe\xff")]
)
def test_utf16_low_bytes_are_not_markup(encoding, bom):
    xml = bom + "<r><p>ļ</p><p>🦊</p></r>".encode(encoding)
    data = zipped({"part.xml": xml})
    assert answer(
        lambda: SourceArchive.open(data, {"maxStructureElements": 2}).read("part.xml")
    ) == ["archive_limit", "maxStructureElements", 2, 3]
    assert SourceArchive.open(data, {"maxStructureElements": 3}).read("part.xml") == xml


def test_depth_overflow_keeps_counting():
    xml = (
        "<r><![CDATA["
        + "<fake>" * 260
        + " " * 10000001
        + "</fake>" * 260
        + "]]>"
        + "<p/>" * 301
        + "</r>"
    )
    assert answer(
        lambda: SourceArchive.open(
            zipped({"part.xml": xml}), {"maxStructureElements": 300}
        ).read("part.xml")
    ) == ["archive_limit", "maxStructureElements", 300, 301]


def test_public_model_element_budget():
    data = agent.to_bytes(
        {"blocks": [{"type": "paragraph", "runs": [{"text": "Example"}]}]}
    )
    assert answer(lambda: agent.read(data, max_model_elements=1)) == [
        "archive_limit",
        "maxModelElements",
        1,
        2,
    ]
    assert agent.read(data, max_model_elements=10000) == agent.read(data)


def test_public_model_budget_validation():
    with pytest.raises(
        ValueError,
        match="The option max_model_elements must be an integer of 1 or more.",
    ):
        agent.read(agent.to_bytes({"blocks": []}), max_model_elements=False)


def test_default_model_element_budget():
    xml = "<root>" + "<p/>" * 400001 + "</root>"
    assert answer(
        lambda: SourceArchive.open(zipped({"part.xml": xml})).read("part.xml")
    ) == ["archive_limit", "maxModelElements", 400000, 400001]


@pytest.mark.parametrize(
    "option,limit",
    [("max_styles", "maxStyles"), ("max_total_attributes", "maxTotalAttributes")],
)
def test_public_style_and_aggregate_attribute_budgets(option, limit):
    data = agent.to_bytes(
        {"blocks": [{"type": "paragraph", "runs": [{"text": "Example"}]}]}
    )
    assert answer(lambda: agent.read(data, **{option: 1})) == [
        "archive_limit",
        limit,
        1,
        2,
    ]


@pytest.mark.parametrize(
    "xml",
    [
        b'<r><p a="one > two" b="x=y"/></r>',
        b"<r><p a='one > two' b='x=y'/></r>",
        b'<r><![CDATA[<p a="fake"/>]]><p a="real"/></r>',
        b'<r><!-- <p a="fake"/> --><p a="real"/></r>',
        b'<r><?example <p a="fake"/> ?><p a="real"/></r>',
        b'<r><styles><style a="x"/></styles><p a="x"',
        b"\xff\xfe" + '<r><p a="one > two">🦊</p></r>'.encode("utf-16le"),
        b"\xfe\xff" + "<r><p a='one > two'>🦊</p></r>".encode("utf-16be"),
    ],
    ids=[
        "quoted-greater",
        "single-quote",
        "cdata",
        "comment",
        "instruction",
        "cut-off",
        "utf16le",
        "utf16be",
    ],
)
def test_fast_counter_never_understates_conservative_walk(xml, monkeypatch):
    limits = {
        key: 1000000
        for key in (
            "maxStructureElements",
            "maxStyles",
            "maxTotalAttributes",
            "maxModelElements",
        )
    }
    fast = xml_budget.XmlBudget(limits)
    fast.check(xml, "content.xml")
    monkeypatch.setattr(xml_budget, "_OPEN_TAG", re.compile(rb"(?!)"))
    conservative = xml_budget.XmlBudget(limits)
    conservative.check(xml, "content.xml")
    fast_counts = (fast.structure, fast.styles, fast.attributes, fast.models)
    conservative_counts = (
        conservative.structure,
        conservative.styles,
        conservative.attributes,
        conservative.models,
    )
    assert all(a >= b for a, b in zip(fast_counts, conservative_counts))
    assert fast_counts == conservative_counts


@pytest.mark.parametrize(
    "suffix", [b" a='", b" "], ids=["unclosed-quote", "unclosed-tag"]
)
def test_unclosed_fast_pattern_and_counter_grow_linearly(suffix):
    limits = {
        key: 10000000
        for key in (
            "maxStructureElements",
            "maxStyles",
            "maxTotalAttributes",
            "maxModelElements",
        )
    }

    def elapsed(size):
        xml = b"<root" + suffix + b"x" * size
        samples = []
        for _ in range(3):
            started = time.process_time()
            for _ in range(4):
                assert xml_budget._OPEN_TAG.match(xml) is None
                budget = xml_budget.XmlBudget(limits)
                budget.check(xml, "part.xml")
                assert budget.structure == 1
            samples.append(time.process_time() - started)
        return min(samples)

    small = elapsed(250000)
    large = elapsed(1000000)
    # Four times the bytes must not behave quadratically. CPU time and a wide
    # floor avoid making this a wall-clock scheduler test on a shared machine.
    assert large < max(0.1, small * 8)
