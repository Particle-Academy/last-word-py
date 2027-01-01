import base64
import json
from pathlib import Path

import pytest
import last_word
from last_word.reader.odt_reader import OdtReader
from last_word.exceptions import ArchiveRefused

FIXTURE = json.loads((Path(__file__).parent / "fixtures/reader-budget.json").read_text())

def texts(node):
    if isinstance(node, list):
        return [text for value in node for text in texts(value)]
    if isinstance(node, dict):
        return ([node["text"]] if isinstance(node.get("text"), str) else []) + [text for value in node.values() if isinstance(value, (dict, list)) for text in texts(value)]
    return []

@pytest.mark.parametrize("row", FIXTURE["cases"], ids=lambda row: row["name"])
def test_repeated_byte_option_applies_to_odt(row):
    data = base64.b64decode(row["data"])
    assert texts(last_word.read(data)) == row["ordinary"]
    with pytest.raises(ArchiveRefused):
        last_word.read(data, max_repeated_bytes=1)

class CountedAttributes(dict):
    reads = 0
    def get(self, key, default=None):
        type(self).reads += 1
        return super().get(key, default)

def styles(cycle=False):
    parsed = OdtReader()
    parsed.read(base64.b64decode(FIXTURE["styles"]))
    def wrap(element):
        element.attrs = CountedAttributes(element.attrs)
        for child in element.children:
            if not isinstance(child, str):
                wrap(child)
    for element in [*parsed._automatic_styles.values(), *parsed._list_styles.values()]:
        wrap(element)
    if cycle:
        parsed._automatic_styles["S0"].attrs["style:parent-style-name"] = "S5"
    reader = OdtReader()
    reader._automatic_styles = parsed._automatic_styles
    reader._list_styles = parsed._list_styles
    return reader

def test_style_properties_resolved_once_per_read():
    reader = styles()
    CountedAttributes.reads = 0
    for _ in range(12):
        for i in range(6):
            assert reader._flags(f"S{i}")["bold"] is True
    assert CountedAttributes.reads <= 120

def test_nearest_properties_survive_a_parent_cycle():
    reader = styles(True)
    assert reader._flags("S0") == {"bold": True, "italic": True}
    assert reader._flags("S5") == {"bold": True}

def test_list_style_is_resolved_once_per_read():
    reader = styles()
    CountedAttributes.reads = 0
    for _ in range(12):
        assert reader._list_is_ordered("L") is False
    assert CountedAttributes.reads <= 8

def test_break_property_is_resolved_once_per_style():
    reader = styles()
    CountedAttributes.reads = 0
    for _ in range(12):
        assert reader._breaks("S0", "fo:break-before") is True
        assert reader._breaks("S0", "fo:break-after") is False
    assert CountedAttributes.reads <= 4

@pytest.mark.parametrize("name,budget,text", [("copy", 4, "ABCDABCD"), ("overlap", 2, "ABCDCD"), ("unicode", 2, "éé")])
def test_legacy_repeat_byte_budget(name, budget, text):
    data = base64.b64decode(FIXTURE["legacy"][name])
    assert texts(last_word.read(data, max_repeated_bytes=budget)) == [text]
    with pytest.raises(ArchiveRefused):
        last_word.read(data, max_repeated_bytes=budget-1)

def test_first_legacy_bytes_and_records_are_free():
    for name, text in [("stored", "ABCD"), ("stored-models", "A")]:
        assert texts(last_word.read(base64.b64decode(FIXTURE["legacy"][name]), max_repeated_bytes=1)) == [text]

def test_legacy_copied_records_count_as_well_as_text():
    data = base64.b64decode(FIXTURE["legacy"]["models"])
    assert texts(last_word.read(data, max_repeated_bytes=100)) == ["A", "A"]
    with pytest.raises(ArchiveRefused):
        last_word.read(data, max_repeated_bytes=10)

@pytest.mark.parametrize("row", FIXTURE["pies"], ids=lambda row: row["name"])
def test_chart_text_uses_shared_budget(row):
    data = base64.b64decode(row["data"])
    ordinary = last_word.read(data)
    assert len(ordinary["blocks"]) == 2
    assert ordinary["blocks"][0]["option"]["series"][0]["data"][0]["name"] == "Label"
    limited = last_word.read(data, max_repeated_bytes=9 if row["name"] == "global" else 4)
    assert len(limited["blocks"]) == (0 if row["name"] == "shared" else 1)

def test_exact_odt_budget_is_shared_and_resets_per_read():
    data = base64.b64decode(FIXTURE["cases"][0]["data"])
    budget = FIXTURE["cellBytes"] * 2
    reader = OdtReader({}, budget)
    assert texts(reader.read(data)) == FIXTURE["cases"][0]["ordinary"]
    assert texts(reader.read(data)) == FIXTURE["cases"][0]["ordinary"]
    with pytest.raises(ArchiveRefused):
        last_word.read(data, max_repeated_bytes=budget-1)
    with pytest.raises(ArchiveRefused):
        last_word.read(base64.b64decode(FIXTURE["mixed"]), max_repeated_bytes=FIXTURE["cellBytes"])
    spaces = base64.b64decode(FIXTURE["cases"][2]["data"])
    assert texts(last_word.read(spaces, max_repeated_bytes=12)) == FIXTURE["cases"][2]["ordinary"]
    with pytest.raises(ArchiveRefused):
        last_word.read(spaces, max_repeated_bytes=11)

def test_odt_metadata_resets_and_first_stored_content_is_free():
    reader = OdtReader({}, 1)
    assert texts(reader.read(base64.b64decode(FIXTURE["styles"]))) == ["Text"]
    assert reader._flags("S5") == {"bold": True}
    assert reader._breaks("S0", "fo:break-before") is True
    assert reader._list_is_ordered("L") is False
    reader.read(base64.b64decode(FIXTURE["stylesChanged"]))
    assert reader._flags("S5") == {}
    assert reader._breaks("S0", "fo:break-before") is False
    assert reader._list_is_ordered("L") is True
    reader.read(base64.b64decode(FIXTURE["stylesOrder"]))
    assert list(reader._flags("S5")) == ["italic", "bold"]
