# Contributing to fancy-last-word (last-word-py)

Notes for anyone, human or agent, working ON this package's code. How to USE the
package is in [AGENTS.md](./AGENTS.md); what it is, is in [README.md](./README.md).
`CLAUDE.md` is a symlink to this file, so Claude Code reads these notes when it
works in this repo.

The Python mirror of PHP `particle-academy/last-word` and Node
`@particle-academy/last-word`: a zero-dependency `.docx` writer + reader over a
JSON document model, plus markdown bridges.

This file describes **this repository's code**. Process — releases, version
policy, backports, cross-repo conventions — lives in the envelope's `RULES.md`
and must not be copied here.

## Layout

```
src/last_word/__init__.py        public façade re-exports
src/last_word/agent.py           the Agent surface, as module-level functions
src/last_word/exceptions.py      SchemaException, UnsupportedFormatException, ArchiveRefused, ImageRefused, TemplateException, OfficeTemplateRefused, TrackedChangesRefused
src/last_word/cli.py             `last-word template:convert` (PHP: src/Cli.php + bin/last-word); __main__.py runs it
src/last_word/archive/source_archive.py   bounded zip validation before any read (PHP Archive/SourceArchive, Node zip/source-archive.ts)
src/last_word/archive/office_template.py  .dotx/.ott classification + template:convert (PHP Archive/OfficeTemplate)
src/last_word/archive/part_xml.py         the one way an XML part gets parsed (PHP Archive/PartXml, Node reader/part-xml.ts)
src/last_word/schema/schema.py   Schema (VERSION, json_schema())
src/last_word/schema/validator.py
src/last_word/schema/repairer.py
src/last_word/schema/types.py    TypedDicts — editor hints only
src/last_word/writer/docx_writer.py
src/last_word/writer/docx_template.py     a house template opened for its look (PHP Writer/DocxTemplate)
src/last_word/writer/template_section.py  its letterhead, checked and renamed; the limits on band pictures
src/last_word/writer/named_images.py      images the host registers by name (PHP Writer/NamedImages)
src/last_word/reader/docx_reader.py
src/last_word/reader/format.py       content sniffing: docx / doc / odt / rtf / named refusals
src/last_word/reader/doc_reader.py   Word 97-2003 .doc
src/last_word/reader/doc/compound_file.py   MS-CFB container
src/last_word/reader/doc/word_binary.py     MS-DOC FIB, piece table, FKPs, styles, lists
src/last_word/reader/odt_reader.py
src/last_word/reader/odt/xml_dom.py  ordered, qualified-name XML parser (Node has one; PHP has DOM)
src/last_word/reader/rtf_reader.py
src/last_word/reader/code_page.py    Windows code pages, one table for all three engines
src/last_word/reader/structure.py    run merging + list nesting shared by the legacy readers
src/last_word/markdown/to_markdown.py
src/last_word/markdown/from_markdown.py
src/last_word/helpers/xml.py     escaping + the XML declaration
src/last_word/helpers/image_size.py
src/last_word/helpers/php.py     PHP semantics Python does not share
src/last_word/ops/doc_diff.py        DocDiff: diff, equivalent, same, hunks
src/last_word/ops/doc_reducer.py     DocReducer: applies ops (JSON Pointer paths)
src/last_word/ops/doc_op_schema.py   DocOpSchema: the op JSON Schema
src/last_word/ops/_php_array.py      PHP array semantics for the ops (Node: src/ops/php.ts)
```

The layout mirrors the two peers file-for-file on purpose: a reviewer moving
between the three should recognise where they are. If you add a module here that
has no counterpart there, say why in its docstring.

## The one thing that decides everything: PHP parity

**`tests/test_parity_php.py` runs the PHP writer as a subprocess and requires
byte-identical OOXML parts.** That is the acceptance test for the writer, and it
is why several things in here look un-Pythonic. Before changing any byte the
writer emits, understand that you are changing the contract with two other
engines.

Run the suite with an interpreter it can actually spawn:

```sh
PHP_BIN='C:/Users/.../php.exe' python -m pytest
```

`pythonpath = ["src"]` is set, so a bare checkout with nothing but pytest runs
everything — no install step.

### Never cast the deciding vote on an open ruling

`.ai/plans/polyglot/parity/documents.md` §1.2 holds a ruling table for ~40
places where the PHP and Node engines already disagree. **That reconciliation
has not happened**, and the shipped PHP engine is the only executable oracle, so
this port follows **PHP everywhere**, including where the ruling table has
already decided against it. Doing otherwise would turn a documented 2-way
disagreement into an undocumented 3-way one.

Every such site carries a `# RULING PENDING:` comment naming what the ruling
says. `grep -rn "RULING PENDING" src/` is the whole worklist for when U3 lands.
Do not "fix" one of them in isolation — the reconciliation is a coordinated
change across all three engines in one release train.

## Invariants

**XML is built by string concatenation, never `ElementTree.tostring`.** Attribute
order, self-closing style, namespace prefixes and the escaped character set are
all part of the byte contract, and the serialiser reproduces none of them
faithfully. `helpers/xml.py` mirrors PHP's `Helpers\Xml` exactly:
`text()` escapes `& " < >` (ENT_COMPAT — **not** the apostrophe), `attr()` adds
`'` → `&apos;` (XML1, not HTML's `&#039;`).

**Text of any length is collected in a list and joined once.** Adding to a string copies
it when it is long, so a `+=` for each block, run, row or line takes time with the square
of their number. `+=` is for the few pieces of one element's properties. `test_cost.py`
stops a writer that forgets.

**Never call the builtin `round()`.** Python's is banker's rounding, PHP's is
half away from zero — `round(0.5)` is `0` here and `1` there. Image extents and
the read-back `widthPx`/`heightPx` both round, so the builtin is a one-pixel
disagreement with the reference on exactly the values a fixture picks. Use
`helpers.php.php_round` / `php_int_round`. `intdiv` is plain truncation, which is
`//` for the positive values this code uses.

**The rest of `helpers/php.py` exists for the same reason.** `php_truthy` is
`!empty()` — the string `"0"` is empty in PHP and truthy in Python. `is_numeric`
rejects booleans and accepts `" 12 "` and `"1e5"`. `php_str` casts `True` to
`"1"` and `None` to `""`. Reach for them wherever the reference leans on a PHP
primitive; do not open-code the shim at the call site.

**The zip is deterministic and platform-independent.** Fixed part order, a fixed
`date_time=(1980, 1, 1, 0, 0, 0)`, and a pinned `create_system = 0` — without
that last one `ZipInfo` picks the host platform and the same document produces
different bytes on Windows and Linux. Nothing writes a temp file: the archive is
built in a `BytesIO`, unlike PHP, whose `ZipArchive` needs a real path.

**Every XML part goes through `archive/part_xml.py`, which refuses a DOCTYPE.** A
`.docx` never legitimately carries one, and it is the entry point for
entity-expansion attacks. A part carrying one is treated as unparsable rather than
trusted to a parser flag. `test_part_xml.py` fails if `src/` parses XML anywhere else.

**The reader's deep walks use explicit stacks.** `_parse_inline_container`,
`_block_children` and `_first_descendant_by_name` are all driven by
attacker-supplied nesting, and Python's ~1000-frame limit is hit far sooner than
the peers' would be. Block containers still recurse (much clearer) but carry
`MAX_CONTAINER_DEPTH`, so a hostile file degrades instead of raising
`RecursionError` — the reader's contract is that it never throws on strange XML.
That cap is Python-only; the peers have no equivalent.

**The Repairer copies before it edits.** PHP arrays are values and JS objects are
spread; Python dicts are references, so a repairer that edited in place would
silently rewrite the agent's own document. `test_round_trip.py` pins it.

**The document model is plain `dict`s.** `schema/types.py` is TypedDicts for
editors and type checkers only — nothing constructs, isinstance-checks or
coerces to them. Making the model a dataclass would move the validation gate
into a constructor and reject exactly the loose JSON `validate_and_repair()`
exists to fix.

**Markdown indexes by codepoint, and that is fine.** PHP indexes by byte, but
every delimiter the inline parser scans for is ASCII, and no ASCII byte occurs
inside a UTF-8 multi-byte sequence — the offsets agree wherever they are
compared. The regexes carry `re.ASCII` because their PHP originals have no `/u`
modifier; dropping it would quietly make a non-breaking space a valid heading
separator here and nowhere else. The table-cell split is a hand-written scanner
even though `re` has lookbehind, because that is the algorithm the Rust and Go
ports must implement without lookaround.

## The ops run on PHP arrays

`ops/` (diff, reduce, the op schema) is held to PHP's ANSWERS, not just to
round-tripping: a version history written by one engine is replayed by another,
so the op list itself is the contract. Everything there goes through
`ops/_php_array.py`:

- **Equality is PHP's canonical JSON** (`canon`): `True` is not `1`, `1` is not
  `1.0`, `[]` is `{}`, `{"0": x}` is `[x]`. Python's `==` gets the first two
  wrong. Never compare documents with `==` inside `ops/`.
- **`bool` before `int`, every time** (`position`, `identical`, `php_key`).
- **`canon` raises `ValueError`** where PHP's `json_encode` fails -- NaN, INF, a
  lone surrogate, more than 4096 nested arrays -- and walks an explicit stack, so
  that limit is PHP's and not Python's recursion limit.
- **The reducer is pure.** It copies each level it changes and the public entry
  points deep-copy once; `diff` deep-copies the ops it returns, because they
  hold values taken from `b`.

## Testing

TDD, vectors first. The suite is pytest, and the vector numbering matches the
peers' (`.ai/knowledge/last-word-spec.md`, and `documents.md` §5.4 for 9–11):

| File | What it pins |
| --- | --- |
| `test_parity_php.py` | byte-identical parts vs PHP for the shared fixture table |
| `test_parity_extra.py` | the same, for the writer paths that table misses |
| `test_package_validity.py` | the container is a well-formed OPC package — the half parity cannot prove, since two engines emitting the same broken package still agree |
| `test_determinism.py` | two `to_bytes` calls are byte-equal |
| `test_round_trip.py` | vector 1 — canonical doc survives `to_bytes → read` |
| `test_markdown.py` | vectors 2–4 — fixpoint, byte identity, and through-docx |
| `test_validator.py` | vector 4 — errors and repairs, `path`/`message` verbatim |
| `test_reader_tolerance.py` | vector 5 — Word-authored files, plus the DOCTYPE and depth guards |
| `test_describe.py` | vector 6 |
| `test_images.py` | vector 7 — sniffing and the 6.5in cap, asserted on the MODEL |
| `test_chart.py` | the `chart` block (last-word#4), case for case with PHP's `ChartTest`; `tests/data/charts.json` is the shared fixture `test_parity_php.py` also writes through PHP, workbook parts included |
| `test_footnotes.py` | footnote runs (validate, repair, write, read), case for case with PHP's `FootnoteTest`, plus the parts held byte-identical to the PHP writer |
| `test_first_page_bands.py` | `page.firstHeader` / `firstFooter` / `evenHeader` / `evenFooter`: slot-numbered parts, `w:titlePg` / `w:evenAndOddHeaders`, read-back rules, case for case with PHP's `FirstPageBandsTest` less its template cases |
| `test_blocks_bands.py` | `{blocks}` headers and footers: every public function, and files another producer wrote, compared with PHP's through `tests/_model_parity.py` |
| `test_band_fields.py` | header/footer field tokens, `Schema.split_field_tokens` / `field_token_of`, and `meta.author`, case for case with PHP's `BandFieldsTest` |
| `test_bands_parity_php.py` | the same constructs part for part against the PHP writer, plus digests pinning that nothing written before 0.9.0 moved (PHP's own 0.15.0 goldens, which this port's 0.8.0 matched) |
| `test_mixed_page_refusal.py` | near-miss keys on a break and top-level `sections` refused, case for case with PHP's `MixedPageRefusalTest` |
| `test_mixed_pages.py` | `pageBreak.page`: the sections written, parts per text width, the read mapping and the fixpoint, case for case with PHP's `MixedPagesTest`, and every part byte-identical to the PHP writer; `tests/data/formats/two-sections.*` is PHP's own read of a real two-section file |
| `test_bookmarks_fields.py` | bookmarks, internal links, body fields and the toc: every public function and other producers' markup against PHP |
| `test_comments.py` | review comments, replies and resolved state: every public function and other producers' parts against PHP |
| `test_tracked_changes.py` | `revision` on runs and paragraphs; the accept, preserve and refuse reads of other producers' files, against PHP |
| `test_template_writing.py` | `template`, `template_parts`, `template_first_page_only`: every document on every template, each hostile letterhead and its message, against PHP |
| `test_named_images.py` | Images registered by name, against the fixture the PHP and Node packages share (its sha256 is pinned) |
| `test_shapes.py` | `shape` blocks, text boxes and `anchor`; DrawingML, VML and `mc:AlternateContent` from other producers, against PHP |
| `test_columns.py` | text columns, column breaks and continuous breaks: every public function and other producers' `w:cols` against PHP |
| `test_page_decoration.py` | `page.background` / `page.border`, every public function compared with PHP's through `tests/_model_parity.py` |
| `test_cost.py` | time and memory of hostile files and documents: the work runs in a Python of its own, stopped at a limit |
| `test_page_geometry.py` | `page.margins.header` / `.footer` and `Schema.page_margins()`, case for case with PHP's `PageGeometryTest` |
| `test_cross_read.py` | a frozen Node-written `.docx` read back |
| `test_legacy_formats.py` | `.doc` / `.odt` / `.rtf` read as the `.docx` does, held to the PHP read (`tests/data/formats/report.read.json`) as JSON text; refusals by name; the hostile-input guards on files `tests/legacy_files.py` builds |
| `test_rtf_reader.py` | the RTF tokenizer's rules one at a time, case for case with PHP and Node |
| `test_source_archive.py` | the archive guard's limits and reason codes, case for case with PHP `SourceArchiveTest` and Node `source-archive.test.ts` |
| `test_office_template.py` | `.dotx` / `.ott` reading, `.dotm` and cross-family refusals, `convert_template` and the CLI, case for case with PHP `OfficeTemplateTest`; the LibreOffice oracle case runs where LibreOffice is installed and skips elsewhere |
| `test_template_parity_php.py` | the converter's WHOLE output archive, byte for byte against PHP (the converter writes the container itself, so unlike the writer's it IS comparable) |
| `test_part_xml.py` | the XML gate through the public reader and on its own, case for case with PHP's `PartXmlTest` |
| `test_php_helpers.py` | the shims, `php_round` above all |
| `test_doc_ops.py` | `diff` / `reduce` / `op_schema` / `equivalent`, case for case with PHP's `DocOpsTest` |
| `test_doc_ops_report.py` | `reduce_with_report`: each skip's code and message, and that its document is `reduce()`'s, case for case with PHP's `DocOpsReportTest` |
| `test_doc_ops_parity_php.py` | the same ops, key order and int/float included, as PHP's `Agent::diff` / `reduce` over one batched `scripts/php_ops.php` run |
| `tests/conformance/` | the shared `fancy-conformance` fixture tables |

**A new model feature is proved with `tests/_model_parity.py`.** Its
`assert_parity(docs)` runs each document through both engines and compares the
validation errors, the repair, `describe`, `to_markdown`, every part written and the
model read back; `assert_files_read_alike(files)` does it for files neither engine
wrote. Put the hostile and the invalid documents in the same table as the good ones.

`tests/fixtures.py` owns `DOCS` (ported verbatim from the Node suite — do not
"improve" an entry), `EXTRA_DOCS` (this port's additions) and `normalize_doc`
(the PHP suite's `lwNormalizeDoc`). `tests/data/` holds the frozen fixtures,
copied from the PHP repo rather than read across a sibling checkout: a
cross-read vector that only runs when the neighbouring repo happens to be cloned
is a vector that stops running.

Assert image sizing on the **read-back model**, not on EMU — a rounding-order
difference then surfaces as a model diff instead of hiding inside an extent
nobody compares.

**The agent guide is part of the shipped surface.** `src/last_word/agent_guide.md`
is the PHP package's guide byte for byte (`test_agent_guide.py` pins the hash),
and `test_agent_guide_covers_the_api.py` fails on an exported Agent function it
never names. Release checklist:

- [ ] guide reviewed against this release's CHANGELOG

## Where reading differs from PHP

Everything the writer writes is byte-identical. What `read()` returns for these files
from other producers is not the same as the PHP package's, in the version this port was
last compared with (0.23.0). Each is on purpose or harmless; `_model_parity` reports them
if a test table holds such a file.

| In the file | Here |
| --- | --- |
| `mc:AlternateContent` in a paragraph that also holds a table of contents | reads as anywhere else: the choice when it is understood |
| an empty simple field first in a paragraph, before a table of contents | is kept as a field run with no text |
| text after a simple field that wraps only a table of contents | stands alone, with no empty run of that field before it |
| a field with an empty result inside a deleted passage | is kept as a field run with no text, with `preserve_tracked_changes`; the change is counted |
| a bookmark that is a point beside a table of contents | is kept, in a paragraph of its own |
| a column break in a header | is counted at `/page/header` |
| footnotes shown or read more than once | the `count` of `tracked-change`, `format-approximated`, `link`, `shape` and `structure-not-recovered` can differ |
| a header, footnote or chart shown in several places | may be one shared object |

`validate()` also refuses an empty list as the `borders` of a tracked change's old
formatting: here `[]` is not an object.

## Known non-fixpoints

`md → docx → md` is **not** byte-identical when the document has a table header
row. The writer forces `bold` into each header-cell run's `rPr` rather than
leaving it to a style, because style-only bold does not survive a read-back into
the model — so the header returns emphasised and markdown renders
`| **Name** | **Value** |`. PHP does exactly the same for the same input. The
chain settles after one application, which is what `test_markdown.py` asserts.

**The MODEL does not round-trip either, for the same reason.**
`read(to_bytes(doc)) != doc` for a `header: true` table: the reader honestly
reports the bold it finds. The alternatives were to stop bolding header rows —
changing every existing consumer's output — or to have the reader strip bold
from header rows, which would discard bold an author really asked for.
`fancy-conformance` case `last-word/docx-constructs 0042` spells the loss out,
and `0044` proves the fixpoint check can return `False` at all.

## No runtime dependencies. Permanently.

If you think you need one, you have found something worth reporting, not
installing. `python-docx`, `lxml` and every all-in-one office library are out —
they would own the document model, and the document model is the product. Test
dependencies are a different question and need no ceremony.
