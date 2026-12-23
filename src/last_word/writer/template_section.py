"""A template's SECTION: its running header and footer parts, with their own relationships
and media, and its page size and margins -- the letterhead. Mirrors PHP
`Writer/TemplateSection.php`.

Taken from the template's body-level `w:sectPr` and nothing else. The body is never read
for content: a letterhead often arrives as a plain `.docx` with a sample letter in it.

Header and footer XML and their media are copied byte for byte. What is renamed is
everything a collision could happen in: parts become `word/header{n}.xml`, media
`word/media/template{n}.{ext}`, and the document's relationship ids `rIdTplHeader{n}`. A
part's OWN relationship ids are scoped to its `.rels`, so they are kept; only that `.rels`
is regenerated, because its targets point at the renamed media.

This is a customer upload, so it is read as hostile, and anything it cannot carry safely is
REFUSED with `TemplateException` rather than dropped: dropping a relationship would leave
its part pointing at an id that no longer exists, which Word reports as an unreadable
document. Refused: a DOCTYPE or malformed XML; a part or media over the limits; an external
relationship that is not a web or mail link (Word would fetch a linked image every time the
document opens); an internal one that is not an image; an image that is not one of `MEDIA`
by both extension and leading bytes; a field that pulls content in; a URL-bearing VML
`src` / `href`; a relationship id the part's `.rels` does not declare. Nothing is fetched.

The same limits and `looks_like()` hold a `{blocks}` header's pictures.
"""

from __future__ import annotations

import re
from typing import Any, Iterator
from urllib.parse import unquote
from xml.etree import ElementTree as ET

from ..archive import part_xml
from ..archive.source_archive import SourceArchive
from ..exceptions import TemplateException
from ..helpers.php import php_trim
from ..helpers.xml import attr as xml_attr
from ..helpers.xml import declaration as xml_declaration

#: Largest header/footer XML part carried, or read as blocks. A letterhead's is a few KiB.
PART_LIMIT = 2097152

#: Largest single media file in a header or footer.
MEDIA_LIMIT = 16777216

#: Largest total of media across the headers and footers.
MEDIA_TOTAL_LIMIT = 33554432

#: Media extensions carried, and the content type each is declared with. No SVG: it is
#: scriptable and can reference URLs.
MEDIA = {
    "png": "image/png",
    "jpeg": "image/jpeg",
    "jpg": "image/jpeg",
    "gif": "image/gif",
    "bmp": "image/bmp",
    "tif": "image/tiff",
    "tiff": "image/tiff",
    "emf": "image/x-emf",
    "wmf": "image/x-wmf",
}

KINDS = ("header", "footer")

#: The number a part carried by `template_first_page_only` takes. It sits beside the
#: document's own bands of its kind, numbered by slot: 1 default, 2 first, 3 even.
FIRST_PAGE_ONLY_NUMBER = 4

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_REL_PREFIX = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"

#: Fields that pull content from outside the document when updated.
_FETCHING_FIELDS = re.compile(r"\b(?:INCLUDEPICTURE|INCLUDETEXT|LINK|DDE|DDEAUTO|IMPORT)\b", re.ASCII | re.IGNORECASE)
#: Characters in the longest of those names.
_LONGEST_FIELD = 14
_OUTSIDE = re.compile(r"(?:[a-z][a-z0-9+.\-]*:|//|\\)", re.ASCII | re.IGNORECASE)
_SCHEME = re.compile(r"[a-z][a-z0-9+.\-]*:", re.ASCII | re.IGNORECASE)
_WEB_OR_MAIL = re.compile(r"(?:https?://|mailto:)", re.ASCII | re.IGNORECASE)
_TWIPS = re.compile(r"-?[0-9]{1,6}\n?")
_DRAWING_ID = re.compile(r"[0-9]{1,9}\n?")

#: Twips: Word's largest page edge is 22in.
_MAX_TWIPS = 31680


class TemplateSection:
    """What a template's section carries. Build one with `read()`."""

    def __init__(self) -> None:
        #: kind -> (reference type, relationship id), one per type, in the template's order.
        self.references: dict[str, list[tuple[str, str]]] = {kind: [] for kind in KINDS}
        #: kind -> output path -> {"xml": bytes, "rels": str | None, "rid": str}.
        self.parts: dict[str, dict[str, dict[str, Any]]] = {}
        #: kind -> output path -> bytes.
        self.media: dict[str, dict[str, bytes]] = {}
        #: Page size and margins in twips, None when not asked for or not declared. A field
        #: is None when it was absent or out of range, and the writer's own value stands.
        self.page: dict[str, Any] | None = None
        #: `w:titlePg`, and `w:evenAndOddHeaders` in the template's settings.
        self.title_pg = False
        self.even_and_odd = False
        #: The largest `wp:docPr` id a carried part uses. The writer numbers its own above.
        self.max_drawing_id = 0
        #: Each kind's one carried part is the FIRST page's, and nothing else is carried.
        self.first_page_only = False

    @classmethod
    def read(cls, archive: SourceArchive, kinds: list[str], page: bool, first_page_only: bool) -> TemplateSection:
        """The section, taking the `kinds` asked for and the `page` geometry if asked."""
        document_xml = archive.read("word/document.xml")
        if document_xml is None:
            raise TemplateException("The template has no word/document.xml, so it has no section to take.")
        sect_pr = _body_sect_pr(checked(document_xml, "word/document.xml"))

        out = cls()
        out.first_page_only = first_page_only
        if sect_pr is None:
            sect_pr = ET.Element("none")
        elif page:
            out.page = _geometry(sect_pr)
        title_pg = _is_on(sect_pr.find(_W + "titlePg"))
        if kinds and sect_pr.tag != "none":
            doc_rels = _rels(archive, "word/_rels/document.xml.rels")
            carrier = _Carrier(archive, out)
            for kind in kinds:
                out._take(carrier, kind, sect_pr, title_pg, doc_rels)
        # Carried as first-page parts they need the switch whatever the template set, and
        # no even part is carried, so no even switch.
        out.title_pg = any(out.references.values()) if first_page_only else title_pg
        out.even_and_odd = False if first_page_only else _even_and_odd(archive)
        return out

    def _take(self, carrier: _Carrier, kind: str, sect_pr: ET.Element, title_pg: bool, doc_rels: dict[str, dict[str, Any]]) -> None:
        nodes = sect_pr.findall(f"{_W}{kind}Reference")
        if self.first_page_only:
            nodes = _first_page_reference(nodes, kind, title_pg)
        sources: dict[str, str] = {}
        for node in nodes:
            slot_type = _reference_type(node, kind)
            rel = doc_rels.get(_rel_id(node))
            if rel is None or rel["external"] or rel["type"] != kind:
                raise TemplateException(f"The template's {kind} reference does not name an internal {kind} part.")
            source = _resolve("word/", rel["target"])
            if source not in sources:
                n = FIRST_PAGE_ONLY_NUMBER if self.first_page_only else len(sources) + 1
                sources[source] = f"word/{kind}{n}.xml"
                part = carrier.part(source, kind)
                self.parts.setdefault(kind, {})[sources[source]] = {**part, "rid": f"rIdTpl{kind.capitalize()}{n}"}
            # One reference per type: Word keeps the first it meets.
            if self.first_page_only:
                slot_type = "first"
            if all(slot_type != existing for existing, _ in self.references[kind]):
                self.references[kind].append((slot_type, self.parts[kind][sources[source]]["rid"]))


def _reference_type(node: ET.Element, kind: str) -> str:
    slot_type = node.get(_W + "type", "")
    # PHP's `?:`: "0" is no type either.
    slot_type = "default" if slot_type in ("", "0") else slot_type
    if slot_type not in ("default", "first", "even"):
        raise TemplateException(f"The template's {kind} reference has an unknown type.")
    return slot_type


def _first_page_reference(nodes: list[ET.Element], kind: str, title_pg: bool) -> list[ET.Element]:
    """The one reference of a kind that becomes the document's first-page part: the
    template's own first-page part when it has one in force, which is what it shows on page
    one, and its default part otherwise. Its even part is never carried."""
    by_type: dict[str, ET.Element] = {}
    for node in nodes:
        by_type.setdefault(_reference_type(node, kind), node)
    chosen = by_type.get("first") if title_pg else None
    chosen = by_type.get("default") if chosen is None else chosen
    return [] if chosen is None else [chosen]


# ─── Parts ───────────────────────────────────────────────────────────────


class _Carrier:
    """Reads parts out of one template: names its media and holds them to the total."""

    def __init__(self, archive: SourceArchive, section: TemplateSection) -> None:
        self._archive = archive
        self._section = section
        self._names: dict[str, str] = {}
        self._total = 0

    def part(self, source: str, kind: str) -> dict[str, Any]:
        """One header or footer part, checked, with its regenerated `.rels`, and its media
        queued under their output names."""
        xml = self._archive.read(source)
        if xml is None:
            raise TemplateException(f"The template's {kind} part is missing from the package.")
        if len(xml) > PART_LIMIT:
            raise TemplateException(f"The template's {kind} part is larger than {PART_LIMIT} bytes.")
        root = checked(xml, kind)
        if root.tag != _W + ("hdr" if kind == "header" else "ftr"):
            raise TemplateException(f"The template's {kind} part is not a WordprocessingML {kind}.")
        _refuse_fetching_content(root, kind)
        used: set[str] = set()
        for el in root.iter():
            if _local(el.tag) == "docPr" and _DRAWING_ID.fullmatch(el.get("id", "")):
                self._section.max_drawing_id = max(self._section.max_drawing_id, int(el.get("id", "")))
            used.update(value for name, value in el.attrib.items() if _is_rel_attribute(name) and value != "")

        slash = source.rfind("/")
        rels = _rels(self._archive, f"{source[:slash + 1]}_rels/{source[slash + 1:]}.rels")
        if not used <= rels.keys():
            raise TemplateException(f"The template's {kind} part uses a relationship its package does not declare.")
        base = source[: slash + 1]  # "" for a part at the root of the package
        out = "".join(self._relationship(rid, rel, base, kind) for rid, rel in rels.items())
        wrapped = f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{out}</Relationships>'
        return {"xml": xml, "rels": xml_declaration() + wrapped if out else None}

    def _relationship(self, rid: str, rel: dict[str, Any], base: str, kind: str) -> str:
        start = f'<Relationship Id="{xml_attr(rid)}" Type="{_REL_PREFIX}'
        if rel["external"]:
            if rel["type"] != "hyperlink" or _WEB_OR_MAIL.match(rel["target"]) is None:
                raise TemplateException(
                    f"The template's {kind} links to something outside the document that is not a web or mail link; "
                    "a linked image would be fetched every time the document opens."
                )
            return f'{start}hyperlink" Target="{xml_attr(rel["target"])}" TargetMode="External"/>'
        if rel["type"] != "image":
            raise TemplateException(f"The template's {kind} embeds something other than an image, which is not carried.")
        source = _resolve(base, rel["target"])
        data = self._archive.read(source)
        if source not in self._names:
            name = source.rpartition("/")[2]
            ext = name.rpartition(".")[2].lower() if "." in name else ""
            if data is None:
                raise TemplateException(f"An image in the template's {kind} is missing from the package.")
            if ext not in MEDIA or not looks_like(ext, data):
                raise TemplateException(f"An image in the template's {kind} is not a PNG, JPEG, GIF, BMP, TIFF, EMF or WMF.")
            self._total += len(data)
            if len(data) > MEDIA_LIMIT or self._total > MEDIA_TOTAL_LIMIT:
                raise TemplateException("The images in the template's header and footer exceed the size limit.")
            self._names[source] = f"word/media/template{len(self._names) + 1}.{ext}"
        path = self._names[source]
        self._section.media.setdefault(kind, {})[path] = data
        return f'{start}image" Target="{path[len("word/"):]}"/>'


def media_number(path: str) -> int:
    """The `n` of a `word/media/template{n}.{ext}` path."""
    return int(path[len("word/media/template") :].partition(".")[0])


class _Instruction:
    """An open complex field's instruction, looked at as it grows. Each piece is looked at
    once, with just enough before it to see a name split over two."""

    def __init__(self) -> None:
        self._seen = ""
        self._new: list[str] = []

    def add(self, text: str) -> None:
        self._new.append(text)

    def fetches(self) -> bool:
        text = self._seen + "".join(self._new)
        found = bool(self._new) and _FETCHING_FIELDS.search(text, 1 if len(self._seen) > _LONGEST_FIELD else 0) is not None
        self._seen, self._new = text[-_LONGEST_FIELD - 1 :], []
        return found


def _field_nodes(root: ET.Element) -> Iterator[ET.Element | str]:
    """Every element, and every piece of text inside a `w:instrText`, in document order and
    each once, however deep instructions nest."""
    stack: list[tuple[ET.Element | str, bool]] = [(root, False)]
    while stack:
        node, inside = stack.pop()
        yield node
        if isinstance(node, str):
            continue
        inside = inside or node.tag == _W + "instrText"
        for child in reversed(node):
            if inside and child.tail:
                stack.append((child.tail, inside))
            stack.append((child, inside))
        if inside and node.text:
            stack.append((node.text, inside))


def _refuse_fetching_content(root: ET.Element, kind: str) -> None:
    fields: list[_Instruction] = []  # the complex fields open at this point

    def refuse() -> None:
        raise TemplateException(f"The template's {kind} has a field that pulls content in from outside the document.")

    for el in _field_nodes(root):
        if isinstance(el, str):
            if fields:
                fields[-1].add(el)
            continue
        for name, value in el.attrib.items():
            if _local(name).lower() in ("src", "href") and _OUTSIDE.match(php_trim(value)):
                raise TemplateException(f"The template's {kind} carries a direct link to an outside resource.")
        if el.tag == _W + "fldSimple":
            if _FETCHING_FIELDS.search(el.get(_W + "instr", "")):
                refuse()
        elif el.tag == _W + "fldChar":
            char = el.get(_W + "fldCharType")
            if char == "begin":
                fields.append(_Instruction())
            elif char in ("separate", "end") and fields:
                if fields[-1].fetches():
                    refuse()
                if char == "end":
                    fields.pop()
    if any([field.fetches() for field in fields]):
        refuse()


def looks_like(ext: str, data: bytes) -> bool:
    """Whether bytes start as the named format does."""
    if ext == "png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in ("jpeg", "jpg"):
        return data.startswith(b"\xff\xd8\xff")
    if ext == "gif":
        return data.startswith((b"GIF87a", b"GIF89a"))
    if ext == "bmp":
        return data.startswith(b"BM")
    if ext in ("tif", "tiff"):
        return data.startswith((b"II*\0", b"MM\0*"))
    if ext == "emf":
        return data.startswith(b"\x01\0\0\0") and data[40:44] == b" EMF"
    if ext == "wmf":
        return data.startswith(b"\xd7\xcd\xc6\x9a") or (data.startswith((b"\x01\0", b"\x02\0")) and data[2:4] == b"\x09\0")
    return False


# ─── Section ─────────────────────────────────────────────────────────────


def _body_sect_pr(root: ET.Element) -> ET.Element | None:
    """The body's own (last) `w:sectPr`: the section the document ends with."""
    body = root.find(_W + "body")
    if body is None or len(body) == 0 or body[-1].tag != _W + "sectPr":
        return None
    return body[-1]


def _geometry(sect_pr: ET.Element) -> dict[str, Any]:
    size, margins = sect_pr.find(_W + "pgSz"), sect_pr.find(_W + "pgMar")

    def twips(el: ET.Element | None, name: str, least: int) -> int | None:
        text = "" if el is None else el.get(_W + name, "")
        if _TWIPS.fullmatch(text) is None:
            return None
        return int(text) if least <= int(text) <= _MAX_TWIPS else None

    return {
        "w": twips(size, "w", 1),
        "h": twips(size, "h", 1),
        "landscape": size is not None and size.get(_W + "orient") == "landscape",
        # Word allows a negative top or bottom: "exactly this, even if text overlaps".
        "top": twips(margins, "top", -_MAX_TWIPS),
        "right": twips(margins, "right", 0),
        "bottom": twips(margins, "bottom", -_MAX_TWIPS),
        "left": twips(margins, "left", 0),
        "header": twips(margins, "header", 0),
        "footer": twips(margins, "footer", 0),
        "gutter": twips(margins, "gutter", 0),
    }


def _even_and_odd(archive: SourceArchive) -> bool:
    xml = archive.read("word/settings.xml")
    return xml is not None and _is_on(checked(xml, "settings").find(_W + "evenAndOddHeaders"))


def _is_on(el: ET.Element | None) -> bool:
    """An on/off property: present and not `false` / `0` / `off`."""
    return el is not None and el.get(_W + "val", "").lower() not in ("false", "0", "off")


# ─── Relationships ───────────────────────────────────────────────────────


def _rels(archive: SourceArchive, path: str) -> dict[str, dict[str, Any]]:
    """A `.rels` part as id -> {type (last path segment), target, external}. Empty when absent."""
    xml = archive.read(path)
    if xml is None:
        return {}
    if len(xml) > PART_LIMIT:
        raise TemplateException("A relationship part in the template is too large.")
    out: dict[str, dict[str, Any]] = {}
    for el in checked(xml, "relationships").iter():
        if _local(el.tag) != "Relationship":
            continue
        rid = el.get("Id", "")
        if rid == "" or rid in out:
            raise TemplateException("A relationship part in the template has a missing or repeated id.")
        out[rid] = {
            "type": el.get("Type", "").rpartition("/")[2],
            "target": el.get("Target", ""),
            "external": el.get("TargetMode", "").lower() == "external",
        }
    return out


def _is_rel_attribute(name: Any) -> bool:
    """Whether an attribute is in a relationships namespace (`r:id`, `r:embed`, ...)."""
    return name.startswith("{") and name.partition("}")[0].endswith("/relationships")


def _rel_id(node: ET.Element) -> str:
    return next((value for name, value in node.attrib.items() if _is_rel_attribute(name) and _local(name) == "id"), "")


def _resolve(base: str, target: str) -> str:
    """A relationship target as a package path. Absolute targets start at the root; `..`
    may climb, but never out of the package."""
    target = unquote(target, errors="surrogateescape")
    if target == "" or "\0" in target or "\\" in target or _SCHEME.match(target):
        raise TemplateException("A relationship in the template has a target that is not a part of the package.")
    out: list[str] = []
    for segment in (target[1:] if target.startswith("/") else base + target).split("/"):
        if segment in ("", "."):
            continue
        if segment != "..":
            out.append(segment)
        elif out:
            out.pop()
        else:
            raise TemplateException("A relationship in the template points outside the package.")
    return "/".join(out)


# ─── XML ─────────────────────────────────────────────────────────────────


def checked(xml: bytes, what: str) -> ET.Element:
    """A template part's root element; `TemplateException` when it declares a DOCTYPE or is not
    well-formed, undeclared prefixes included."""
    if part_xml.declares_doctype(xml):
        raise TemplateException(f"The template's {what} part declares a DOCTYPE, which is refused.")
    root = part_xml.parse(xml)
    if root is None:
        raise TemplateException(f"The template's {what} part is not well-formed XML.")
    return root


def _local(name: Any) -> str:
    return name.rpartition("}")[2]
