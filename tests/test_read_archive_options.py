"""Archive settings reach both public readers and retain structured refusals."""
import json
from pathlib import Path

import pytest

from last_word import read, from_bytes, ArchiveRefused
from last_word.archive.source_archive import SourceArchive

CASES = json.loads((Path(__file__).parent / "data/archive-options.json").read_text())
FORMATS = Path(__file__).parent / "data/formats"


def assert_limit(work, key):
    with pytest.raises(ArchiveRefused) as caught:
        work()
    error = caught.value
    assert (error.reason, error.limit, error.max) == ("archive_limit", key, 1)
    assert error.actual > 1
    assert key in str(error) and "1" in str(error)


def test_has_all_five_shared_archive_settings():
    assert len(CASES) == 5


@pytest.mark.parametrize("row", CASES, ids=[row["key"] for row in CASES])
@pytest.mark.parametrize("format", ["docx", "odt"])
def test_forwards_the_archive_setting_through_the_read_and_alias(row, format):
    data = (FORMATS / f"report.{format}").read_bytes()
    normal = read(data)
    for method in [read, from_bytes]:
        assert_limit(lambda: method(data, **{row["python"]: 1}), row["key"])
        assert method(data, **{row["python"]: row["default"]}) == normal


@pytest.mark.parametrize("row", CASES, ids=[row["key"] for row in CASES])
def test_names_the_low_level_budget(row):
    data = (FORMATS / "report.docx").read_bytes()
    assert_limit(lambda: SourceArchive.open(data, {row["key"]: 1}), row["key"])


@pytest.mark.parametrize("row", CASES, ids=[row["key"] for row in CASES])
@pytest.mark.parametrize("bad", [0, -1, True, 1.5, "1"])
def test_refuses_invalid_values(row, bad):
    with pytest.raises(ValueError, match=row["python"]):
        read((FORMATS / "report.docx").read_bytes(), **{row["python"]: bad})


def test_bounds_paths_with_the_selected_byte_limit():
    path = FORMATS / "report.docx"
    assert_limit(lambda: read(path, max_archive_bytes=1), "maxArchiveBytes")
    assert read(path, max_archive_bytes=path.stat().st_size) == read(path.read_bytes())


def test_does_not_allocate_a_large_budget_for_a_small_file():
    path = FORMATS / "report.docx"
    assert read(path, max_archive_bytes=4_294_967_296) == read(path.read_bytes())
