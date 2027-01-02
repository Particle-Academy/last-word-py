# last-word

## Archive read settings

`read()` and its bytes alias pass these existing archive budgets to the DOCX
and ODT readers. Defaults and document results are unchanged. Pass the settings
as read options (Python: keyword arguments):

| Setting | Default | What it limits |
| --- | ---: | --- |
| `max_archive_bytes` | 67,108,864 | Input archive bytes; also local path bytes where supported. |
| `max_entries` | 16,384 | ZIP members. |
| `max_part_bytes` | 67,108,864 | Uncompressed bytes in one member. |
| `max_expanded_bytes` | 268,435,456 | Uncompressed bytes across all members. |
| `max_compression_ratio` | 1,000 | Uncompressed/compressed ratio of one member. |

All are positive integers. A refusal names the camelCase setting in `limit`,
its configured value in `max`, and the required value in `actual`. Increase
that setting only for a trusted file after measuring the app's memory budget.
Where the API accepts a local filename, `max_archive_bytes` bounds the file before
it is loaded; raising it for a tiny file does not allocate that ceiling.

The Markdown reader keeps the format's existing ceiling of 120 nested quotes.
That follows the writable document format, rather than an app resource setting.


[![Fancified](art/fancified.svg)](https://particle.academy)

Zero-dependency `.docx` writer + reader for agentic word-processing documents —
a JSON document model with **markdown bridges**. The Python mirror of PHP
[`particle-academy/last-word`](https://github.com/Particle-Academy/last-word) and
Node [`@particle-academy/last-word`](https://github.com/Particle-Academy/last-word-js).
Sister to [`holy-sheet`](https://github.com/Particle-Academy/holy-sheet) (xlsx)
and [`dark-slide`](https://github.com/Particle-Academy/dark-slide) (pptx).

The point is the **Editor round-trip**: a WYSIWYG editor (react-fancy `Editor`)
speaks markdown; Word speaks `.docx`. LastWord bridges the two through one JSON
model — `from_markdown → to_bytes` to export a real Word file, `read →
to_markdown` to import one — with no converter sandwich (`python-docx`,
`mammoth`, `pandoc`) in between.

```python
import last_word

# Markdown in…
doc = last_word.from_markdown("""# Q3 Report

Revenue was **up 12%** — see the [dashboard](https://example.com).

- Wins
  - Enterprise renewals
- Risks
""")

# …Word file out.
data: bytes = last_word.to_bytes(doc)
last_word.write(doc, "report.docx")

# And back: .docx → model → markdown for the editor.
imported = last_word.read(data)
markdown = last_word.to_markdown(imported)
```

<!-- fancy-agents-note:start -->
> **For agents.** This package is listed on the Fancy MCP catalog server at
> `https://ui.particle.academy/mcp` (streamable HTTP, no API key; MCP id `fancy-ui`),
> with install commands and docs, alongside the rest of the kit. How an agent
> installs and uses this package is in [AGENTS.md](https://github.com/Particle-Academy/last-word-py/blob/main/AGENTS.md).
<!-- fancy-agents-note:end -->

## User-supplied contents

Pass bytes for document contents, not a string pathname. The typed byte readers
already keep those inputs separate; their behavior is unchanged. The shared
guide also documents the PHP host's explicit source selection.

## XML and model budgets

Before constructing an XML tree, reads and template operations count the unique
parts they read. All four limits are configurable positive integers:

| Option | Default | What counts |
| --- | ---: | --- |
| `max_model_elements` | 400,000 | Model-bearing paragraphs, runs and cells outside style metadata (`p`, `r`, `tc`; also `h`, `span`, `table-cell`, `a` in ODT `content.xml`). This is an input count, not an exact returned-object count. |
| `max_structure_elements` | 2,000,000 | All XML elements outside style metadata, including the model-bearing elements above. |
| `max_styles` | 100,000 | All elements in styles, numbering, font tables and themes, and in inline styles/automatic-styles scopes; not just style definitions. |
| `max_total_attributes` | 2,500,000 | All attributes, including namespace declarations, in every part read. |

These budgets overlap: a paragraph counts toward both the model-bearing and
structure budgets. Cached parts count once; each archive starts new counts.
Malformed markup is counted conservatively. The existing archive byte, per-tag,
namespace, depth and repeated-output limits remain separate.

Exceeding one raises `ArchiveRefused` with reason `archive_limit`; `limit`,
`max` and `actual` identify the budget (the limit names are camelCase in all
runtimes). Pass keyword arguments to `read()`, `from_bytes()`, `to_bytes()`,
`write()` or `convert_template()`.

### Repeated content

The existing repeated-byte budget defaults to 20,000,000 bytes across one read
(`maxRepeatedBytes` in PHP/Node, `max_repeated_bytes` in Python). Stored first
uses are free; only additional uses count. For DOCX, repeated model content is
counted as compact JSON without image data, and derived chart text beyond that
series' stored text shares the budget. Content past it is left out and counted
in `unrepresented`, as before.

For ODT, extra row/cell copies count as compact JSON and additional explicit
spaces count as UTF-8 bytes. For legacy DOC, repeated readable source bytes and
the shells of additional records share the budget. Exceeding it refuses the
file with `ArchiveRefused`, reason `archive_limit`, limit `maxRepeatedBytes`.
Existing cell, per-repeat and depth bounds still apply. Metadata caches and
budgets reset for each read. This bounds repeated work rather than promising a
universal memory or time ceiling; the XML budgets above remain independent.

Lower **all four options** above for a server with less memory. Read large
documents in a background job with an app-owned time and memory limit. Raise a
named limit only for a document you trust and after measuring it. These counts
are not a universal memory or time guarantee: strings, images, runtime and
model shape still matter.

A fresh 3.13.15 (tags/v3.13.15:4061bc4, Aug  5 2026, 13:05:39) [MSC v.1944 64 bit (AMD64)] process on Windows reading a 6,200,374-byte
DOCX near all four defaults measured **851,505,152 bytes private peak** and
**855,605,248 bytes working-set peak** (decimal GB: 0.852 /
0.856), in 37.208 seconds. This is one
stress measurement, not a bound for every accepted file. A large document
can still need substantially more RAM than its compressed size.

## The document model

A `Doc` is `{"title"?, "meta"?, "page"?, "blocks"}`. `title` is
`docProps/core.xml` `dc:title`; `meta: {"author"}` is `dc:creator` (there is no
`meta.title`: validation refuses it and `validate_and_repair` moves it to
`title`). Blocks are JSON-friendly discriminated
unions — exactly what an agent emits:

| Block | Shape |
| --- | --- |
| heading | `{"type": "heading", "level": 1-6, "runs": […]}` |
| paragraph | `{"type": "paragraph", "runs": […], "align"?}` |
| list | `{"type": "list", "ordered"?, "items": [{"runs": […], "children"?}]}` (nesting ≥ 3 deep) |
| table | `{"type": "table", "rows": [{"header"?, "cells": [{"blocks": […]}]}]}` |
| code | `{"type": "code", "language"?, "text"}` |
| quote | `{"type": "quote", "blocks": […]}` |
| image | `{"type": "image", "src": "data:image/png;base64,…", "widthPx"?, "heightPx"?, "alt"?}` |
| image, by name | `{"type": "image", "src": "image:logo"}`, for an image your code registered: `to_bytes(doc, images={"logo": png_bytes})` ([AGENTS.md](AGENTS.md#named-images)) |
| chart | `{"type": "chart", "option": <ECharts option>, "widthPx"?, "heightPx"?, "width"? (% of column), "numberFormat"?, "alt"?}` — a native, editable Word chart (bar / column / line / pie) with an embedded workbook; `option` is the same field dark-slide's chart takes |
| pageBreak | `{"type": "pageBreak", "page"?}` |
| columnBreak | `{"type": "columnBreak"}` (top level, in a stretch with columns) |
| toc | `{"type": "toc", "levels"?: 1-6}` — a table of contents, top level only |
| hr | `{"type": "hr"}` |
| shape | `{"type": "shape", "widthPx", "heightPx", "geometry"?, "fill"?, "outline"?, "anchor"?, "blocks"?, "verticalAlign"?, "alt"?}` — a shape, or a text box when it has `blocks`; floats beside the text with an `anchor` ([AGENTS.md](AGENTS.md#text-boxes-and-shapes)) |

A `Run` is an inline span: `{"text", "bold"?, "italic"?, "underline"?,
"strike"?, "code"?, "link"?, "color"?, "highlight"?}` (colors are `#RRGGBB`).
`"bookmark": "name"` marks a place that `"link": "#name"` jumps to, and `"field": "{page}"` makes the run a live Word field
([AGENTS.md](AGENTS.md#bookmarks-internal-links-fields-and-a-table-of-contents)).
`"comments": ["c1"]` puts the run in the range of a review comment from the document's own `comments` list
([AGENTS.md](AGENTS.md#review-comments)).

A Word file's tracked changes are accepted as it reads, and `trackedChanges` counts them.
`read(raw, preserve_tracked_changes=True)` keeps them as `revision` on runs and paragraphs, written back
as tracked changes; `read(raw, refuse_tracked_changes=True)` raises `TrackedChangesRefused` instead
([AGENTS.md](AGENTS.md#tracked-changes-reading)).
`read(raw, max_repeated_bytes=...)` sets how much a file may repeat of the headers, footers,
footnotes and charts it shows more than once (20,000,000 bytes by default).
A footnote is a run too: `{"text": "", "footnote": {"blocks": […]}}` (see
Footnotes below).

**It is plain `dict`s, deliberately — not dataclasses.** The model arrives as
loose JSON from an agent and the **Validator** is the gate. A dataclass would
move the gate into a constructor and reject exactly the near-miss emissions
`validate_and_repair()` exists to fix. For editor and type-checker support,
`last_word.schema.types` carries `TypedDict` definitions of every shape; nothing
at runtime constructs or checks against them.

## API

Module-level functions — Python's namespace is a module, so the peers' static
`Agent` class becomes the package itself (`last_word.agent` is the same surface
if you prefer the qualified form):

- `validate(doc)` → structured errors `[{"path", "message"}]` (empty = valid)
- `validate_and_repair(doc)` → `{"ok", "schema", "errors"}` (coerces strings to
  runs, clamps heading levels, drops unknown block types with the error
  retained). Never mutates the document you pass in.
- `to_bytes(doc)` → `bytes` (deterministic output)
- `write(doc, path)` → `{"path", "bytes", "blocks"}` — **synchronous**
- `read(bytes_or_path)` / `from_bytes(data)` → `Doc` (reads `.docx`, legacy
  `.doc`, `.odt` and `.rtf`, decided from the bytes; tolerates Word-authored
  files — outlineLvl headings, named highlights, unknown constructs degrade to
  paragraphs)
- `to_markdown(doc)` / `from_markdown(md)` → the Editor bridge (GFM: headings,
  `**`/`*`/`~~`, inline code, links, nested lists, tables, fenced code,
  blockquotes, images, `---`, `<!-- pagebreak -->`)
- `describe(doc)` → plain-text summary (title, block counts, word count)
- `styles(doc=None)` → every size and space the document is written with, in the shape of its `styles`; without a document, the defaults
- `json_schema()` → JSON Schema (draft 2020-12) for LLM tool-use
- `version()` → package version

Invalid input raises `last_word.SchemaException`, which carries the same
structured `errors` list rather than making you re-validate to find out why.

Markdown is lossy only where GFM has no syntax: underline / color / highlight
decorations, paragraph alignment and image pixel sizes are dropped on
`to_markdown`; everything else round-trips, page breaks included.

Images are embedded from data URLs (PNG/JPEG); when `widthPx`/`heightPx` are
omitted the intrinsic size is sniffed from the bytes (PNG IHDR / JPEG SOF) and
capped at 6.5in width keeping aspect.

### Footnotes

A footnote is a run with `text: ""` and a `footnote`, placed where the
reference mark goes:

```jsonc
{ "type": "paragraph", "runs": [
  { "text": "Revenue grew 18%" },
  { "text": "", "footnote": { "blocks": [
    { "type": "paragraph", "runs": [{ "text": "Audited figures, FY2026." }] }
  ] } },
  { "text": " on the prior year." }
] }
```

The model carries no number: Word numbers the marks 1, 2, 3 in document order
and sets each footnote at the foot of the page its mark is on, under a short
rule and above the footer. A footnote's `blocks` are the body's vocabulary less
`chart` and `pageBreak` (at any depth); a footnote may sit in a heading, a
paragraph, a list item, a table cell or a quote, but not inside another
footnote (validation refuses it; `validate_and_repair` drops it with a note, and
moves text typed on the mark into a run of its own before it). Nor in a header
or footer: Word has none there.

The writer emits `word/footnotes.xml` with the separator (`w:id` -1) and
continuation separator (0) Word requires, `w:footnotePr` in settings, the
`FootnoteText` / `FootnoteReference` styles, and the footnotes part's own
relationships for its links and images. A document without a footnote is
byte-identical to before. `read()` returns the same run for a `.docx`
footnote from any producer; the `.doc`, `.odt` and `.rtf` readers still skip
footnotes. Markdown, HTML, plain-text and portable export do not carry them
yet: the mark vanishes there and the footnote's text is not exported.

### Page geometry

`page.margins` takes `top`, `right`, `bottom`, `left` and the header and
footer **distances**, `header` / `footer`: points from the top edge of the page
to the header and from the bottom edge to the footer (Word's `w:pgMar`
`header` / `footer`). Defaults: 72 a side, 36 a distance.

`read()` returns only the values that differ from those defaults, and no `page`
at all when nothing does, so an absent margin means the default, not "none". A
viewer gets all six numbers from `Schema.page_margins(doc)`. Where Word puts
things: the header at `header` from the top, the body from `top`, the footer's
last line at `footer` from the bottom, footnotes at the foot of the body (above
`bottom`); Word pushes the body down when a header is taller than `top - header`
leaves room for, and up when a footer is.

### Headers and footers

`page.header` / `page.footer` are one-line bands, `{"left"?, "center"?,
"right"?, "size"?, "color"?}`, on every page. Beside them:

- **`page.firstHeader` / `page.firstFooter`** replace them on page one only
  (Word's "Different first page", `w:titlePg`); **`page.evenHeader` /
  `page.evenFooter`** on even pages (`w:evenAndOddHeaders` in settings). A kind
  with no variant shows its default on those pages too.
- An empty variant -- `{"blocks": []}`, or a band with no text such as `{}` --
  leaves that page with no header (footer) when the kind has a default band,
  and asks for nothing otherwise. `read()` returns it as `{"blocks": []}`.
- Parts are numbered by slot: `header1.xml` default, `header2.xml` first,
  `header3.xml` even (relationship ids `rIdHeader1` ... `rIdHeader3`).

Band text takes live Word fields: `{page}`, `{pages}`, `{section}`,
`{sectionpages}`, `{author}` (`meta.author`), `{title}`, `{filename}`, `{date}`,
`{time}`, and `{date:FORMAT}` / `{time:FORMAT}` with a Word picture
(`{date:d MMMM yyyy}`, `{time:HH:mm}`). Names are lower-case and exact; anything
else in braces is literal, and every token is literal in the body. Each is a
complex field whose cached result is deterministic: `1` for the page and section
numbers, the author and title for AUTHOR and TITLE, nothing for DATE, TIME and
FILENAME. `Schema.split_field_tokens()` / `Schema.field_token_of()` are the
grammar.

Any of the six may be `{"blocks": [...]}` instead, for what one line cannot hold: a
logo, an address over several lines, a table. The blocks are the body's vocabulary
less charts, page and column breaks, tables of contents and shapes, with no footnote,
and field tokens in their text are live. Never mixed with `left` / `center` / `right`.
Pictures must be PNG or JPEG bytes that match their data URL, at most 16 MiB each and
32 MiB across the bands. `read()` returns this form for a header one line could not
hold, and reports what even blocks could not:
`"unrepresented": [{"where": "/page/header", "kind": "image", "count": 1}]`.

**Not in this port** (PHP has it): the `portable` block and the portable exchange, and the
page layout (`layout()`) with the PDF route built on it.

## Sizes and spacing

A document's `styles` set the size and spacing of each kind of text once, instead of on every block:

```json
{
  "defaultSize": 11,
  "styles": {
    "heading1": { "size": 20, "spaceBefore": 18, "spaceAfter": 9 },
    "paragraph": { "spaceAfter": 6, "lineHeight": 1.15 },
    "list": { "spaceAfter": 3, "indentLeft": 18 }
  },
  "blocks": []
}
```

In points; `lineHeight` is a multiple. What you leave out keeps its default, and these defaults are the
same in the PHP, Node and Python packages:

| Key | `size` | `spaceBefore` | `spaceAfter` | `lineHeight` | `indentLeft` | `indentRight` |
|---|---|---|---|---|---|---|
| `title` | 28 | 0 | 12 | 1.079 | | |
| `heading1` to `heading6` | 18, 16, 14, 13, 12, 11 | 12 | 6 | 1.079 | | |
| `paragraph` | `defaultSize` (11) | 0 | 8 | 1.079 | | |
| `list` | `defaultSize` | 0 | 0 | the paragraph's | 36 a level | |
| `quote` | `defaultSize` | the paragraph's | the paragraph's | the paragraph's | 36 | 0 |
| `codeBlock` | 10 | 0 | 0 | 1 | 0 | 0 |
| `inlineCode` | 10 | | | | | |
| `footnote` | 10 | 0 | 0 | 1 | | |

`last_word.styles(doc)` answers with every one of these values as the document is written, and `last_word.styles()` with the
defaults. The answer has the shape of `styles`: show it in a settings form, change a value, set it back.

- **A block or a run wins over `styles`, and `styles` win over the default.**
- Body text has no `size` here: `defaultSize` is that setting. `paragraph` also covers table cells and
  the text of headers and footers that hold blocks.
- List items touch, and the space after the last one is the paragraph's, until the list's `spaceBefore` or
  `spaceAfter` is more than 0. Then every item has both.
- `title` changes the Title style in the file. No title is put on the page by itself, so nothing else shows it.
- An unknown key or a value Word does not take (a size outside 1 to 1638, a space or indent outside 0 to
  1584, a line outside 0.06 to 132) is refused, and dropped by repair.
- **With a `template`, its own styles win where `styles` say nothing.** What `styles` do say is written on the
  paragraphs and runs themselves, because the template's styles are copied byte for byte. Such a file reads
  back with the values on its blocks, not in `styles`.
- `read()` returns the sizes and spacing of a file's own styles here, once, where they are not the defaults.
- Page margins are set in `page.margins`.

## Formatting that comes from styles

Most Word documents are set by their styles. `read()` works out what each paragraph and run ends
up with: the document defaults, the theme's fonts, the table style, the paragraph style and
everything it is based on, the list level, the character style, then what the text states itself. A
value is returned only where it differs from what the writer would use unasked, so a plain document
stays short. The size and spacing of the file's own styles come back once, in `styles`. Written back, the
document looks like the file.

`False` is a real value for `bold`, `italic`, `underline` and `keepNext`: a heading that is not bold
reads as `bold: False`, because the writer's headings are bold.

What is still lost, and reported in `unrepresented`:

| Lost | Kind |
|---|---|
| all caps, hidden text, super- and subscript, raised or stretched text, double strike, outline and shadow, any underline but a single one; in a one-line header or footer, everything but its size and colour | `run-style-dropped` |
| first-line and hanging indents, tab stops, the numbers of numbered headings, a page break set by a style where the model has none, exact line heights and automatic spacing (the nearest value is used) | `layout-not-preserved` |
| lines that only a part of a table style draws (under its header row, say); a header row without shading, which is written grey | `format-approximated` |
| a title typed in the text, where the file has no title property: it becomes the document's `title` and is no longer on the page | `layout-not-preserved` |

What is still lost without a report:

- empty paragraphs, and with them the height of an empty table cell;
- the gap between a paragraph's border and its text;
- the font and colours of code blocks: only their size and spacing are kept, in `styles`;
- the bullet characters and number formats of a list;
- a table no wider than what it holds: it is written as wide as the text column;
- frames.

Styles of the file's own making are not kept by name: their look is on the text itself. To keep a house
style as styles, write onto it as a `template`.

## One page setup, for now

**Mixed pages.** A `pageBreak` carrying `page` changes the page from there on:
`{"type": "pageBreak", "page": {"orientation": "landscape", "margins": {"left": 28.8, "right": 28.8}}}`.
It is `fine-print`'s vocabulary, and there is no `sections` key. `margins` merge side
by side and every other key is replaced whole; `firstHeader` / `firstFooter` are never
inherited; `{"type": "pageBreak", "page": {}}` starts a new stretch with nothing changed.
`page.background` on a break, `page` on a break in a quote or a table cell, page keys
straight on a break and a top-level `sections` are refused; repair moves page keys into
`page`, with a note. In the file each stretch is a Word section.

Reading works the other way round: top-level `page` is the FIRST section, and each later
one a break holding only what differs from the page before it. `oddPage` / `evenPage` read
as a break and a report, `continuous` with the same size and orientation as a break with
`start: "continuous"` and its columns, anything else it changes reported, and `continuous`
with another size or orientation as a break. `w:cols` reads as `columns`. A page-number restart and a paper other than letter, legal or A4 are dropped and reported:
`"unrepresented": [{"where": "/blocks/2", "kind": "layout-not-preserved", "count": 1}]`, at
`/page` for the first section.

**Columns.** `page.columns`, on the document's page or a break's, is newspaper columns:
`{"count": 3, "space": 12, "separator": true}`, or `{"count": 2, "widths": [312, 138], "space": 18}`.
`{"type": "pageBreak", "page": {"start": "continuous", "columns": {"count": 3}}}` changes
them on the same page, and `{"type": "columnBreak"}` moves on to the next column. Limits,
codes and what reading degrades are in [AGENTS.md](AGENTS.md#columns).

## Reading .doc, .odt and .rtf

`read()` decides the format from the bytes, never a file name, and returns the
same document shape for all four:

| Format | Comes through | Does not |
|---|---|---|
| `.docx` | everything above | — |
| `.doc` (Word 97-2003) | paragraphs, headings (by built-in style, so localised names work), direct bold / italic / underline / strike, hyperlinks, nested bulleted and numbered lists, tables with header rows, page breaks | style-inherited formatting, fonts / sizes / colours, images, text boxes, headers / footers / footnotes / comments, merged cells, title |
| `.odt` | headings, paragraphs, bold / italic / underline / strike, hyperlinks, nested lists, tables with header rows and merged cells, spaces / tabs / line breaks, page breaks, title | images and frames, footnotes, comments, tracked deletions, fonts / sizes / colours |
| `.rtf` | headings (style name or outline level), direct bold / italic / underline / strike, hyperlinks, nested lists, tables (header rows where `\trhdr` marks them), Unicode, `\ansicpg` code pages, title | images and objects, footnotes, headers / footers, fonts / sizes / colours, merged cells, double-byte code pages written as raw bytes |

The compound-file (MS-CFB) and Word binary (MS-DOC) readers are this package's
own code: still no dependencies. A document converted from `.docx` to `.doc` and
`.odt` by LibreOffice reads back identical to the `.docx`; the `.rtf` differs
only in a header-row flag LibreOffice does not write. The PHP and Node engines
assert the same result on the same bytes (`tests/data/formats/report.read.json`).

What it cannot read it refuses with `UnsupportedFormatException` (a
`ValueError`), whose `format` names what the bytes are: `doc` for a Word 6/95 or
encrypted file, `xls`, `ppt`, `msg` or `cfb` for another compound file, `xlsx`,
`pptx`, `ods`, `odp`, or `unknown`. A damaged file in a supported format raises
`RuntimeError` instead.

`.docx` and `.odt` archives are validated before anything is parsed, with the
same limits as the PHP and Node engines: 64 MiB per part, 256 MiB expanded,
16,384 members, 1000:1 expansion, 256 attributes on one XML element and 250 million
namespace lookups (the namespace declarations in scope, added up over the elements
and attributes of a file; files from Office and LibreOffice take a few for each byte
of XML at most). Corrupt, duplicate, unsafe or unsupported members raise
`ArchiveRefused` (a `RuntimeError`) with a constant `reason`. The options
`max_attributes` and `max_namespace_lookups` of `read()`, `to_bytes()`, `write()` and
`convert_template()` raise the last two for a file you trust. A function that takes a
document, such as `to_markdown()`, takes the one you read that way; in place of the
command `template:convert`, call `convert_template()`.

## Writing onto a house template

```python
last_word.to_bytes(doc, template="house.dotx")  # bytes or a path, .dotx or .docx
```

The document comes out in the template's look: its `word/styles.xml` and theme are carried
verbatim and bind by Word's own style ids (`Normal`, `Title`, `Heading1`..., `Quote`,
`ListParagraph`, `Hyperlink`). Styles this package needs and the template lacks are added.
Its body, numbering and settings are never taken.

A customer's letterhead is the template's **section**. Name the parts to take:

```python
last_word.to_bytes(doc, template=letterhead, template_parts=["styles", "headers", "footers", "page"])
```

| part | takes |
|---|---|
| `styles` | the styles and theme. **The default** |
| `headers`, `footers` | every such part the section references, byte for byte, with its images |
| `page` | page size and orientation, margins, header and footer distances, gutter |

**Your document's own settings win, field by field**: a `page.header` replaces all of the
template's headers, and `page.size`, `page.orientation` and each of `page.margins` that one
value. With `template_first_page_only=True` the letterhead is on the first page alone, and
later pages get your own `page.header` / `page.footer`, or nothing.

To write a read document back onto its own original, drop `page.header` and `page.footer`
first: `read()` fills them, and left in they are your own and win.

**A template is a customer upload, so it is read as hostile.** Anything unusable raises
`last_word.TemplateException` rather than falling back to the built-in look: a DOCTYPE, a
header or footer part over 2 MiB, images over 16 MiB each or 32 MiB in all, an external link
that is not http, https or mailto (so an externally linked image is never fetched or
copied), an embedded object, an image that is not PNG, JPEG, GIF, BMP, TIFF, EMF or WMF, a
field that pulls content in (`INCLUDEPICTURE`, `LINK`, `DDE`...), or an unknown part name.
`None` or an empty template is no template.

## Word and LibreOffice templates (.dotx, .ott)

A `.dotx` is a `.docx` whose main part is declared a template; an `.ott` is an
`.odt` whose `mimetype` (and manifest root entry) says `text-template`. `read()`
reads both exactly as it reads their twins and adds `"sourceKind": "template"`.
A document read has no `sourceKind` key.

```python
last_word.read("letterhead.dotx")              # {..., "sourceKind": "template"}
last_word.convert_template("letterhead.dotx")  # .docx bytes ("document" | "template" | None = flip)
```

```
last-word template:convert letterhead.dotx letterhead.docx
python -m last_word template:convert memo.odt memo.ott --to=template
```

Conversion rewrites only the declaration: the content-type value in
`[Content_Types].xml`, or the ODF `mimetype` entry plus the manifest's root
`media-type` (ODF 1.3 requires the two to match). Every other member is copied
as its original zip record, byte for byte, and `mimetype` stays first and
stored. The output archive is byte-identical to the PHP engine's
(`tests/test_template_parity_php.py`).

Refused with `OfficeTemplateRefused` (a constant `reason`): macro-enabled
templates `.dotm` (`macro_enabled`; never read, never converted, and a `.docm`
is not converted either), and a package declaring a template of another family
or whose parts disagree with its declaration (`family_mismatch`).

## Document versions as ops

A version history cannot keep a .docx per edit, and hashing the bytes cannot
keep a one-word edit small. `last_word.diff(a, b)` is the op list that turns
document `a` into document `b`; store `diff(newer, older)` and a version is the
ops that restore it.

```python
import last_word

ops = last_word.diff(before, after)
# [{"op": "blocks.replace", "path": "/blocks/4/rows/1/cells/1/blocks", "index": 0, "block": {...}}]

last_word.reduce(before, ops)                                 # equals `after`, key order aside
last_word.diff(doc, last_word.read(last_word.to_bytes(doc)))  # [] -- a save without a change records nothing
```

- **Exact.** `reduce(a, diff(a, b))` equals `b`. The ops are verified by
  replaying them; if they do not reproduce `b`, the diff is one `doc.replace`.
- **Small.** Every list is aligned by content -- the blocks, a quote's blocks, a
  list's items and children, a table's rows, a row's cells, a cell's blocks -- so
  rewording a paragraph inside a table cell is one `blocks.replace` at that
  cell's path, and moving a block is one `blocks.move`.
- **Same file, no ops.** Documents that write the same file (`equivalent(a, b)`:
  merged runs, a header row's bold, a dropped empty paragraph) diff to `[]`.
  Both documents must be valid, because that check writes them.
- **Interchangeable with PHP and Node.** The same two documents give the same
  ops, in the same order, as `Agent::diff` and `Agent.diff`, so a history
  written by any engine replays in the others. Equality is therefore PHP's:
  `1` and `1.0` differ, and so do `True` and `1`.

Blocks have no ids, so a list op names the list by JSON Pointer and the item by
index:

| op | `path` ends in | value key |
|---|---|---|
| `blocks.insert` / `remove` / `move` / `replace` | `blocks` | `block` |
| `items.*` | `items` or `children` | `item` |
| `rows.*` | `rows` | `row` |
| `cells.*` | `cells` | `cell` |
| `doc.set` `{key, value}` | -- (null removes; `blocks` refused) | `value` |
| `doc.replace` `{doc}` | -- | `doc` |

`insert` clamps its index and creates a missing list; `remove`, `replace` and
`move` skip an index out of range; `move` removes at `from`, then inserts at
`to`. `reduce` never modifies its input and skips any op whose path, position
or key does not resolve. `op_schema()` is the JSON Schema for one op, for
validating ops on the wire or registering the vocabulary as an LLM tool.

`reduce` says nothing about an op it skipped. `reduce_with_report` returns the
same document plus one entry per skipped op:

```python
result = last_word.reduce_with_report(doc, ops)
result["document"]   # exactly what last_word.reduce(doc, ops) returns
result["skipped"]    # [{"index": 2, "op": "items.replace", "code": "wrong-list-kind",
                     #   "reason": "items ops edit a list whose path ends in /items or /children."}]
```

`index` is the op's position in the list (0 for a single op). The codes are a
closed list, `DocReducer.SKIP_CODES`: `unknown-op`, `invalid-doc`,
`invalid-key`, `invalid-path`, `wrong-list-kind`, `path-unresolved`,
`not-a-list`, `missing-value`, `invalid-index` and `index-out-of-range`, with
the same messages PHP's `Agent::reduceWithReport` gives.

## Moving between runtimes

The three engines are the same library. Only the call shape changes:

| | PHP | Node | Python |
| --- | --- | --- | --- |
| import | `use LastWord\Agent;` | `import { Agent } from "@particle-academy/last-word"` | `import last_word` |
| bytes | `Agent::toBytes($doc)` | `Agent.toBytes(doc)` | `last_word.to_bytes(doc)` |
| write | `Agent::write($doc, $path)` | `await Agent.write(doc, path)` | `last_word.write(doc, path)` |
| read | `Agent::read($bytes)` | `Agent.read(bytes)` | `last_word.read(data)` |
| markdown | `Agent::fromMarkdown($md)` | `Agent.fromMarkdown(md)` | `last_word.from_markdown(md)` |
| repair | `Agent::validateAndRepair($doc)` | `Agent.validateAndRepair(doc)` | `last_word.validate_and_repair(doc)` |
| errors | `SchemaException->errors` | `SchemaException.errors` | `SchemaException.errors` |
| versions | `Agent::diff($a, $b)`, `Agent::reduce($doc, $ops)` | `Agent.diff(a, b)`, `Agent.reduce(doc, ops)` | `last_word.diff(a, b)`, `last_word.reduce(doc, ops)` |
| skipped ops | `Agent::reduceWithReport($doc, $ops)` | `Agent.reduceWithReport(doc, ops)` | `last_word.reduce_with_report(doc, ops)` |

`write` is async in Node **only** because browsers have no synchronous
filesystem. PHP and Python are both synchronous, and that is the whole
difference.

## Cross-language parity, as a test result

The metadata slots match both mirrors exactly: the title lives in
`docProps/core.xml` (`dc:title`, with `meta.author` as `dc:creator`) and a code block's `language` in a
`lastword:code:{lang}` content-control tag (quotes use `lastword:quote`). The
**same file opens in any of the three engines**, and title plus code language
round-trip in every direction.

That is asserted, not asserted-to. `tests/test_parity_php.py` drives the **PHP
writer as a subprocess** and requires **byte-identical OOXML parts** for every
fixture, and `tests/test_cross_read.py` reads a frozen `.docx` written by the
**Node** writer and compares the recovered model. Run the suite with:

```sh
PHP_BIN=/path/to/php python -m pytest
```

A missing PHP interpreter is a loud skip locally and a hard failure under `CI` —
a parity suite that quietly stops comparing anything reads exactly like one that
compares everything.

Whole-`.docx` byte equality across engines is **not** a goal and never will be:
PHP writes through `ZipArchive` with its own timestamps and version-made-by,
this port writes a fixed 1980-01-01 DOS date. A reader sees parts, never the
compression.

## Requirements

Python 3.11+. No runtime dependencies, deliberately and permanently — `zipfile`
and `xml.etree.ElementTree` are standard library and generic infrastructure. An
all-in-one office library would own the document model, and the model is the
product.

---

## ⭐ Star Fancy Dev Kit

If this package is useful to you, a quick ⭐ on the repo really helps us build a better kit. Thank you!

Small ZIP64 archives from streaming writers are supported under the same
configurable archive limits. Inconsistent metadata is refused.
