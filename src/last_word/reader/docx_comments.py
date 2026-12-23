"""Word review comments, read back into the model (`schema.comments`).

The comments come from the part the document's `comments` relationship names, threads and
done state from the `commentsExtended` one; a part that declares a DOCTYPE is not read.
Model ids are `c` and the comment's position in that part, from 1.

Anchors are worked out from document.xml before the body is read, in one pass over its
elements in document order, so a range may open and close at any depth. A comment's range
is from its first `w:commentRangeStart` to the first `w:commentRangeEnd` after it; without
one, to the first `w:commentReference` after it; without either it never closes, and the
comment is dropped rather than stretched to the end of the document. A comment with no
start is a point at its reference, and so is one whose range holds no text the model
keeps.

Every limit is the writer's: at most `MAX_COMMENTS` comments and `MAX_PER_RUN` open at
once (later ones are dropped), text truncated at `MAX_TEXT` characters, and authors,
initials and dates cleaned to what validation accepts, so what is read always validates.
Everything dropped or truncated is reported, by count and location, never by text.
Mirrors PHP `Reader\\DocxComments`.
"""

from __future__ import annotations

from typing import Any
from xml.etree import ElementTree as ET

from ..archive import part_xml
from ..archive.source_archive import SourceArchive
from ..schema import comments as rules

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_W14 = "{http://schemas.microsoft.com/office/word/2010/wordml}"
_W15 = "{http://schemas.microsoft.com/office/word/2012/wordml}"


class DocxComments:
    def __init__(self) -> None:
        # The part's comments by position, as the model holds them less `id` and
        # `replyTo`; and which of those had their text cut.
        self._comments: list[dict[str, Any]] = []
        self._truncated: set[int] = set()
        self._by_file_id: dict[str, int] = {}
        # Reply position -> root position.
        self._root_of: dict[int, int] = {}
        # How many `w:comment` elements the part holds, kept or not.
        self._in_part = 0
        # A w:r -> positions of the ranges it is in; a w:commentReference -> positions it
        # is the point of. By `id()`: the tree they are in outlives this object's use.
        self._runs: dict[int, list[int]] = {}
        self._points: dict[int, list[int]] = {}
        self._anchored: set[int] = set()
        # Positions dropped for overlapping too deep.
        self._dropped: set[int] = set()

    @classmethod
    def load(cls, archive: SourceArchive, rels_xml: bytes | None) -> DocxComments | None:
        """The document's comments, or None when it has no (readable) comments part."""
        targets = _targets(rels_xml)
        if "comments" not in targets:
            return None
        root = _parse(archive.read(targets["comments"]))
        if root is None:
            return None
        self = cls()
        by_para_id: dict[str, int] = {}
        for node in root:
            if node.tag != _W + "comment":
                continue
            self._in_part += 1
            file_id = node.get(_W + "id") or ""
            if file_id == "" or file_id in self._by_file_id or len(self._comments) >= rules.MAX_COMMENTS:
                continue
            text, para_id = _body(node)
            text = rules.clean_text(text)
            position = len(self._comments)
            self._by_file_id[file_id] = position
            if para_id is not None:
                by_para_id.setdefault(para_id, position)
            if len(text) > rules.MAX_TEXT:
                self._truncated.add(position)
                text = text[: rules.MAX_TEXT]
            comment: dict[str, Any] = {"author": rules.clean_name(node.get(_W + "author") or "", rules.MAX_AUTHOR) or "Unknown"}
            initials = rules.clean_name(node.get(_W + "initials") or "", rules.MAX_INITIALS)
            if initials != "":
                comment["initials"] = initials
            if rules.is_date(node.get(_W + "date")):
                comment["date"] = node.get(_W + "date")
            comment["text"] = text
            self._comments.append(comment)
        if "commentsExtended" in targets:
            self._threads(_parse(archive.read(targets["commentsExtended"])), by_para_id)
        return self

    def index(self, body: ET.Element) -> None:
        """Work out every anchor in the body, before it is read."""
        elements = [el for el in body.iter() if isinstance(el.tag, str) and el.tag.startswith(_W)]
        starts: dict[int, int] = {}
        ends: dict[int, list[int]] = {}
        refs: dict[int, list[int]] = {}
        for i, el in enumerate(elements):
            name = el.tag[len(_W) :]
            if name not in ("commentRangeStart", "commentRangeEnd", "commentReference"):
                continue
            position = self._by_file_id.get(el.get(_W + "id") or "")
            if position is None or position in self._root_of:
                continue  # an orphan, or a reply: replies are anchored by their thread
            if name == "commentRangeStart":
                starts.setdefault(position, i)
            else:
                (ends if name == "commentRangeEnd" else refs).setdefault(position, []).append(i)

        open_at: dict[int, list[int]] = {}
        close_at: dict[int, list[int]] = {}
        for position in range(len(self._comments)):
            if position in self._root_of:
                continue
            start = starts.get(position)

            def after(found: list[int], start: int | None = start) -> int | None:
                return next((i for i in found if start is None or i > start), None)

            ref = after(refs.get(position, []))
            if ref is not None:
                self._points.setdefault(id(elements[ref]), []).append(position)
            if start is None:
                continue
            end = after(ends.get(position, []))
            end = ref if end is None else end
            if end is not None:
                open_at.setdefault(start, []).append(position)
                close_at.setdefault(end, []).append(position)
        if not open_at:
            return

        opened: set[int] = set()
        for i, el in enumerate(elements):
            for position in open_at.get(i, ()):
                if len(opened) >= rules.MAX_PER_RUN:
                    self._dropped.add(position)
                else:
                    opened.add(position)
            opened.difference_update(close_at.get(i, ()))
            if opened and el.tag == _W + "r":
                self._runs[id(el)] = sorted(opened)

    def ids_for(self, r: ET.Element) -> list[str] | None:
        """The model ids a run read from `r` carries, or None for none. Recorded as
        anchored: call it only for a run the model keeps."""
        positions = self._runs.get(id(r))
        if positions is None:
            return None
        self._anchored.update(positions)
        return [f"c{position + 1}" for position in positions]

    def point_at(self, reference: ET.Element) -> list[str] | None:
        """The ids a `w:commentReference` is the point of: comments whose range kept no
        text (or that had no range). None for none."""
        positions = [
            position
            for position in self._points.get(id(reference), ())
            if position not in self._anchored and position not in self._dropped
        ]
        self._anchored.update(positions)
        return [f"c{position + 1}" for position in positions] or None

    def finish(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """The model's `comments` once the body is read -- every anchored comment and the
        replies to it, in the part's order -- and what was dropped or cut short."""
        out: list[dict[str, Any]] = []
        cut: list[int] = []
        for position, comment in enumerate(self._comments):
            root = self._root_of.get(position, position)
            if root not in self._anchored:
                continue
            if position in self._truncated:
                cut.append(len(out))
            done = comment.pop("done", False)
            entry = {"id": f"c{position + 1}", **comment}
            if root != position:
                entry["replyTo"] = f"c{root + 1}"
            if done:
                entry["done"] = True
            out.append(entry)
        notes: list[dict[str, Any]] = []
        if self._in_part > len(out):
            notes.append({"where": "/comments", "kind": "comment", "count": self._in_part - len(out)})
        notes.extend({"where": f"/comments/{k}/text", "kind": "comment", "count": 1} for k in cut)
        return out, notes

    def _threads(self, root: ET.Element | None, by_para_id: dict[str, int]) -> None:
        """Threads and done state: a comment whose parent chain reaches a comment with no
        parent replies to THAT one (Word threads are one level); a chain that loops or
        names a paragraph no comment ends with is no thread."""
        parent: dict[int, int] = {}
        for node in root if root is not None else ():
            if node.tag != _W15 + "commentEx":
                continue
            position = by_para_id.get((node.get(_W15 + "paraId") or "").upper())
            if position is None:
                continue
            self._comments[position]["done"] = node.get(_W15 + "done") in ("1", "true")
            of = node.get(_W15 + "paraIdParent")
            if of is not None:
                parent[position] = by_para_id.get(of.upper(), -1)
        # Each chain is walked once: a long chain of replies is linear, not quadratic.
        first: dict[int, int] = {}  # position -> the thread's first comment, or -1 for no thread
        for position in parent:
            chain: dict[int, None] = {}
            at = position
            while at in parent and at not in first and at not in chain:
                chain[at] = None
                at = parent[at]
            if at in first:
                found = first[at]  # joins a chain already resolved
            else:
                found = -1 if at in chain else at  # a loop, or a parent no comment ends with (-1)
            first.update(dict.fromkeys(chain, found))
        self._root_of = {position: root for position, root in first.items() if root >= 0 and root != position}


def _parse(xml: bytes | None) -> ET.Element | None:
    return part_xml.parse(xml) if xml is not None else None


def _body(comment: ET.Element) -> tuple[str, str | None]:
    """A comment's text, one line per paragraph, and its last paragraph's w14:paraId."""
    lines: list[str] = []
    para_id: str | None = None
    for p in comment.iter(_W + "p"):
        line: list[str] = []
        for el in p.iter():
            if el.tag == _W + "t":
                line.append("".join(el.itertext()))
            elif el.tag == _W + "tab":
                line.append("\t")
            elif el.tag in (_W + "br", _W + "cr"):
                line.append("\n")
        lines.append("".join(line))
        found = p.get(_W14 + "paraId") or ""
        para_id = found.upper() if found != "" else None
    return "\n".join(lines), para_id


def _targets(rels_xml: bytes | None) -> dict[str, str]:
    """The comments and commentsExtended parts the document's relationships name, by kind."""
    root = _parse(rels_xml)
    out: dict[str, str] = {}
    for node in root if root is not None else ():
        if not isinstance(node.tag, str) or node.tag.rsplit("}", 1)[-1] != "Relationship":
            continue
        if (node.get("TargetMode") or "").lower() == "external":
            continue
        rel_type = node.get("Type") or ""
        target = (node.get("Target") or "").replace("\\", "/")
        for kind in ("comments", "commentsExtended"):
            if rel_type.endswith("/" + kind) and target != "" and kind not in out:
                out[kind] = target.lstrip("/") if target.startswith("/") else "word/" + target
    return out
