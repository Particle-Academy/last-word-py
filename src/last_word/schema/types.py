"""TypedDicts for the document model -- **editor hints only**.

The runtime model is plain `dict`s, and that is a deliberate, load-bearing
decision rather than an omission. Both peers take loose agent JSON and the
**Validator** is the gate; a dataclass would move the gate into a constructor
and reject exactly the near-miss emissions `validate_and_repair()` exists to
fix. Nothing in this package constructs, isinstance-checks or coerces to these
types -- they are here so a type checker and an IDE can help you while you write
a document literal.

`total=False` wherever the peer field is optional.
"""

from __future__ import annotations

from typing import Any, Literal, NotRequired, TypedDict

Alignment = Literal["left", "center", "right", "justify"]


class RevisionEntry(TypedDict):
    """One tracked change. Runs with the same `id` are one change; `name` ties a move's
    two ends; `from` (a format change) is the formatting before it."""

    id: str
    author: str
    date: NotRequired[str]
    name: NotRequired[str]


#: `insert`, `delete`, `moveFrom`, `moveTo` and `format` on a run; `insert`, `delete` and
#: `format` on a paragraph or heading; `insert` and `delete` on a list item. A `format`
#: entry also holds `from`, which is a Python keyword and so not a field above.
Revision = dict[str, RevisionEntry]


class Run(TypedDict, total=False):
    """An inline span. Only `text` is required."""

    text: str
    bold: bool
    italic: bool
    underline: bool
    strike: bool
    code: bool
    link: str
    bookmark: str
    field: str
    color: str
    highlight: str
    footnote: Footnote
    #: Ids of the document's `comments` this run is in the range of.
    comments: list[str]
    revision: Revision


class Footnote(TypedDict):
    """A footnote's content, carried by a run whose `text` is "": Word numbers the mark."""

    blocks: list[Block]


class ListItem(TypedDict, total=False):
    runs: list[Run]
    children: list[ListItem]
    revision: Revision


class TableCell(TypedDict, total=False):
    blocks: list[Block]


class TableRow(TypedDict, total=False):
    header: bool
    cells: list[TableCell]


class HeadingBlock(TypedDict, total=False):
    type: Literal["heading"]
    level: int
    runs: list[Run]
    revision: Revision


class ParagraphBlock(TypedDict, total=False):
    type: Literal["paragraph"]
    runs: list[Run]
    align: Alignment
    revision: Revision


class ListBlock(TypedDict, total=False):
    type: Literal["list"]
    ordered: bool
    items: list[ListItem]


class TableBlock(TypedDict, total=False):
    type: Literal["table"]
    rows: list[TableRow]


class CodeBlock(TypedDict, total=False):
    type: Literal["code"]
    language: str
    text: str


class QuoteBlock(TypedDict, total=False):
    type: Literal["quote"]
    blocks: list[Block]


class ImageBlock(TypedDict, total=False):
    type: Literal["image"]
    src: str
    widthPx: float
    heightPx: float
    alt: str


class ChartBlock(TypedDict, total=False):
    """A native Word chart drawn from an Apache ECharts option (dark-slide's `option`)."""

    type: Literal["chart"]
    option: dict[str, Any]
    widthPx: float
    heightPx: float
    #: Width as a percentage of the text column, when widthPx is absent.
    width: float
    #: An Excel number format: "#,##0", "0.0%".
    numberFormat: str
    alt: str


class Columns(TypedDict, total=False):
    """A page's text columns, in points. Only `count` is required."""

    count: int
    space: float
    separator: bool
    widths: list[float]
    spaces: list[float]


class PageBreakBlock(TypedDict, total=False):
    type: Literal["pageBreak"]
    page: dict[str, Any]


class TocBlock(TypedDict, total=False):
    type: Literal["toc"]
    levels: int


class ColumnBreakBlock(TypedDict):
    type: Literal["columnBreak"]


class AnchorAxis(TypedDict, total=False):
    """Measured from `relativeTo`'s top-left corner: `offset` in points, or `align`, never both."""

    relativeTo: str
    offset: float
    align: str


class Anchor(TypedDict, total=False):
    """Where a floating drawing sits and how text flows round it."""

    horizontal: AnchorAxis
    vertical: AnchorAxis
    wrap: Literal["square", "tight", "through", "topAndBottom", "behind", "inFront"]
    allowOverlap: bool


class ShapeBlock(TypedDict):
    """A shape, or a text box when it has `blocks`. The geometries are in `json_schema()`."""

    type: Literal["shape"]
    widthPx: float
    heightPx: float
    geometry: NotRequired[str]
    fill: NotRequired[str]
    outline: NotRequired[dict[str, Any]]
    flipH: NotRequired[bool]
    flipV: NotRequired[bool]
    anchor: NotRequired[Anchor]
    verticalAlign: NotRequired[Literal["top", "middle", "bottom"]]
    alt: NotRequired[str]
    blocks: NotRequired[list["Block"]]


class HrBlock(TypedDict, total=False):
    type: Literal["hr"]


Block = (
    HeadingBlock
    | ParagraphBlock
    | ListBlock
    | TableBlock
    | CodeBlock
    | QuoteBlock
    | ImageBlock
    | ChartBlock
    | PageBreakBlock
    | HrBlock
    | TocBlock
    | ColumnBreakBlock
    | ShapeBlock
)


class Meta(TypedDict, total=False):
    """Document properties beyond the title. `author` is docProps/core.xml
    dc:creator; the title is the top-level `title` (there is no `meta.title`)."""

    author: str


class Comment(TypedDict):
    """A review comment. A reply names its thread's first comment and no run names it."""

    id: str
    author: str
    initials: NotRequired[str]
    date: NotRequired[str]
    text: str
    replyTo: NotRequired[str]
    done: NotRequired[bool]


class UnrepresentedNote(TypedDict):
    """What `read()` found in a file and could not represent: locations and counts
    only, never document text. Here, `{"where": "/page", "kind":
    "layout-not-preserved", "count": n}`: the section breaks flattened into one page
    setup."""

    where: str
    kind: str
    count: int


class TrackedChanges(TypedDict):
    """How many tracked changes `read()` found in a .docx, by kind. A move counts once."""

    present: bool
    insertions: int
    deletions: int
    moves: int
    formatChanges: int


class Doc(TypedDict, total=False):
    """`{title?, meta?, page?, blocks}` -- the whole document model. `page`
    (size, margins, the six bands) is left untyped here; see `json_schema()`.
    `unrepresented` and `trackedChanges` are set by `read()` only and ignored on write."""

    title: str
    meta: Meta
    #: The document's own sizes and spacing, by kind of text; see `last_word.styles()`.
    styles: dict[str, dict[str, float]]
    blocks: list[Block]
    comments: list[Comment]
    unrepresented: list[UnrepresentedNote]
    trackedChanges: TrackedChanges


class ValidationError(TypedDict):
    path: str
    message: str
    #: Stable, and only on the newer refusals (`columns_too_wide`, ...).
    code: NotRequired[str]


class RepairResult(TypedDict):
    ok: bool
    schema: dict[str, Any]
    errors: list[ValidationError]


class WriteResult(TypedDict):
    path: str
    bytes: int
    blocks: int


__all__ = [
    "Alignment",
    "Anchor",
    "AnchorAxis",
    "Block",
    "ChartBlock",
    "CodeBlock",
    "ColumnBreakBlock",
    "Columns",
    "Comment",
    "Doc",
    "HeadingBlock",
    "HrBlock",
    "ImageBlock",
    "ListBlock",
    "ListItem",
    "Meta",
    "PageBreakBlock",
    "ParagraphBlock",
    "QuoteBlock",
    "RepairResult",
    "Run",
    "ShapeBlock",
    "TableBlock",
    "TableCell",
    "TableRow",
    "TocBlock",
    "ValidationError",
    "WriteResult",
]
