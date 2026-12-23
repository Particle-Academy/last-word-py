"""What reading and writing cost, each held to a limit that stops the test: the work runs in
a Python of its own, which is stopped at its time limit, and memory is what it allocates at
its highest. The work takes a few seconds at most; the limits leave room for a busy machine.
"""

from __future__ import annotations

import base64
import io
import json
import random
import subprocess
import sys
import tracemalloc
import zipfile
from pathlib import Path
from typing import Any, Callable

import last_word
from last_word.reader.docx_reader import DocxReader
from last_word.writer.docx_writer import DocxWriter
from tests import _model_parity
from tests._files import docx, part, with_parts
from tests.test_hostile_docx import REL, bitmap, breaks, fld, hdr, p, picture, r, sections, t, url, with_media, words

Doc = dict[str, Any]
ROOT = Path(__file__).resolve().parents[1]


def within(work: Callable[[], None], seconds: int, megabytes: int | None = None) -> None:
    """Run one of this file's functions in its own process, stopped after so many seconds."""
    call = f"import sys; sys.path[:0] = {[str(ROOT / 'src'), str(ROOT)]!r}; from tests import test_cost; test_cost.measured({work.__name__!r}, {megabytes!r})"
    done = subprocess.run([sys.executable, "-c", call], cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=seconds)
    assert done.returncode == 0, done.stderr[-2000:]


def measured(name: str, megabytes: int | None) -> None:
    work = globals()[name]
    if megabytes is None:
        work()
        return
    tracemalloc.start()
    work()
    peak = tracemalloc.get_traced_memory()[1] / 2**20
    assert peak < megabytes, f"{peak:.0f} MB"


# ---------------- pictures in headers ----------------


def many_headers_one_picture() -> None:
    names = [f"header{i}" for i in range(1, 601)]
    parts: dict[str, Any] = {"word/media/p.png": bitmap(0, 15_900_000), **with_media(*((name, "p.png") for name in names))}
    parts |= {f"word/{name}.xml": hdr(words(name) + p(picture())) for name in names}
    doc = last_word.read(sections(names, parts))
    assert len(breaks(doc)) == 599


def test_a_picture_many_headers_show_is_looked_at_once() -> None:
    within(many_headers_one_picture, 20)


def one_header_showing_a_picture_often() -> None:
    parts: dict[str, Any] = {"word/media/p.png": bitmap(0, 2**22), "word/header1.xml": hdr(p(picture()) * 101), **with_media(("header1", "p.png"))}
    doc = last_word.read(sections(["header1"], parts))
    shown = doc["page"]["header"]["blocks"]
    assert len(shown) == 101 and len({id(block["src"]) for block in shown}) == 1
    raw = last_word.to_bytes(doc)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        assert len([name for name in archive.namelist() if "/media/" in name]) == 1


def test_a_picture_shown_often_in_one_header_is_held_once() -> None:
    within(one_header_showing_a_picture_often, 60, 80)


def test_headers_that_differ_only_in_their_picture_stay_different() -> None:
    one, two = bitmap(1, 1000), bitmap(2, 1000)
    parts: dict[str, Any] = {"word/media/a.png": one, "word/media/b.png": two, "word/media/c.png": one}
    parts |= {f"word/header{i}.xml": hdr(words("same") + p(picture())) for i in (1, 2, 3)}
    parts |= with_media(("header1", "a.png"), ("header2", "b.png"), ("header3", "c.png"))

    def shown(names: list[str]) -> list[str]:
        raw = sections(names, parts)
        _model_parity.assert_files_read_alike({"headers": raw})
        pages = [block["page"] for block in last_word.read(raw)["blocks"] if block["type"] == "pageBreak"]
        return [page["header"]["blocks"][1]["src"] if page.get("header", {}).get("blocks") else str(page.get("header")) for page in pages]

    # The last section has none.
    assert set(shown(["header1", "header2", "header1", "header2"])) == {url(one), url(two), "{'blocks': []}"}
    # The same header from two parts, its picture the same bytes in two more, is no change.
    assert shown(["header1", "header3", "header2"]) == ["None", url(two), "{'blocks': []}"]


def test_two_bands_are_one_object_only_when_they_are_equal() -> None:
    rng = random.Random(3)
    reader = DocxReader()
    sources = [url(bitmap(i, 5)) for i in range(2)]
    for i, src in enumerate(sources):
        reader._picture_digests[id(src)] = f"digest {i}"

    def value(depth: int) -> Any:
        kind = rng.randrange(8 if depth else 5)
        if kind < 5:
            return rng.choice(["", "a", "digest 0", "1", 1, 1.0, True, None, "a\nb", '{"": "digest 0"}'])
        if kind == 5:
            return [value(depth - 1) for _ in range(rng.randrange(3))]
        if kind == 6:
            return {key: value(depth - 1) for key in rng.sample(["", "type", "src", "text"], rng.randrange(3))}
        return {"type": "image", "src": rng.choice([*sources, "digest 0"])}

    met: dict[str, Any] = {}
    equal = 0
    for _ in range(4000):
        band = {"blocks": [value(2) for _ in range(rng.randrange(1, 3))]}
        key = json.dumps(band, sort_keys=True)
        equal += key in met
        assert reader._one_band(band) is met.setdefault(key, band)
    assert equal > 100 and len({id(band) for band in met.values()}) == len(met)


# ---------------- a header's section number ----------------


def long_header_many_sections() -> None:
    def band(word: str) -> Doc:
        return {"blocks": [{"type": "paragraph", "runs": [{"text": f"{word} {i}"}]} for i in range(20_000)]}

    turn = [{"type": "paragraph", "runs": [{"text": "a"}]}, {"type": "pageBreak", "page": {}}]
    last_word.to_bytes({"page": {"header": band("h"), "footer": band("f")}, "blocks": turn * 1000})


def test_a_header_many_sections_keep_is_searched_once() -> None:
    within(long_header_many_sections, 25)


def test_a_section_number_is_found_wherever_a_header_holds_text() -> None:
    def runs(text: str) -> Doc:
        return {"type": "paragraph", "runs": [{"text": text}]}

    image = {"type": "image", "src": url(bitmap(0, 10)), "widthPx": 10}
    turn = [runs("a"), {"type": "pageBreak", "page": {}}]
    bands: dict[str, tuple[Doc, int]] = {
        "plain": ({"blocks": [runs("Section {section}")]}, 3),
        "text like a data URL": ({"blocks": [runs("data: {section}")]}, 3),
        "beside a picture": ({"blocks": [image, runs("{section}")]}, 3),
        "in a table": ({"blocks": [{"type": "table", "rows": [{"cells": [{"blocks": [runs("{section}")]}]}]}]}, 3),
        "none": ({"blocks": [image, runs("data: section")]}, 1),
        "one line": ({"left": "{section}"}, 3),
    }
    docs = {name: {"page": {"header": band}, "blocks": [*turn, *turn, runs("b")]} for name, (band, _) in bands.items()}
    for name, doc in docs.items():
        with zipfile.ZipFile(io.BytesIO(last_word.to_bytes(doc))) as archive:
            headers = [entry for entry in archive.namelist() if entry.startswith("word/header")]
        assert len(headers) == bands[name][1], name
    _model_parity.assert_parity(docs)


# ---------------- links ----------------


def one_long_link_on_many_runs() -> None:
    link = "https://example.com/" + "a" * 100_000
    runs = "".join(t("a", "<w:b/>" if i % 2 else "") for i in range(4000))
    more = f'<Relationship Id="rIdL" Type="{REL}hyperlink" Target="{link}" TargetMode="External"/></Relationships>'
    raw = with_parts(
        docx(p(f'<w:hyperlink r:id="rIdL">{runs}</w:hyperlink>')),
        {"word/_rels/document.xml.rels": lambda xml: xml.replace("</Relationships>", more)},
    )
    doc = last_word.read(raw)
    read = doc["blocks"][0]["runs"]
    assert len(read) == 4000 and read[0]["link"] == link and len({id(run["link"]) for run in read}) == 1
    out = last_word.to_bytes(doc)
    assert part(out, "word/_rels/document.xml.rels").count(link) == 1
    assert last_word.read(out)["blocks"] == doc["blocks"]


def test_a_link_target_many_runs_share_is_held_and_written_once() -> None:
    within(one_long_link_on_many_runs, 30, 60)


def test_each_part_has_one_relationship_for_each_link_target() -> None:
    a, b = "https://example.com/?q=1&r=2", "https://example.com/?q=1&r=2#"

    def linked(*links: str) -> Doc:
        return {"type": "paragraph", "runs": [{"text": f"t{i}", "bold": i % 2 == 0, "link": link} for i, link in enumerate(links)]}

    note = {"text": "", "footnote": {"blocks": [linked(b, a, b)]}}
    changed = {"text": "new", "link": a, "revision": {"insert": {"id": "r1", "author": "Ann"}}}
    image = {"type": "image", "src": url(bitmap(0, 10))}
    doc: Doc = {
        "page": {"header": {"blocks": [linked(b, b, a)]}, "footer": {"blocks": [linked(a, a)]}},
        "blocks": [
            linked(a, b, a),
            image,
            {"type": "paragraph", "runs": [{"text": "x", "link": a}, note, {"text": "y"}, note]},
            {"type": "paragraph", "runs": [changed]},
            linked("https://example.org/", b),
        ],
    }
    raw = last_word.to_bytes(doc)
    counts = {"document": 3, "header1": 2, "footer1": 1, "footnotes": 2}
    assert {name: part(raw, f"word/_rels/{name}.xml.rels").count("relationships/hyperlink") for name in counts} == counts
    # Numbered at its first use: a, b, the picture, then the third target.
    ids = [xml.split('"')[0] for xml in part(raw, "word/document.xml").split('<w:hyperlink r:id="')[1:]]
    assert ids[:3] == [ids[0], ids[1], ids[0]] and ids[3:5] == [ids[0]] * 2 and ids[6] == ids[1]
    assert int(ids[1][3:]) == int(ids[0][3:]) + 1 and int(ids[5][3:]) > int(ids[1][3:]) + 1
    _model_parity.assert_parity({"links": doc})


# ---------------- pictures ----------------


def one_named_image_placed_often() -> None:
    raw = last_word.to_bytes({"blocks": [{"type": "image", "src": "image:logo"}] * 200}, images={"logo": bitmap(0, 2**20)})
    assert part(raw, "word/document.xml").count("<w:drawing>") == 200


def test_a_named_image_is_encoded_once() -> None:
    within(one_named_image_placed_often, 60, 30)


def one_long_jpeg_often() -> None:
    jpeg = b"\xff\xd8\xff" + b"\xe0\x00\x02\xff" * 2**18
    image = {"type": "image", "src": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()}
    DocxWriter().to_bytes({"blocks": [image] * 500})


def test_the_size_of_a_picture_is_read_once() -> None:
    within(one_long_jpeg_often, 20)


def one_picture_drawn_very_often() -> None:
    image = {"type": "image", "src": url(bitmap(0, 8000)), "widthPx": 9, "heightPx": 9}
    raw = last_word.to_bytes({"blocks": [image] * 60_000})
    assert part(raw, "word/document.xml").count("<w:drawing>") == 60_000


def test_writing_drawings_takes_time_in_proportion_to_their_number() -> None:
    within(one_picture_drawn_very_often, 25)


def very_many_tables() -> None:
    cell = {"blocks": [{"type": "paragraph", "runs": [{"text": "a cell of a few words"}]}]}
    DocxWriter().to_bytes({"blocks": [{"type": "table", "rows": [{"cells": [cell]}]}] * 60_000})


def test_writing_tables_takes_time_in_proportion_to_their_number() -> None:
    within(very_many_tables, 25)


# ---------------- fields, tables, text ----------------


def a_field_with_many_separators() -> None:
    body = r(fld("begin")) + r(f"<w:instrText>{'q ' * 10**6}</w:instrText>") + r("<w:instrText>zz</w:instrText>") + r(fld("separate") * 80_000) + t("1") + r(fld("end"))
    assert last_word.read(docx(p(body)))["blocks"] == [{"type": "paragraph", "runs": [{"text": "1"}]}]


def test_the_instruction_of_a_field_is_read_once() -> None:
    within(a_field_with_many_separators, 20)


def a_wide_table_of_merged_cells() -> None:
    from last_word.writer.docx_writer import _layout_rows

    wide = 60_000
    rows = [{"cells": [{"runs": [], **({"rowSpan": 2} if i % 2 else {})} for i in range(wide)]}, {"cells": []}]
    laid, columns = _layout_rows(rows)
    assert columns == wide and [len(line) for line in laid] == [wide, wide // 2]


def test_a_wide_table_of_merged_cells_is_laid_out_in_one_pass() -> None:
    within(a_wide_table_of_merged_cells, 20)


def long_runs_of_vertical_tabs() -> None:
    from last_word.helpers import xml

    assert xml.allowed("a" + "\x0b" * 100_000) == "a"
    assert xml.allowed("\x0c" * 100_000 + "a") == "a"
    assert xml.allowed("a\x0b" * 200_000 + "a") == "a " * 200_000 + "a"


def test_parting_words_takes_time_in_proportion_to_the_text() -> None:
    within(long_runs_of_vertical_tabs, 20)
