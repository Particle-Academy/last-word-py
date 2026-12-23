"""A document's review comments as Word writes them: `w:commentRangeStart` and
`w:commentRangeEnd` around each range in document.xml, a CommentReference run with
`w:commentReference` after it, each comment in word/comments.xml, and -- only when a
comment is a reply or done -- word/commentsExtended.xml (w15), which ties a reply to its
thread by paragraph id.

`w:id` is the comment's position in the model's list, from 0, as Word numbers them. A
reply opens and closes with its thread's first comment, the way Word anchors one. Nothing
here adds a timestamp: `w:date` is written only when the model has a date.

Built from a validated document. Unvalidated, an anchor that names no comment, a reply or
a comment outside the body is not written, and a range is written from the first run that
names it to the last. Mirrors PHP `Writer\\CommentsPart`.
"""

from __future__ import annotations

from typing import Any

from ..helpers.php import php_str
from ..helpers.xml import attr as xml_attr
from ..helpers.xml import declaration as xml_declaration
from ..helpers.xml import text as xml_text
from ..schema import comments as rules
from ..schema import run_walk

#: The key a marker pseudo-run carries in a run list: raw markup for the writer to emit.
RAW = "\0lastword:comment"


class CommentsPart:
    def __init__(self, doc: dict[str, Any]) -> None:
        self._comments: list[dict[str, Any]] = []
        self._w_id: dict[str, int] = {}
        # Thread root id -> reply ids, in list order; and reply id -> its root.
        self._replies: dict[str, list[str]] = {}
        self._thread_of: dict[str, str] = {}
        # Root id -> how many body runs name it, and how many of those have been written.
        self._total: dict[str, int] = {}
        self._seen: dict[str, int] = {}
        self._extended = False

        listed = doc.get("comments")
        if not isinstance(listed, list):
            return
        known = rules.index(doc)
        for name, entry in known.items():
            self._w_id[name] = len(self._comments)
            self._comments.append(listed[entry.index])
        for comment in self._comments:
            to = comment.get("replyTo")
            if isinstance(to, str) and to in known and not known[to].reply:
                self._replies.setdefault(to, []).append(comment["id"])
                self._thread_of[comment["id"]] = to
            if to is not None or comment.get("done") is True:
                self._extended = True
        for run, _, where in run_walk.all_runs(doc):
            if where == "body":
                for name in _ids(run):
                    if name in known and not known[name].reply:
                        self._total[name] = self._total.get(name, 0) + 1

    def has(self) -> bool:
        return bool(self._comments)

    def has_extended(self) -> bool:
        return self._extended and self.has()

    def marks(self, runs: list[Any]) -> list[Any]:
        """A body run list with each range's markers in place: a start before the first run
        that names a comment, the end and the reference after the last. Markers are
        pseudo-runs keyed `RAW`. A point (a run whose text is "" and that carries nothing
        else Word draws) leaves only its markers."""
        if not self._total:
            return runs
        out: list[Any] = []
        for run in runs:
            if not isinstance(run, dict) or not isinstance(run.get("comments"), list):
                out.append(run)
                continue
            before = ends = refs = ""
            for name in _ids(run):
                if name not in self._total:
                    continue
                self._seen[name] = self._seen.get(name, 0) + 1
                thread = [self._w_id[one] for one in (name, *self._replies.get(name, []))]
                if self._seen[name] == 1:
                    before += "".join(f'<w:commentRangeStart w:id="{n}"/>' for n in thread)
                if self._seen[name] == self._total[name]:
                    ends += "".join(f'<w:commentRangeEnd w:id="{n}"/>' for n in thread)
                    refs += "".join(
                        f'<w:r><w:rPr><w:rStyle w:val="CommentReference"/></w:rPr><w:commentReference w:id="{n}"/></w:r>'
                        for n in thread
                    )
            if before != "":
                out.append({RAW: before})
            if run.get("text") != "" or run.keys() & {"footnote", "bookmark", "field"}:
                out.append(run)
            if ends != "":
                out.append({RAW: ends + refs})
        return out

    def comments_xml(self) -> str:
        ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
        if self._extended:
            ns += (
                ' xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml"'
                ' xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" mc:Ignorable="w14"'
            )
        xml = [xml_declaration(), f"<w:comments {ns}>"]
        for n, comment in enumerate(self._comments):
            xml.append(f'<w:comment w:id="{n}" w:author="{xml_attr(php_str(comment.get("author") or ""))}"')
            if isinstance(comment.get("date"), str):
                xml.append(f' w:date="{xml_attr(comment["date"])}"')
            if isinstance(comment.get("initials"), str):
                xml.append(f' w:initials="{xml_attr(comment["initials"])}"')
            xml.append(">")
            lines = php_str(comment.get("text") or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
            for at, line in enumerate(lines):
                last = self._extended and at == len(lines) - 1
                xml.append("<w:p" + (f' w14:paraId="{n + 1:08X}" w14:textId="77777777"' if last else ""))
                xml.append('><w:pPr><w:pStyle w:val="CommentText"/></w:pPr>')
                if at == 0:
                    xml.append('<w:r><w:rPr><w:rStyle w:val="CommentReference"/></w:rPr><w:annotationRef/></w:r>')
                if line != "":
                    pieces = [f'<w:t xml:space="preserve">{xml_text(p)}</w:t>' if p != "" else "" for p in line.split("\t")]
                    xml.append("<w:r>" + "<w:tab/>".join(pieces) + "</w:r>")
                xml.append("</w:p>")
            xml.append("</w:comment>")
        return "".join(xml) + "</w:comments>"

    def extended_xml(self) -> str:
        xml = [
            xml_declaration()
            + '<w15:commentsEx xmlns:w15="http://schemas.microsoft.com/office/word/2012/wordml" '
            'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" mc:Ignorable="w15">'
        ]
        for n, comment in enumerate(self._comments):
            # A comment's last paragraph's w14:paraId: its w:id + 1, eight hex digits.
            to = self._thread_of.get(comment["id"])
            parent = f' w15:paraIdParent="{self._w_id[to] + 1:08X}"' if to is not None else ""
            done = "1" if comment.get("done") is True else "0"
            xml.append(f'<w15:commentEx w15:paraId="{n + 1:08X}"{parent} w15:done="{done}"/>')
        return "".join(xml) + "</w15:commentsEx>"


def _ids(run: dict[str, Any]) -> list[str]:
    """The distinct comment ids a run names, in order."""
    names = run.get("comments")
    return list(dict.fromkeys(n for n in names if isinstance(n, str))) if isinstance(names, list) else []
