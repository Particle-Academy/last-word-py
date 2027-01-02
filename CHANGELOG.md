# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

**Pre-1.0, breaking changes land in MINOR releases.** Until `1.0.0` the version
number cannot promise what semver promises; read this file before upgrading a
minor.

## [Unreleased]

## [0.16.2] - 2027-01-02

### Security

- Reads now honor the archive settings supplied by the app. Very large or
  deeply nested files are refused before they use too much memory. Refusals
  identify the setting and its value. **Consumer action:** raise the named
  read setting deliberately for trusted files that need a larger budget;
  the existing defaults are unchanged. Local path reads use `max_archive_bytes`.

### Fixed

- Files whose writer streams its output (small ZIP64 archives) open again.

## [0.16.1] - 2027-01-01

### Security

- A small crafted document could consume far more memory or time than
  its size suggests. Additional content now shares the existing repeated-byte
  budget across DOCX, ODT and legacy DOC; ODT and DOC refuse a file that
  exceeds it. Repeated metadata lookups avoid unnecessary work. Stored
  first uses remain unchanged. **Consumer action:** upgrade if you read
  documents from other people; raise a limit only for trusted files
  after measuring them.

## [0.16.0] - 2026-12-31

### Security

- **A small document from somebody else could use up the server's memory.** The readers had no limit on
  how much a document may contain once it is unpacked. They have one now: a document over it is refused with the existing
  `ArchiveRefused` limit error. Readers count model-bearing elements,
  structure, style metadata and attributes before constructing XML trees.
  Defaults across unique parts read are 400,000 model-bearing elements,
  2,000,000 structure elements, 100,000 style elements and 2,500,000
  attributes. These are independent of the existing archive byte limits.
  **Consumer action:** upgrade when accepting documents from other people.
  Lower all four configurable limits on smaller servers; raise the named
  limit only for trusted documents after measuring them. See the README
  for what each limit counts and the measured memory requirements.

### Changed

- Docs: how to read contents that somebody sent. `read()` and `convert_template()` take `bytes` as contents and a
  string as a file name, and never guess between them.
  **Consumer action:** none, as long as an upload reaches them as `bytes`.

## [0.15.0] - 2026-12-30

### Added

- **Sizes and spacing are settings of the document.** A new optional `styles` object sets the size, the
  space before and after, the line height and the indent of `title`, `heading1` to `heading6`,
  `paragraph`, `list`, `quote`, `codeBlock`, `inlineCode` and `footnote`, once for the whole document:
  `{"styles": {"heading1": {"size": 20}, "paragraph": {"spaceAfter": 6}}}`. The names and the defaults are
  the same in the PHP, Node and Python packages. A block or run that says otherwise wins, and a
  document without `styles` is written byte for byte as before. The README has the table.
  **Consumer action:** none.
- `last_word.styles(doc)` gives every size and space a document is written with, in the shape of `styles`, and
  `last_word.styles()` the defaults, for a settings form.

### Changed

- **BREAKING: `read()` returns the formatting a .docx takes from its styles.** It used to read only what a
  paragraph or run states itself, so a document set by its styles came back in this package's own look,
  with nothing in `unrepresented`. Now the document defaults, the theme's fonts, paragraph, character and
  table styles, everything they are based on and the levels of a list are resolved, and a value is
  returned where it differs from what the writer uses unasked. A document this package wrote reads as before.
  What you may see that you did not:
  - `styles` (new, see above) with the size and spacing of the file's own headings, body text, lists, quotes
    and so on, where they are not the defaults. Blocks carry only what differs from that.
  - runs, paragraphs, headings, tables and cells with more of the keys they already had (`size`, `font`,
    `color`, `spaceAfter`, `borders`, `cellPadding`, `shading` and so on), and `defaultFont` and
    `defaultSize` from the default paragraph style. A file that names no font or size at all is in Times
    New Roman 10, as Word shows it.
  - `bold`, `italic`, `underline` or `keepNext` as `False`, where the style this package writes would turn it on.
    **Consumer action:** test these for being true, not for being there.
  - a list where a style numbers its paragraphs, a heading where a style is one by name (`heading 1`) or by
    outline level, a paragraph where the outline level is 9 (body text; it was a heading 6), and a
    `pageBreak` before a paragraph whose style starts a page.
  - a header or footer line with the `size` and `color` its style gives it.
  - more entries in `unrepresented`: `run-style-dropped`, `layout-not-preserved` and `format-approximated`
    for what the model cannot hold. The README lists it.

  **Consumer action:** none to write a document back; it now looks like the file. If you want your own look
  on a document you read, drop the formatting keys, `styles`, `defaultFont` and `defaultSize` before you write it.
- **BREAKING: a list item's paragraph properties are written.** `align`, `spaceBefore`, `spaceAfter`,
  `lineHeight`, `indentLeft`, `indentRight`, `keepNext`, `shading` and `borders` on an item were
  accepted and then ignored. They are now written and read back. **Consumer action:** remove them from
  items where you do not want them to show.
- **BREAKING: `bold`, `italic` and `underline` set to `False` are written**, so they win over the style of a heading,
  a quote or a link, and over the bold of a header row; so is `keepNext: False` on a heading. They used to
  do nothing. **Consumer action:** leave the key out where you do not mean it.

### Security

- **BREAKING: a file with more than 256 attributes on one XML element is refused** with `ArchiveRefused`:
  `reason` is `archive_limit`, and the new `limit`, `max` and `actual`, and the message, name the limit
  `maxAttributes`, its value and what the file needs. This package reads such a file quickly, but not every
  reader does, and the PHP, Node and Python packages give one file one answer. A part in an encoding that
  these files do not use (UTF-7 or EBCDIC, say) is refused too, with the reason `archive_unsupported`. Files
  from Office, LibreOffice and this package are far below the limit and read as before.
  **Consumer action:** none. If a file you trust is refused, raise the limit:
  `read(data, max_attributes=1000)`. `from_bytes()`, `to_bytes()` and `write()` (for a template) and
  `convert_template()` take it too. A template over it raises `TemplateException`, as for the other limits.
- **BREAKING: a file with more than 250 million namespace lookups is refused** the same way, with the limit
  `maxNamespaceLookups`: the declarations in scope, added up over the elements and attributes of the file.
  Files from Office, LibreOffice and this package are far below it.
  **Consumer action:** none. If a file you trust is refused, raise the limit:
  `read(data, max_namespace_lookups=1_000_000_000)`, wherever `max_attributes` goes.

## [0.14.2] - 2026-12-30

### Fixed

- **What a table cell holds can no longer end its cell or its row in markdown.** Code holding a pipe, and a link
  whose address held one, split the column in two, and a lone `\r` began a new row.
  A pipe in code or in a link's address is now written `\|`. Where an odd number of
  backslashes stands before it, GFM has no way to write it, so in code that one backslash and
  the pipe become plain text between two code spans, and in an address the pipe becomes `%7C`.
  A line end (`\r`, `\r\n` or `\n`) in a run is a space; in an address in a cell it is
  `%0D` or `%0A`. **Consumer action:** none, unless you compare the markdown of such cells.

### Security

- **A small hostile file or text can no longer keep a reader busy.** Time grew with the square
  of the length for: an .odt start tag with a long run that is not an attribute (minutes at
  100 KB), an .odt or .docx text split by many comments, the text of a long .doc paragraph or
  field and of an .rtf in many pieces, .doc fields in each other, and `from_markdown()` on a
  long run of `[` or `![`. All now take the time their length takes, and read the same.
  **Consumer action:** none; update if you read files or markdown from others.
- **Quotes in quotes in markdown end at 120 deep.** What is quoted deeper is read as text of
  the 120th quote. Past 120 such a document could not be written, and past about 1,000 the call raised `RecursionError`.
  **Consumer action:** none.

## [0.14.1] - 2026-12-27

### Changed

- Tests: the fancy-conformance pin moved from 0.71.0 to 0.72.0 (dev-only).
  No runtime dependency was added; nothing to do.
- Tests: the fancy-conformance pin moved from 0.70.0 to 0.71.0 (dev-only). No runtime change; nothing to do.
- Tests: the fancy-conformance pin moved from 0.64.0 to 0.70.0 (dev-only). No runtime change; nothing to do.

### Fixed

- `describe()` counts blocks and block types on the accepted text, matching its
  word count; pending changes keep their separate line. Accepting deleted or
  moved-away text retains its bookmark as an empty point in both the default
  reader and revision acceptance, so internal links still have a destination.
  Hidden and non-body bookmarks remain excluded. No consumer action is needed.

## [0.14.0] - 2026-12-23

**What you must do: mostly for code that reads files it did not write.** `read()` now returns block types and keys it used to drop or flatten (`shape`, `toc`, `columnBreak`, `comments`, runs with `field`, headers with `blocks`), and `validate()` refuses a few documents it used to accept. Each entry marked BREAKING says what to change.

### Added

- **`page.background` and `page.border`: a page colour and a frame around every page** (PHP 0.12.0). `{"background": "#FDFAF3", "border": {"style": "double", "width": 6, "color": "#B08D57", "inset": 18}}` writes `w:background` (with the setting that shows it) and `w:pgBorders`, and `read()` gives both back. A break's page may change the border, not the background. `Schema.page_frame(doc)` and `Schema.page_size(doc)` resolve the defaults for a viewer. `validate()` checks both, and `validate_and_repair()` removes an invalid one with a note. Messages, parts and the read-back are PHP's, compared in `tests/test_page_decoration.py`. **Consumer action:** `read()` now returns `page.background` / `page.border` for a Word file that has them; accept the two keys, or drop them before writing if you do not want the frame.

- **A header or footer can hold blocks.** `page.header`, `footer`, `firstHeader`,
  `firstFooter`, `evenHeader` and `evenFooter` take `{"blocks": [...]}`: a logo, an
  address over several lines, a table (PHP 0.14.0). Their pictures and links live in the
  part's own relationships, field tokens in their text are live, and pictures are checked
  byte for byte under a cap each (16 MiB) and one across the bands (32 MiB). `describe()`
  says what each holds.

- **Text columns, column breaks and continuous breaks** (PHP 0.22.0). `page.columns`, on the document's page or a break's, is `{"count": 3, "space": 12, "separator": true}` or, unequal, `{"count": 2, "widths": [312, 138], "space": 18}` (Word's `w:cols`). `pageBreak.page.start` is `"nextPage"` or `"continuous"`: the columns change on the same page. A `{"type": "columnBreak"}` block moves on to the next column. They must fit the text width of their page, to the twip. `validate()` refuses with a `code` on the error (`columns_too_wide`, `column_break_nested`, ...), `validate_and_repair()` makes them the nearest that fit and drops no text, and `describe()` adds a `Columns:` line. Tables, charts and images in columns are laid out against the narrowest one. `Schema.column_geometry()` and `Schema.columns_fit()` resolve them for a viewer. A document without columns writes the same bytes. See AGENTS.md "Columns".

- **Bookmarks, internal links, live fields in body text and a table of contents** (PHP 0.22.0). A run's `bookmark` names the place it marks, and `"link": "#name"` jumps to it. A run's `field` is one token (`{page}`, `{date:d MMMM yyyy}`, ...) written as a live Word field, its `text` the value shown until Word updates it. A `{"type": "toc", "levels": 3}` block is a table of contents that Word fills in when the file opens. All four read back to the same model. `validate()` refuses a repeated bookmark and a link to a missing one (`bookmark_unknown`); `validate_and_repair()` drops the name or the link and keeps the text. `describe()` adds a `Bookmarks:` line. A document using none of them writes the same bytes. See AGENTS.md.

- **Review comments, with replies and resolved state** (PHP 0.22.0). The document's `comments` list holds `{id, author, initials?, date?, text, replyTo?, done?}`, and a body run's `comments` names the ones it is about; the range is those runs, and a run with `text: ""` is a point. Written as Word writes them (`word/comments.xml`, and `word/commentsExtended.xml` for a reply or a resolved thread) and read back to the same model, from Word's files too. `author` and `initials` may hold no control, bidi or zero-width characters. Limits: 10,000 comments, 32 on one run, 32,768 characters each. Every refusal carries a `code` (`comment_unanchored`, `comment_range_broken`, ...), `validate_and_repair()` fixes what it can without inventing an author, and `describe()` adds a `Comments:` line. The writer never adds a timestamp of its own. A document without comments writes the same bytes. See AGENTS.md "Review comments".

- **Tracked changes in the model, kept through read and write** (PHP 0.22.0). `read(raw, preserve_tracked_changes=True)` returns each run's and paragraph's `revision` (`insert`, `delete`, `moveFrom`, `moveTo`, `format`), and writing it back produces the same Word tracked changes. The same shape authors new ones. `validate()` refuses what Word cannot hold, with a `code` (`revision_range_broken`, `revision_move_unpaired`, ...); `validate_and_repair()` fixes authors, dates and missing ids and never drops a change, because dropping a deletion would make deleted text live. `to_markdown()`, the word count and the default read see every change accepted. `describe()` adds a `Tracked changes:` line. Limit: 10,000 changes. The other formats' readers do not detect them. A document without `revision` writes the same bytes. See AGENTS.md "Tracked changes (writing and keeping)".
- **`trackedChanges` on what `read()` returns**, `{"present": True, "insertions", "deletions", "moves", "formatChanges"}`, when a .docx holds any; absent otherwise. Writing such a document back erases the pending changes unless it was read with `preserve_tracked_changes=True`.
- **`read(raw, refuse_tracked_changes=True)`** raises `TrackedChangesRefused` (a `RuntimeError`, with the counts) for a .docx that holds tracked changes. Both options work on `from_bytes()` too, and cannot be combined.

- **Text boxes and shapes** (PHP 0.22.0). A `shape` block, `{"type": "shape", "geometry": "roundRect", "widthPx": 240, "heightPx": 96, "fill": "#FFF4D6", "outline": {"color": "#B7791F", "width": 1}, "blocks": [...]}`, is one of 40 preset shapes; with `blocks` it is a text box holding the body's own blocks. Written as the DrawingML shape Word 2010 and later reads. It is inline, or floats beside the text with an `anchor`: `{"horizontal": {"relativeTo": "margin", "align": "right"}, "vertical": {"relativeTo": "paragraph", "offset": 0}, "wrap": "square"}`, offsets in points. `read()` gives both back, from Word's DrawingML and from VML. Every refusal carries a `code` (`shape_nested`, `anchor_offset_invalid`, ...), `validate_and_repair()` never drops a box's text, and `describe()` adds a `Shapes:` line. Limits: 1,000 shapes in a document, 500 blocks and 32,768 characters in one text box. A document without shapes writes the same bytes. See AGENTS.md "Text boxes and shapes".

- **Named images.** Your code registers images by name and the model places one with
  `{"type": "image", "src": "image:logo"}`, in the body, a footnote, a text box or a header
  or footer that holds `blocks`: `to_bytes(doc, images={"logo": png_bytes})`. An image is
  PNG or JPEG bytes, a data URL, or `{"data", "widthPx"?, "heightPx"?, "alt"?}`. `images`
  and `image_limits` are keyword options of `validate`, `validate_and_repair`, `to_bytes`,
  `write`, `json_schema` and `guide`; the last two tell the model which names exist. A
  document writes exactly the bytes it would with the image as a data URL. Bad
  registrations raise the new `ImageRefused`, with a stable `reason`. Ports PHP 0.21.0.

- **Writing onto a house template.** `to_bytes()` and `write()` take `template` (a `.dotx` /
  `.docx`, bytes or a path), `template_parts` (`styles`, the default, `headers`, `footers`,
  `page`) and `template_first_page_only`: the document comes out in the template's styles and
  theme and, when asked, on its letterhead, header and footer parts copied byte for byte.
  The document's own bands and page settings win. A template that cannot be used or carried
  safely raises the new `TemplateException` and never falls back to the built-in look.
  That includes a header, footer, styles or theme part that is not strictly well-formed XML,
  one with a prefix it never declares among them.
  Without a template the output is byte for byte what it was. Ports PHP's `template`,
  `templateParts` and `templateFirstPageOnly`; the seven conformance rows this port skipped
  now run.

### Changed

- **The writer stores each distinct picture once**, however many places show it, in the body, a footnote, a header or a footer. The file is smaller and shows the same. A document that shows no picture twice writes the same bytes. **Consumer action:** none, unless you count the files under `word/media/`.

- **The 32 MiB limit on header and footer images counts each distinct image once.** The same logo in every header used to count at each. **Consumer action:** none.

- **`validate()` lists `title` and `meta` errors before `defaultFont`, `defaultSize` and `page` ones**, the order PHP has always used. Only the order of the list changes. **Consumer action:** none, unless you compared the list positionally.

- **The shared fixtures are pinned to fancy-conformance 0.64.0** (was 0.45.0). Test-only. **Consumer action:** none.

- **BREAKING: `read()` returns a header or footer that one line cannot hold as
  `{"blocks": [...]}`**, where it used to return the first paragraph's text and say nothing
  about the logo, table or further lines it dropped. **To do:** if you read
  `page.header["left"]` (or `center`, `right`) from files you did not write, check for
  `"blocks"` first. Bands this package wrote read exactly as before.
- **BREAKING: `page.header` and `page.footer` in the `{blocks}` form are now checked and
  written**, and so refused when they mix `blocks` with `left`, `center`, `right`, `size` or
  `color`, or hold a chart, a page break or a footnote. Before, the port accepted them and
  wrote no header. **To do:** nothing, unless `validate()` now names one of these;
  `validate_and_repair` drops what a band cannot hold, with notes.
- `validate()` reports a run's `color` and `highlight` before its `font`, `size` and
  `letterSpacing`, the order PHP uses.
- What `read()` could not represent in a header or footer is in `unrepresented`, by place
  and count, and `describe()` lists it.

- **BREAKING: `read()` returns columns and continuous section breaks instead of dropping them.** `w:cols` of two or more is `page.columns`, where it used to be a `layout-not-preserved` report. A continuous section is `{"type": "pageBreak", "page": {"start": "continuous", ...}}`, where there used to be no break. A column break in a body paragraph of a section with columns splits the paragraph around a `columnBreak` block; elsewhere it still reads as a newline, now reported. **To do:** if you treat every `pageBreak` as a new page, check `page["start"]`: `"continuous"` is not one. If you switch on block types, accept `columnBreak`.

- **BREAKING: a link to `"#name"` must name a bookmark in the document.** `validate()` used to accept any string, and the file then pointed at nothing. Now it is refused, and `read()` returns such a link as plain text, counted in `unrepresented` as kind `link`, from `.docx`, `.odt`, `.rtf` and `.doc` alike. **To do:** put `"bookmark": "name"` on the run to jump to, or let `validate_and_repair()` drop the link.
- **BREAKING: `read()` returns body fields and tables of contents as such.** A PAGE, NUMPAGES, DATE, AUTHOR ... field in body text is a run with `field`, where it used to be merged into the text around it, and a TOC is one `toc` block, where it used to be its cached entries as paragraphs. Bookmarks appear on runs. **To do:** if you compare or join runs, expect a paragraph with a field to have more of them; if you switch on block types, accept `toc`.

- **BREAKING: `read()` returns a file's review comments** as `comments`, on the document and on the runs they are about, where it used to drop them. Runs either side of a comment's edge are no longer merged. **To do:** if writing a read document back must not carry the review along, remove `comments` from the document and from every run first. A comment that sits only on a picture, on code or on the document's title has no run to carry it, so it is dropped and counted in `unrepresented` (`comment`, at `/comments`).

- **BREAKING: `read()` returns `shape` blocks for a .docx file's text boxes and shapes**, where it used to drop them in silence, their text included. What the model cannot hold is counted in `unrepresented` (`format-approximated`, `layout-not-preserved`, `shape`, `nested-block`). **To do:** if you switch on block types, accept `shape`; if you only want the text, put each shape's `blocks` in its place. A file read before lost its text box text, so read the original again.

- **A link target is written once in each part.** The body, each header or footer and the footnotes hold one relationship for each distinct target, with the id given at its first use there, however many runs link to it. A document that links to one place twice therefore writes different bytes for the same content, and later relationship ids in that part move down; it reads back the same. **Consumer action:** none, unless you compare or hash the files `to_bytes()` writes: record new hashes for documents that use a link more than once in a part.

- **An image `src` starting `image:` is now a named image.** One naming no registered image
  is refused with `code: "image_unknown"` (it was the general bad-`src` error before), and
  `validate_and_repair()` keeps the block instead of dropping it, so the result stays
  `ok: False` until the name is corrected. If you never emit such a `src`, do nothing.

### Fixed

- **No number stops a read or a check.** A page size, column count, picture size or list level of `1e999`, or of 400 or 5,000 digits, in a `.docx` or `.odt` raised `OverflowError` or `ValueError` out of `read()`; a picture size that long is now left off, and any other saturates. `validate()`, `validate_and_repair()` and `describe()` answer for any value in any field, an integer of 5,000 digits or an object where a string belongs included. Only ASCII digits count as numbers. **Consumer action:** none.

- **BREAKING: `validate()` refuses a number that is not finite, wherever a number goes:** a picture, chart or table size, a column weight, a chart's data and labels, a header's text size, as well as a run's `size` and `letterSpacing` and a paragraph's spacing and indents. An integer too large for a double, such as `10**400`, counts as not finite; it used to raise from `to_bytes()`. **Consumer action:** if you compute sizes or chart data, leave a value out when it is infinite or NaN; `validate()` names its path.

- **BREAKING: `read()` returns only what `validate()` accepts.** A value the model cannot hold is left out and counted in `unrepresented`. As `format-approximated`: a border style such as `thick` or `wave` (the border reads as a single line), a border width, font size or line height of 0 or less, a colour that is not six hex digits, a table wider than its column, a column of negative width. As `layout-not-preserved`: a negative header or footer distance, a page frame with no room inside it, columns that do not fit the page, a page break in a footnote. They used to come back as they were, and writing the document raised. **Consumer action:** if you use one of these values from `read()`, treat a missing one as the default, and look in `unrepresented` for what was left out.

- **BREAKING: `validate()` refuses blocks nested deeper than a file can hold** (`nesting_too_deep`). The quotes (2 each), tables (3) and text boxes (9) around a block may add up to 240: 120 quotes, or 80 tables. Deeper ones were written as a file `read()` then refused. `validate_and_repair()` and `read()` replace what is deeper with what it holds, and `read()` counts it (`nested-block`). `reduce()` and `diff()` copy a document of any depth. **Consumer action:** none, unless you build blocks nested that deep: flatten them, or let `validate_and_repair()` do it.

- **Characters XML cannot hold no longer make a file unreadable.** U+0000 to U+001F (but for tab and line breaks), lone surrogates, U+FFFE and U+FFFF are dropped from every text and attribute as it is written. A vertical tab or a form feed between two words becomes a space, so the words stay apart. **Consumer action:** none.

- **A chart `read()` cannot model is counted.** A radar, scatter, 3-D or Word 2016 chart, or one whose part cannot be read, is in `unrepresented` as `chart`, at its place; it used to disappear without a word. **Consumer action:** none, unless you require `unrepresented` to be absent.

- **A footnote mark is kept** inside a `w:fldSimple` (it stands after the field), in a paragraph that holds nothing else but a picture or a page break, and in a text box the model does not keep, whose footnotes follow its text. The mark of a footnote whose text is all deleted goes with it. **Consumer action:** none.

- **A table of contents inside a simple field is read once.** Where a `w:fldSimple` wraps one, `read()` gave an empty run of that field on either side of the `toc` block. Text beside it in the same field still reads as that field. **Consumer action:** none.

- **A colour with a line break after it is refused.** `"#FF0000\n"` used to pass `validate()`. **Consumer action:** none, unless you send one.

- A picture whose base64 leaves its padding off is written, as PHP writes it, instead of
  turning into its alt text.

- **`read()` no longer returns moved text twice.** A tracked move's source (`w:moveFrom`) is dropped, as accepting it does; before, the passage appeared where it left and where it arrived. **To do:** nothing, unless you removed the duplicates yourself.
- **`read()` joins a paragraph whose mark was deleted to the next one**, as Word's Accept All does, instead of keeping two paragraphs. The joined paragraph has the following one's properties. A deleted mark joins the empty paragraph after it, and not the one after that. **To do:** nothing, unless you relied on the paragraph count of a file with tracked deletions.

- **`mc:AlternateContent` reads one branch, and never drops its text.** In a paragraph both the choice and its fallback were read, so the text appeared twice; in a run, between paragraphs and in a header it was lost. `read()` now takes the choice it understands, else the fallback, and reads markup it can do neither with as its text, reported as `shape`. **To do:** nothing, unless you removed the duplicates yourself.

### Security

- **BREAKING: an XML part nested past 257 elements deep is refused.** Each element is counted as it opens, so a `word/document.xml` past the limit makes `read()` raise `RuntimeError`; the same goes for every other part, `[Content_Types].xml` included. The `.odt` reader already had this limit. **Consumer action:** none if you already handle the `RuntimeError` that `read()` raises for a file it cannot read; if you do not, catch it.

- **What a file or a document repeats is worked on once.** Reading: text under nested elements is read once and not once a level; a header many sections show, a footnote many marks name, a chart, a picture and a link target are each held once; headers are compared by their pictures' digests; a field's instruction is read at its first separator only. Writing: a header is searched for `{section}` once, a picture's size is read once and a named image is encoded once; the time to write grows with the number of blocks, runs, rows and lines, and not with its square. Measured with Python 3.13 on one Windows machine: 300 headers that show one picture of 15.9 MB read in 0.2 s; a header that shows a 4 MB picture 101 times reads in 0.04 s and is written in 0.1 s, the process at 58 MB at most; a header and a footer of 20,000 paragraphs each, kept by 1,000 sections, read in 1.5 s and are written in 1.1 s; a link target of 100 KB on 2,000 runs is written in 0.02 s; a 2 MB field instruction with 8,000 separators reads in 0.1 s; a table 16,000 columns wide with every other cell merged down is written in 0.3 s; one picture of 8 KB drawn 20,000 times is written in 0.4 s. `tests/test_cost.py` runs work of these kinds, each stopped at a time limit. **Consumer action:** a header, footnote or chart shown in several places may be one object in the model `read()` returns; `copy.deepcopy()` it before you change one place only (or edit with `reduce()`, which does).

- **BREAKING: one document repeats at most 20 MB of headers, footers, footnotes and charts.** The first showing is free, and each one after it counts the size of its copy in the model, as compact JSON without image data. Past the limit a page keeps the header it has, a mark or a drawing is left out, and each is counted in `unrepresented` (`layout-not-preserved`, `structure-not-recovered`, `chart`). A header a section inherits unchanged costs nothing. The new option `read(raw, max_repeated_bytes=...)`, on `from_bytes()` too, sets another limit; anything but a whole number above 0 raises `ValueError`. **Consumer action:** none for ordinary documents, a letterhead on every page of a long one included. Raise the option if `unrepresented` shows a file you trust went past it.

- **Everything a file or a model names is checked or escaped before it reaches XML:** the borders in a tracked change's old formatting face the rules any border does, the writer writes only the border styles it has, and an image's type is PNG or JPEG. **Consumer action:** none.

## [0.13.0] - 2026-12-22

### Added

- **`last_word.reduce_with_report(doc, ops)` says which ops `reduce()` skipped, and why** (Particle-Academy/last-word#14). `reduce()` skips an op it cannot place (an `items.replace` at `/blocks`, a value under `block` where `item` is expected, an index past the end, an unknown `op`) and returns the document unchanged without a word. `reduce_with_report()` returns `{"document", "skipped"}`: `document` is exactly what `reduce()` returns, and each skipped op is `{"index", "op", "code", "reason"}`. Codes, a closed list in `DocReducer.SKIP_CODES`: `unknown-op`, `invalid-doc`, `invalid-key`, `invalid-path`, `wrong-list-kind`, `path-unresolved`, `not-a-list`, `missing-value`, `invalid-index`, `index-out-of-range`. The report comes from the same decision that skips the op, so the two cannot disagree; `DocReducer.apply_all_with_report()` is the same at the reducer level. Codes and messages are PHP's: `test_doc_ops_parity_php.py` runs every reducer case through PHP `Agent::reduceWithReport` too, so `scripts/php_ops.php` needs a PHP last-word that has it (its `main`). `reduce()` is unchanged. The agent guide names the new method (new hash). **Consumer action:** none.

### Changed

- **CI: the lab-certificate gate verifies against the lab's rotated key list.**
  The lab's first signing key is retired: certificates it already issued still
  verify, and nothing new it signs ever can. Consumers do nothing.

- **Releases need a lab-run certificate.** `publish.yml` gains a read-only
  `lab-certificate` job that every publishing job needs: a tag is published only
  when the fancy-labs lab has certified that exact version and commit. Consumers
  do nothing; this changes how releases are cut, not what the package does.
- Rebranded the display name to Fancy Dev Kit (README and package description). Package names, the npm scope, URLs and the `fancy-ui` MCP id are unchanged.
- **Docs:** `AGENTS.md` is now the guide to using this package (install, its entries on the Fancy MCP catalog server, API essentials, traps). The contributor notes it held moved to `CONTRIBUTING.md`, and `CLAUDE.md` is now a symlink to it. The README points to the MCP server and to `AGENTS.md`. No code changed; nothing to do.
- CI: re-pin org third-party allowlist to 2614224

## [0.12.2] - 2026-11-10

### Changed

- **The agent guide (`guide()`) covers the whole Agent surface.** Byte-identical to the PHP package's: it gains a "Working from an existing document" section (`read` / `from_bytes` and how a multi-section file reads, `describe`, editing by ops with `op_schema` / `reduce` / `diff` / `equivalent`, the markdown bridges, `convert_template`, and the PHP-only exchange surface), and step 3 names `validate_and_repair`. The shared guide spells names in camelCase; the snake_case function is the same one. **Consumer action:** none; a guide-only change.

### Added

- Dev: `tests/test_agent_guide_covers_the_api.py` fails when a function in `last_word.agent` exported in `__all__` exists that the guide never names as code (snake_case or camelCase), unless it is on the test's allowlist with a reason (today `guide` and `version`).

## [0.12.1] - 2026-11-04

### Security

- **A chart's cached number is read in linear time.** The pattern could backtrack badly on a very long run of digits in a hostile file's chart cache. Every value it read is still read the same. **Consumer action:** none.

## [0.12.0] - 2026-11-04

**What you must do: only if you read a `.docx` with more than one section, or wrote a page key straight on a break.** Otherwise a document writes exactly what it did, byte for byte, and reads what it did.

### Added

- **Mixed page orientation in `.docx`.** A `pageBreak` carrying `page` starts a new Word section: the vocabulary `fine-print` already has, with no new element and no `sections` key. `margins` merge side by side; every other key is replaced whole; `firstHeader` / `firstFooter` are never inherited; `page.background` on a break and `page` on a nested break are refused; `{"type": "pageBreak", "page": {}}` is valid. Each text width gets its own header and footer parts, because one-line bands hard-code tab stops; the first stretch keeps `header1`-`header3` and `footer1`-`footer3`, so a document without such a break writes the same bytes. Later parts number from 5.
- `Schema.stretches()` and `Schema.is_page_object()`: the same reading of a document as `fine-print`'s.
- `describe` says `Stretches: 3 (portrait, landscape, portrait)` for such a document.

### Changed

- **BREAKING: reading a multi-section file.** Top-level `page` is now the FIRST section (it was the last), and each later section is a `pageBreak` holding only what differs, instead of the blocks running together. **Consumer action:** if you relied on `page` being the last section, read it from the last break's `page`, or merge them with `Schema.stretches()`. A file with one section reads as before.
- **BREAKING: `pageBreak.page` is no longer refused**, and repair keeps it: a document that was `ok: false` for that reason alone is now written. **Consumer action:** none, unless you relied on the refusal.
- Repair moves a page key written straight on a break into `page`, with a note, as `fine-print` does; a background goes, also with a note, and a `page` on a nested break or one that is not an object is removed with a note. Those were `ok: false` before. Validation still refuses all of them by name, and a top-level `sections`.
- Reading reports more through `unrepresented`, kind `layout-not-preserved`: `w:cols` above 1, a page-number restart and a paper size other than letter, legal or A4 are dropped, as they always were, and now say so, in a one-section file too. `oddPage` / `evenPage` starts read as a break and a report; `continuous` with the same size and orientation reads as no break and a report. **Consumer action:** none; if you treat any report as a failure, a custom paper size now is one.
- `{section}` caches its section's number rather than 1 in each later section's part. Word computes it; LibreOffice shows the cached one.

### Removed

- The refusal `pageBreak.page is not implemented in last-word yet`, and the `/page` report counting flattened section breaks. **Consumer action:** none. `/page` still reports what the first section drops.

### Security

- Every XML part of a file now goes through one gate (`archive/part_xml.py`), which
  refuses a part declaring a DOCTYPE. A refused part reads as an unparsable one: an ODT
  part raises as it did, and any other part reads as absent. **Consumer action:** none;
  no Word or ODF file has a DOCTYPE. A part that merely mentions the word in its text is
  no longer refused.
- A package whose `[Content_Types].xml` declares a DOCTYPE, or is in an encoding the
  parser cannot read, is refused whole, with `OfficeTemplateRefused` reason
  `refused_declaration`, as a macro-enabled template is. **Consumer action:** none, unless
  you branch on `reason`. A merely malformed one reads as it did.

## [0.11.0] - 2026-11-03

**What you must do: only if you write a table cell with a `colSpan` above 1000.**
That is far past what Word itself makes (Microsoft documents 63 columns). `validate()`
now refuses it and ``validate_and_repair()`` clamps it to 1000 with a note and keeps the text. Every other
document writes exactly what it did, byte for byte.

### Added

- `Schema.MAX_COL_SPAN` (1000), also the `maximum` of `colSpan` in `json_schema()`,
  and `Schema.col_span()`, the clamp the reader and the writer share.

### Changed

- **BREAKING: `colSpan` above 1000 is a validation error**
  (`colSpan must be at most 1000`). **Consumer action:** none unless you write such
  a span; `validate_and_repair()` clamps it. `rowSpan` has no ceiling: nothing
  costs more than the rows that exist.

### Fixed

- `read()` raised `OverflowError` on a `w:gridSpan` whose exponent overflows a
  float. It now reads as a span of 1, as in PHP and Node. The reader's contract is
  that it never throws on strange XML.

### Security

- A table cell's column span had no upper limit, so a very small document could
  cost memory out of proportion to its size in `to_bytes()` and `write()`. The
  validator, the repairer, the writer and the `.docx` reader now all hold it to
  1000. Reading a `.docx` clamps and keeps the text; it never refuses for this.
  **Consumer action:** upgrade, especially if you accept documents or `.docx` files
  from users or agents.

## [0.10.0] - 2026-11-03

**What you must do: only if your documents carry `pageBreak.orientation`,
`pageBreak.margins` (or any page key straight on a break) or a top-level
`sections`.** Those were silently ignored and are now errors. Remove them, or
use `pageBreak.page`, which `fine-print` honours for PDFs today and `last-word`
will honour in a later release. Until then `last-word` refuses it. A document
without those keys writes exactly what 0.9.0 wrote, byte for byte. Mirrors PHP
`particle-academy/last-word` [Unreleased], messages and paths verbatim.

### Changed

- **BREAKING: `pageBreak.orientation`, `pageBreak.margins`, `.size`, `.header`,
  `.footer`, `.firstHeader`, `.firstFooter`, `.evenHeader`, `.evenFooter`,
  `.background`, `.border` and a top-level `sections` were silently ignored and
  are now errors.** The document came out all portrait and looked fine, with no
  word that the request had been lost. The message names the form to use:
  `a pageBreak has no orientation key; use pageBreak.page`, and
  `there is no sections key; use pageBreak.page`. Every other extra key on a break
  stays lenient. **Consumer action:** remove those keys, or for mixed pages use
  `pageBreak.page`, which is not honoured here until a later release (below).

### Added

- **`pageBreak.page` is refused until it can be written** (mixed page orientation,
  stage 1): `pageBreak.page is not implemented in last-word yet; remove page to
  keep one page setup, or write this document as a PDF with fine-print`. It applies
  at any depth, to `validate`, `to_bytes` and `write`.
- **Reading a file with section breaks now says what it flattened.** `read()` has
  always taken one page setup from such a file, the last section's, silently. It
  now adds `unrepresented: [{"where": "/page", "kind": "layout-not-preserved",
  "count": n}]`, `n` being the section breaks lost, and `describe()` gains a line
  for it. Not breaking: blocks, `page` and everything else read as before, and the
  key appears only on such a file. `Doc` gains the optional `unrepresented`. This is
  the first use of `unrepresented` in this package; PHP also reports what a header
  or footer could not hold, which this reader does not yet.

### Fixed

- **`validate_and_repair` no longer deletes what it was about to refuse.** Repair
  rewrote every break to `{"type": "pageBreak"}`, so with any unrelated repair in
  the document, a break carrying `page` or a near-miss key would have come back
  `ok: True` with the key gone. Those keys now stay, and the result is `ok: False`.
  Other extra keys on a break are still stripped by repair, as before.

## [0.9.0] - 2026-11-01

Mirrors `particle-academy/last-word` 0.16.0 (8b32d04), less its template and
`{blocks}` band parts (see Not covered).

**What you must do: nothing, unless you want first or even bands, the new
header/footer fields or `meta.author`.** With no variant band, no `meta` and
none of the new tokens, every document writes exactly what 0.8.0 wrote, part for
part (pinned by part digests: PHP's own goldens from released 0.15.0, which
released 0.8.0 of this port reproduced before any of this was written). Two
read-side changes and one write-side change can touch an existing document; see
Changed. Release order: **`fancy-conformance` 0.41.0 first** (this package's
tests are pinned to it exactly; nothing at runtime depends on it).

### Added

- **First-page and even-page bands: `page.firstHeader`, `page.firstFooter`,
  `page.evenHeader`, `page.evenFooter`**, each the one-line shape of
  `page.header` (`{left, center, right, size, color}`), or the empty
  `{"blocks": []}`. `page.header` stays "every page"; with a `firstHeader` it
  is every page but the first, with an `evenHeader` the odd pages. A kind with
  no variant shows its default on those pages too. An empty variant
  (`{"blocks": []}`, or its one-line equivalent, a band with no text such as
  `{}`, which writes the same bytes) blanks that page when the kind has a
  default band, and asks for nothing otherwise. Written as Word's `first` /
  `even` header references (`w:titlePg`, `w:evenAndOddHeaders` in settings),
  parts numbered by slot: `{kind}1.xml` default (unchanged), `{kind}2.xml`
  first, `{kind}3.xml` even, relationship ids `rId{Kind}N`. `read()` returns
  them from any producer: a first (even) variant only while `w:titlePg`
  (`w:evenAndOddHeaders`) is on, skipping one that names the same part as the
  default, and `{"blocks": []}` for a missing or empty variant part while the
  default has content. Every part byte-identical to PHP's for the same document.
- **Field tokens in header and footer text**: `{section}`, `{sectionpages}`,
  `{author}`, `{title}`, `{filename}`, `{date}`, `{time}`, and
  `{date:FORMAT}` / `{time:FORMAT}` with a Word date-time picture (one or more
  characters, none of `{`, `}`, `"` or a backslash), beside `{page}` /
  `{pages}`. Each is a live complex field, written by the same code `{page}`
  already used, its instruction between single spaces (` DATE \@ "FORMAT" `).
  The cached result is deterministic: `1` for page and section numbers;
  `meta.author` and the `title` for AUTHOR and TITLE (empty without one);
  nothing for DATE, TIME and FILENAME (no clock: the same document still writes
  the same bytes). Without a picture, DATE and TIME show in the reader's locale.
  Anything else in braces stays literal, and every token stays literal in the
  body. `read()` returns any producer's field as its token, matching its first
  word in any case, keeping a `\@` picture the grammar can hold and dropping
  every other switch. `Schema.FIELD_TOKEN`, `Schema.split_field_tokens()` and
  `Schema.field_token_of()` are the grammar (PHP `Schema::FIELD_TOKEN`,
  `splitFieldTokens()`, `fieldTokenOf()`).
- **`meta.author`**: `docProps/core.xml` `dc:creator`, written after `dc:title`
  and read back (as `meta`, right after `title`). A core part is written for a
  title or a non-empty author. The title stays the top-level `title`; there is
  no `meta.title` (validation refuses it and `validate_and_repair` moves it to
  `title`, or drops it when there is one), so `dc:title` has one slot.
  `validate_and_repair` also coerces a scalar author to text and drops a `meta`
  that is not an object.
- `Schema.PAGE_BANDS` / `Schema.PAGE_BAND_SLOTS`; `json_schema()` gains
  `properties.meta`, the four variants (`oneOf` `band` / `emptyBand`) and
  `$defs.emptyBand`; `schema.types.Meta`.
- Agent guide: the first-page band, the letterhead option and the field tokens
  (the guide's bytes and hash changed; the PHP and Node packages carry the same
  bytes). New sha256:
  `6d70d774cf630c0c40813d70ddd00191cc8a0b57a2cd3c603cae54f64a9501fa`.

### Changed

- **`read()` of a document with `w:titlePg` on, or `w:evenAndOddHeaders` on,
  now returns `firstHeader` / `firstFooter` / `evenHeader` / `evenFooter`.**
  Before, only the default band was read and the first/even ones were lost.
  Consumer action: none to keep working; a document read and written back now
  keeps its different first page. If you compared `page` keys exactly, expect
  the new ones.
- **`read()` of a SECTIONPAGES field now returns `{sectionpages}`** (it was
  `{pages}`). Consumer action: none; in a one-section document both show the
  same number, and writing `{sectionpages}` back writes SECTIONPAGES again.
- **A header or footer whose text already contained one of the new tokens
  literally** (say `{date}`) now writes a live field there. Consumer action:
  only if you meant the braces literally; write `{Date}` or another non-token
  spelling.

### Fixed

- A field that is not a token, in a one-line header or footer from another
  producer (a STYLEREF, say), lost its cached result on read; it now keeps it as
  text, both as a complex field and as a `w:fldSimple`.

### Not covered (divergences from PHP 0.16.0)

- **`templateFirstPageOnly` is not applicable here.** This port does not write
  from a template at all: `to_bytes()` / `write()` take no `template` or
  `templateParts` option (PHP 0.13.0, last-word#5, unported), so there is no
  template letterhead for the option to place, and no option to add. Conformance
  rows 0054-0060 are reported as skips naming this reason.
- **`{blocks}` headers and footers with content are still not in this port**
  (PHP 0.14.0, last-word#6). A variant is a one-line band or the empty
  `{"blocks": []}`; **validation refuses a variant whose `blocks` has content**
  (a Python-only message: "... is not supported by this port yet ..."), rather
  than writing a blank or nothing where the document asked for text. It also
  refuses a non-list `blocks` and a variant mixing `blocks` with slot keys,
  with PHP's messages. `page.header` / `page.footer` are validated exactly as
  in 0.8.0, so nothing that validated before stops validating. Consumer action
  if you hit the refusal: write the variant as a one-line band. Conformance rows
  0061, 0064, 0065 and 0069 (each uses a `{blocks}` band with content) are
  reported as skips naming this reason; 0063 and 0066 (the empty one) pass.
- **"Footnotes stay refused in every band"** holds trivially: one-line bands
  hold no runs, so there is no footnote to refuse.
- `read()` of a variant part that one line cannot hold reads its first paragraph
  as a one-line band (as `header` / `footer` always have here); PHP returns the
  `{blocks}` form.

### Notes

- `fancy-conformance` is pinned at `0.41.0` (`PINNED_SUITE_VERSION` and the CI
  checkout ref). `last-word/docx-constructs`: 68 pass, 11 are the skips above,
  none fail; the harness now takes a row's whole input `{doc, template?,
  options?}` (refusing a row that carries a template or options rather than
  writing it without them), and implements `bandParts`, `bandFields` and
  `coreProps`. A ledger turns exactly those 11 failures into named skips and
  fails if any of them starts passing. `doc-model/shared` 0001 (`meta`) passes;
  0002 still fails on `page.background` / `page.border` alone (now asserted:
  the four band variants it lists are all in this schema), and 0003 as before.

## [0.8.0] - 2026-11-01

Mirrors `particle-academy/last-word` 0.15.0 (4172ed5).

**What you must do: nothing, unless you want footnotes or the header/footer
distances.** No existing document writes or reads differently: a document
without a footnote is byte-identical, and `read()` output is unchanged for every
file that has no footnotes and default header/footer distances. Release order:
**`fancy-conformance` 0.40.0 first** (this package's tests are pinned to it
exactly; nothing at runtime depends on it).

### Added

- **Footnotes** (MOIC, 2026-11-01). A footnote is a RUN placed where the mark
  goes: `{"text": "", "footnote": {"blocks": [...]}}`, its blocks the body's
  vocabulary less `chart` and `pageBreak`. Word numbers the marks in document
  order; the model carries no number. Allowed in headings, paragraphs, list
  items, table cells and quotes; refused inside another footnote (Word has no
  such thing). `validate_and_repair` sets a missing `text` to `""`, moves text
  typed on the mark into a run before it, wraps a string or a bare list of
  blocks, and drops a misplaced footnote with a note.
  - `to_bytes` writes `word/footnotes.xml` with the separator (`w:id` -1) and
    continuation separator (0) Word requires, `w:footnotePr` naming them in
    `settings.xml`, a `FootnoteReference`-styled `w:footnoteReference` run, the
    relationship and content type, the `FootnoteText` / `FootnoteReference`
    styles (only when a footnote exists), and `word/_rels/footnotes.xml.rels`
    for a footnote's links and images. Every part is byte-identical to PHP's
    for the same document (`tests/test_footnotes.py` holds the two writers to
    it).
  - `read()` returns the same run for a `.docx` footnote from any producer: any
    ids, Word's separators and continuation notices skipped, the space after a
    footnote's own number stripped, a run holding text and a reference split in
    two. A reference whose footnote is missing reads as nothing. A footnotes part
    declaring a DOCTYPE is not read.
  - Agent guide: one idiom and example (the guide's bytes and hash changed; the
    PHP and Node packages carry the same bytes).
- **Header and footer distances: `page.margins.header` / `page.margins.footer`**,
  points from the page edge to the header and to the footer (`w:pgMar` `header` /
  `footer`; 36 by default). Written and read symmetrically. 0 or more: validation
  refuses a negative, and the writer writes an unvalidated one as 0.
- **`Schema.page_margins(doc)`**: all four margins and both distances, defaults
  filled in, as floats, for a paged viewer. `Schema.PAGE_MARGIN_DEFAULT` (72)
  and `Schema.PAGE_BAND_DISTANCE_DEFAULT` (36) name the defaults, and
  `Schema.FOOTNOTE_REFUSED_TYPES` what a footnote cannot hold. (PHP:
  `Schema::pageMargins()`.)
- `json_schema()` gains `$defs.footnote` and `$defs.pageMargins`; `page.margins`
  now references `pageMargins` instead of `boxSides`, which is unchanged and
  still used by cell padding.

### Notes

- **The margin rule is unchanged, and now documented.** `read()` omits any margin
  equal to its default (72pt a side, now also 36pt a distance) and omits `page`
  when nothing differs, so "no bottom margin" in a read document means one inch,
  not none. Emitting every side would have changed the read output of every
  existing document and fixture. **Consumer action for a viewer:** resolve with
  `Schema.page_margins()` (or the same defaults in your language) instead of
  treating an absent margin as zero.
- **Not covered yet:** the `.doc`, `.odt` and `.rtf` readers still skip footnotes
  (as they always have; this release did not change them). Markdown, HTML,
  plain-text and portable export do not carry footnotes: the mark vanishes there
  and the footnote's text is not exported. (This port has only the markdown
  export of those four, and it behaves exactly so.)
- **Where PHP refuses a footnote in a header or footer, there is nothing to
  refuse here.** PHP 0.14.0 added `{blocks}` headers and footers, which hold
  runs; this port's header and footer are still the one-line `{left, center,
  right}` bands, which hold none. The rule arrives with the `{blocks}` band.
- `fancy-conformance` is pinned at `0.40.0` (`PINNED_SUITE_VERSION` and the CI
  checkout ref): `last-word/docx-constructs` rows 0045-0053 pin the footnote and
  page-geometry contract for all three engines, through the new `footnotesPart`
  extractor, and `doc-model/shared` 0006 records `footnote` as a last-word-only
  run property. This package now runs the last-word half of `doc-model/shared`
  as PHP does: 18 of 20 rows pass, and the two that do not (0002, 0003:
  `page.background` / `page.border`, PHP 0.12.0) are listed as known gaps in a
  ledger that fails if either starts passing.

## [0.7.0] - 2026-10-27

Mirrors `particle-academy/last-word` ea82312.

### Added

- **Word `.dotx` and LibreOffice `.ott` templates.** `read()` reads them exactly
  as their `.docx` / `.odt` twins and adds `"sourceKind": "template"` as the
  last key. Document reads are unchanged and carry no `sourceKind` key.
- **`convert_template(bytes_or_path, to=None)`** and the `last-word` script
  (`python -m last_word` too): `template:convert <in> <out>
  [--to=document|template] [--force]` turns a template into its document twin
  and back. Only the declaration is rewritten: the main part's content-type
  value (OOXML), or the `mimetype` entry plus the manifest root's `media-type`
  (ODF 1.3 Part 2 section 3.3 requires them to agree). Every other member is
  copied as its original zip record; `mimetype` stays first and stored. The
  whole output archive is byte-identical to PHP's.
- `ArchiveRefused` and `OfficeTemplateRefused`, each with a constant `reason`,
  exported from `last_word`.

### Changed

- **A macro-enabled template (`.dotm`) is now refused** with
  `OfficeTemplateRefused("macro_enabled")`; it used to be read as a document
  with its VBA silently ignored. So is a `.dotx` carrying a `vbaProject.bin`.
  A `.docm` still reads as before but is never converted.
- A package declaring a template of another family (a PowerPoint or Excel
  template type, an ODF `presentation-template`, a `text-template` whose body is
  a spreadsheet) is refused with `family_mismatch`.

### Security

- **`.docx` and `.odt` archives are now validated before they are read**, with
  the bounds and reason codes the PHP and Node engines have had since 0.10.1:
  64 MiB per part, 256 MiB expanded, 16,384 members, 1000:1 expansion, safe
  member names, no duplicates, consistent local/central headers, CRC and size
  checked, inflation bounded by the declared size. Before this the `.docx`
  reader opened anything `zipfile` would and inflated every part with no bound,
  so a small upload could expand to gigabytes. Refusals raise `ArchiveRefused`,
  a `RuntimeError` subclass, so code catching `RuntimeError` for a damaged file
  keeps working; only the MESSAGE changed (`"Not a readable DOCX (zip) archive."`,
  `"Could not open the ODT archive."` and `"ODT part ... is too large to read."`
  are now `"Source archive refused: <reason>"`). Branch on `.reason`. Zip64,
  encrypted, and "version needed > 2.0" archives are refused as
  `archive_unsupported`, as they already were by PHP and Node.

## [0.6.0] - 2026-10-20

A minor release. Pre-1.0, breaking changes may land in a minor (see above); this
one has none.

### Added

- **A native `chart` block** (last-word#4), the same as `particle-academy/last-word`
  0.10.0 and `@particle-academy/last-word` 0.10.0. Bar (vertical columns or
  horizontal bars), line and pie charts are written as real Word charts: a
  `word/charts/chartN.xml` part inline in the text, with an embedded workbook so
  Word's "Edit Data" opens the numbers. The block takes an Apache ECharts
  `option`, the same field dark-slide's chart element takes, so one prompt
  teaches charts in both formats:
  `{"type": "chart", "option": {"xAxis": {"type": "category", "data": ["Q1", "Q2"]}, "yAxis": {"type": "value", "name": "USD (k)"}, "series": [{"type": "bar", "name": "Revenue", "data": [120, 135]}]}, "numberFormat": "#,##0"}`.
  A category `yAxis` gives horizontal bars; a series `stack` stacks bars;
  `label.show` draws data labels; `itemStyle.color` and `option.color` colour a
  series, a slice or one highlighted point; `title`, `legend` and each axis
  `name` are honoured. Sized by `widthPx` / `heightPx`, or `width` as a
  percentage of the text column, or the full column at 0.6 of its width as
  tall. `numberFormat` is an Excel number format; `alt` the alternative text.
  New TypedDict `ChartBlock`; the model lives in `last_word.helpers.chart`.
- **The reader reads charts back** into the same block, in a canonical form
  (colours on each series, omitted when they are the default palette's;
  stacking as `stack: "total"`; the legend as `{"show": true}`; a percentage
  width as the `widthPx` / `heightPx` it resolved to). A chart it cannot map is
  skipped, never a failed read.
- **Agents learn it from the package**: `validate()`, `validate_and_repair()`
  (the `{chartType, categories, series: [{name, values, color}]}` shorthand and
  `series[].values`), `json_schema()`, `guide()` (the guide's hash moves in all
  three engines) and `to_markdown()` (a chart renders as its data table) all
  know the block. Messages and paths are PHP's verbatim.
- Not supported, and a validation error: scatter, area and combination charts.

**Nothing to do**: a document without a chart writes the same bytes as before.
`tests/test_parity_php.py` holds every chart part, the embedded workbook's
included, byte-identical to the PHP writer.

## [0.5.0] - 2026-10-19

### Added

- **An agent guide ships with the package: `agent-guide/professional-documents.md`, and
  `last_word.guide()` returns it.** What makes a document professional and the schema
  idioms that produce it, distilled from rubric-judged agent builds in the
  Fancy document lab: every rule in it moved a measured score. Give it to a
  model together with the JSON schema; it works with any agent loop. The same
  bytes ship in the PHP, Node and Python packages (a test in each pins the
  hash). **Nothing to do**; nothing else changed.

## [0.4.0] - 2026-10-19

### Added

- **Running headers and footers with live page numbers**: `page.header` and
  `page.footer`, each one line with `left`, `center` and `right` slots (plus
  optional `size` and `color`); `{page}` and `{pages}` become live PAGE and
  NUMPAGES fields. The reader reads them back. **Nothing to do**: a document
  without them is byte-identical. Same as `particle-academy/last-word` 0.8.0 and
  `@particle-academy/last-word` 0.8.0; byte parity with PHP is the new `bands`
  entry in `EXTRA_DOCS`.

## [0.3.0] - 2026-09-14

### Added

- **`diff()`, `reduce()`, `op_schema()` and `equivalent()`: a document's
  versions stored as ops** (last-word#2), ported from PHP
  `particle-academy/last-word` 0.6.3, which is the reference (its 0.6.0 design
  with the 0.6.1, 0.6.2 and 0.6.3 fixes). The same algorithm, so the same two
  documents give the same ops in the same order in the PHP, Node and Python
  engines, and an op history written by one replays in the others. A version
  history cannot keep a .docx per edit, hashing the bytes cannot keep a one-word
  edit small (it is a zip), and diffing `to_markdown()` output would lose run
  formatting, tables and page breaks on restore. The diff is over Last Word's
  own model.
  - `reduce(a, diff(a, b))` equals `b`, key order aside. The ops are verified by
    replaying them; ops that do not reproduce `b` become one `doc.replace`.
  - Every list is aligned by content: the top-level blocks, a quote's blocks, a
    list's items and their children, a table's rows, a row's cells and a cell's
    blocks. Rewording one paragraph is one `blocks.replace` at its own path, even
    inside a table cell; moving one is one `blocks.move`. A container whose own
    properties changed is replaced whole.
  - Documents that write the same file diff to `[]`, so a save without a change
    records nothing, even where the reader normalises (merged runs, a header
    row's bold, a dropped empty paragraph).
  - Blocks have no ids, so ops address a list by JSON Pointer and an item by
    index: `blocks.*`, `items.*`, `rows.*` and `cells.*`, each with
    `insert`/`remove`/`move`/`replace`, plus `doc.set` and `doc.replace`.
  - `reduce()` skips an op whose position is not an int or a digit string
    (`True` and `2.0` included), whose `op` or `path` is not a string, whose
    `doc.set` `key` is not a non-empty string, or whose path names a non-empty
    list by a key (`/blocks/blocks`). It never modifies its input, and the
    result shares nothing with it.
  - Equality is PHP's, not Python's: `1` and `1.0` differ, `True` and `1` differ,
    `[]` and `{}` are the same, key order is ignored and list order is not. A
    value JSON cannot hold (NaN, an infinity, a lone surrogate, more than 4096
    nested arrays) raises `ValueError`, as PHP throws `JsonException`.
  - `doc.set` keys are always strings, a numeric key such as `"5"` included
    (PHP 0.6.3), and `op_schema()`'s `doc.set` `key` has `minLength: 1`.

  **What you must do:** nothing. This only adds functions.

- **`DocDiff`, `DocReducer` and `DocOpSchema`**, exported beside the other
  building blocks, named as in PHP and Node.

`tests/test_doc_ops_parity_php.py` runs the PHP package's `Agent::diff`,
`Agent::reduce`, `Agent::equivalent`, `DocDiff::same` and `DocDiff::hunks` on
every case in one batch and requires the same answer, op for op, key for key and
int for float, and the same replayed document: each edit PHP's own suite pins,
both ways; seeded random edits at every depth; one entry moved in each kind of
list; raw alignments, where ties decide the hunks; the alignment limit; reducer
edge cases no diff emits; and PHP's JSON depth limit. The op schema is compared
byte for byte. Unlike the Node port, there is no divergence to list: Python
values carry the int/float distinction and the key order that PHP's do.

One PHP behaviour is matched and reported rather than fixed here: a valid
document with an explicit `null` top-level property (`"page": null`) diffs to
one `doc.replace` whenever anything else changed, because `diff()` treats the
null as absent and the replay check does not.

## [0.2.0]

### Added

- **`read()` reads legacy Word `.doc` (Word 97-2003), `.odt` and `.rtf`, not
  just `.docx`** (last-word#1), matching the PHP and Node engines. The format is
  decided from the bytes, never a file name, and all four return the same
  document shape. The compound-file (MS-CFB) and Word binary (MS-DOC) readers
  are this package's own code; there is still no dependency.

  - `.doc`: paragraph text from every piece (8-bit and UTF-16), headings by
    built-in style id, direct bold / italic / underline / strike, `HYPERLINK`
    fields (other fields keep their result), nested bulleted and numbered
    lists, tables with header rows, page breaks. Not read: style-inherited
    formatting, fonts / sizes / colours, images, text boxes, headers / footers
    / footnotes / comments, merged cells, the title.
  - `.odt`: headings, paragraphs, bold / italic / underline / strike from
    automatic styles, links, nested lists, tables with header rows and merged
    cells, `text:s` / `text:tab` / `text:line-break`, page breaks, the title.
  - `.rtf`: a group-scoped tokenizer; headings by style name or outline level,
    direct formatting with style formatting subtracted, links, lists from the
    list table, tables (header rows where `\trhdr` marks them), `\uN` with
    `\ucN` skipping and surrogate pairs, `\'hh` in the `\ansicpg` code page
    (874 and 1250-1258 decoded; 932/936/949/950 double-byte characters become
    one U+FFFD each, as in the other two engines, although Python's codecs
    could decode them).

  One document written by last-word and converted by LibreOffice reads back
  from `.doc` and `.odt` IDENTICAL to the `.docx`, and from `.rtf` identical
  except the header-row flag that file does not carry. `test_legacy_formats.py`
  asserts it against `report.read.json`, the same committed answer the PHP and
  Node suites assert, compared as JSON text.

- **`UnsupportedFormatException`** (a `ValueError`), with a `format` naming what
  the bytes are: `doc` (Word 6/95 or encrypted), `xls` / `ppt` / `msg` / `cfb`,
  `xlsx` / `pptx` / `ods` / `odp`, or `unknown`. A damaged file in a supported
  format raises `RuntimeError`. `DocReader`, `OdtReader` and `RtfReader` are
  exported beside `DocxReader`.

- **A rich-layout surface, so a business one-pager is expressible.** The model
  was far narrower than the XML this engine already emitted: font size, font
  family, small caps, letter spacing, per-cell shading, borders, padding,
  vertical alignment and both merge directions were produced from hardcoded
  blocks or from `styles.xml` and were **unreachable from the model**. An agent
  could emit `size`, `colSpan` or `shading`, the validator returned no errors,
  and every one of them was silently dropped.

  | where | new keys |
  |---|---|
  | run | `size` (points, half-points exact) · `font` · `smallCaps` · `letterSpacing` (points, may be negative) |
  | paragraph, **heading** and list item | `spaceBefore` · `spaceAfter` · `lineHeight` · `indentLeft` · `indentRight` · `keepNext` · `shading` · `borders` · `align` (on headings too) |
  | table | `widths` (relative column weights) · `width` (% of the text column) · `align` · `borders` (incl. `insideH` / `insideV`) · `cellPadding` |
  | cell | `shading` · `borders` · `padding` · `valign` · `colSpan` · `rowSpan` |
  | document | `page` (`size`, `orientation`, `margins`) · `defaultFont` · `defaultSize` |

  Every key is validated, every key round-trips through the reader, and every
  key appears in `jsonSchema()` so an agent registering the tool is told it
  exists.

- **A heading is now a paragraph.** It takes the same properties, so a section
  label that needs spacing or alignment no longer has to be a bold paragraph
  impersonating a heading — and therefore appearing in no navigation pane and
  no table of contents.

- **Both merge directions**, written HTML-style: a `rowSpan` cell appears ONCE
  and the rows it covers list only their own remaining cells. The writer
  synthesises the `w:vMerge` continuations OOXML requires and the reader folds
  them back, so the model that comes out is the model that went in.

- **The table grid is computed from the section.** All three engines carried
  `9360` twips as a literal, so a document that narrowed its margins got a
  table that no longer matched its own page — too narrow, and silently so.

- **`last-word/docx-constructs` in `fancy-conformance`** — 44 shared rows
  pinning which construct emits which XML, in which order, and what the reader
  gives back. The rows are not transcribed into this repo: all three engines
  assert the same file, so a mapping that drifts in one fails there rather than
  quietly becoming that engine's behaviour.

### Changed

- **Bytes that are not a document raise `UnsupportedFormatException`**, and a
  zip with no document part in it is refused at the door with format `unknown`
  rather than failing inside the docx reader as "not a DOCX" (`RuntimeError`).
  Non-zip bytes raised a plain `ValueError` before and raise a `ValueError`
  subclass now, so an `except ValueError` still catches them. Only code that
  caught `RuntimeError` for a zip with no document in it needs to change.

- **Table properties are now written inline, not taken from a named style.**
  A named table style cannot vary per table instance, so per-table borders
  forced this. Also reconciled with it: header cells are one grey in all three
  engines, and header bold is one mechanism.

- **Document defaults name an East Asian font.** Without it Word picks its own
  face for CJK runs, which is exactly the text a mixed-script document
  contains.

  **What you must do: nothing.** No existing key changed meaning, nothing was
  removed and nothing was renamed. A document written before this release
  produces the same page. The visible differences are confined to tables, are
  small, and are listed above so a pixel comparison against an old build is not
  a surprise.

### Fixed

- **`version()` returns the PACKAGE version, not the schema's.** It returned `Schema.VERSION` — the version of the document MODEL, which moves when the shape of a `Doc` changes rather than when the package ships — so the two could only agree by coincidence. The PHP twin had already drifted apart on exactly this (reporting 0.2.0 from a 0.4.x release). `Schema.VERSION` still exists and still means what it says. `__version__` now reads the installed distribution metadata.

- **Adjacent tables no longer merge into one in Word.** OOXML merges two
  `<w:tbl>` elements that touch, imposing the first table's column grid on the
  second. A stat band followed by a callout became a single two-row table.
- **A run's properties can no longer be lost to run-merging.** Adjacent runs
  are merged when their formatting matches, and the comparison listed only the
  properties that existed when it was written — so two differently-sized runs
  merged into one and took the first one's size.

- **The private `fancy-conformance` loader is gone.** This repository carried
  its own copy of the fixture loader; the fixture package now ships a Python
  one and asks each consumer to drop its copy the next time it is touched,
  because two of the four copies that existed read a case's `skip` as a scalar
  rather than a map keyed by language — so a row skipped for PHP skipped on
  Python too, and the log still read green. `fancy-conformance` is a test-only
  dependency, resolved from the sibling checkout in the envelope; it is not on
  PyPI.

### Security

- **Legacy readers treat an upload as hostile.** Compound-file offsets are
  bounds-checked; sector chains, the DIFAT chain and the directory tree are
  followed at most once per node; a stream over 256 MB, or an allocation table
  naming more sectors than the file holds, is refused; the Word piece table
  must run forwards; an ODT part carrying a DOCTYPE is refused; only the three
  ODT parts read are decompressed, each refused past 64 MB and read as a
  bounded stream; element nesting past 257 is refused, as libxml refuses it;
  repeated rows and columns are capped at 1,000 per repeat and 100,000 cells
  in total; RTF nesting is capped at 10,000 on an explicit stack and `\bin`
  data is skipped by its length. Each guard has a test on a hand-built file
  (`tests/legacy_files.py`).

### Notes

- **A `header: true` row is not a round-trip fixpoint, and now says so.** The
  writer bolds the row's runs and the reader honestly reports the bold it
  finds, so the model that comes out is not the model that went in. The
  alternatives were to stop bolding header rows (changing every existing
  consumer's output) or to have the reader strip bold from header rows
  (discarding bold an author really asked for). Pinned as case `0042` rather
  than left as a surprise.

- **Release order: `fancy-conformance` first.** The shared table is version
  `0.7.0`, which is not on a registry yet, so this package's dev dependency
  cannot resolve and its lockfile cannot be regenerated until that release
  lands. Nothing about the runtime surface depends on it — only the test that
  asserts the shared rows.

- **What DOCX cannot do, so nobody chases it:** table corners are always
  square (there is no border radius in WordprocessingML), a background cannot
  bleed past the page margin without an anchored drawing, and naming a font is
  not shipping one — a reader without it substitutes. None of the three is
  worked around here; a layout that needs them needs a different format.

## [0.1.0]

### Added

- First release: the Python mirror of PHP `particle-academy/last-word` and Node
  `@particle-academy/last-word`. Same JSON document model, same `.docx` on
  disk — a file written by any of the three opens in the other two.
- **Agent surface** as module-level functions: `validate`,
  `validate_and_repair`, `to_bytes`, `write`, `read`, `from_bytes`,
  `to_markdown`, `from_markdown`, `describe`, `json_schema`, `version`.
  Reachable as `last_word.to_bytes(doc)` or `last_word.agent.to_bytes(doc)`.
  `write()` is **synchronous** — Node's is async only because browsers have no
  synchronous filesystem, and that constraint does not exist here.
- **DOCX writer** producing the minimal viable OOXML part set in a fixed order,
  with the title in `docProps/core.xml` (`dc:title`) and code/quote metadata in
  `lastword:code[:{lang}]` / `lastword:quote` content-control tags — the
  cross-language slots both mirrors already use.
- **DOCX reader** that round-trips this writer's own output and tolerates
  Word-authored files: `outlineLvl` headings, `Heading9` clamped to 6, named
  `w:highlight` colours, hyperlinks through the rels part, `numPr` lists with
  `ilvl` nesting, tables, images, page breaks. Unknown constructs degrade to
  paragraphs; it does not throw on strange XML. Pre-0.2.0 legacy slots (a
  `Title`-styled paragraph, a `LastWordCode_{lang}` bookmark) still read.
- **Markdown bridges** (`to_markdown` / `from_markdown`), hand-rolled over the
  same GFM subset as the peers, including the `<!-- pagebreak -->` convention.
- **Validator + Repairer** returning the peers' `{path, message}` error list
  verbatim. The repairer never mutates the document it is given — Python dicts
  are references where PHP arrays are values, so this needed saying and pinning.
- **`TypedDict` definitions** in `last_word.schema.types` for editor and
  type-checker support. The runtime model stays plain `dict`s on purpose: the
  Validator is the gate, and a dataclass would reject exactly the loose agent
  JSON `validate_and_repair()` exists to fix.
- **Cross-runtime parity suite.** `tests/test_parity_php.py` drives the PHP
  writer as a subprocess and asserts **byte-identical OOXML parts** for every
  fixture — the shared table ported from the Node suite, plus this port's own
  additions for adjacent tables, ragged rows, per-list numbering, relationship
  allocation, XML escaping, hard breaks, alignment, the four image-extent paths
  and astral-plane text. `tests/test_cross_read.py` reads a frozen `.docx`
  written by the Node engine. A missing PHP interpreter fails under `CI` rather
  than skipping.
- **Deterministic output**: no timestamps in any XML part, fixed part order, a
  fixed 1980-01-01 zip date and a pinned `create_system`, so the same document
  yields the same bytes on any platform.
- Zero runtime dependencies, permanently — `zipfile` and
  `xml.etree.ElementTree` only.

### Security

- The reader **refuses a DOCTYPE before parsing** any part. A `.docx` never
  legitimately contains one, and entity expansion on untrusted input is a real
  hazard (billion laughs, external entity reads); the construct is rejected
  outright rather than trusted to a parser flag.
- The reader's inline and descendant walks are iterative, and its block walk
  carries a depth cap, so deeply nested hostile XML degrades instead of raising
  `RecursionError`. Python's frame limit is reached long before either peer's
  stack would be, so this is a Python-specific guard with no counterpart there.

[Unreleased]: https://github.com/Particle-Academy/last-word-py/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/Particle-Academy/last-word-py/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/Particle-Academy/last-word-py/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/Particle-Academy/last-word-py/releases/tag/v0.1.0
