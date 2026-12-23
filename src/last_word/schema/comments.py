"""Word review comments: the rules, in one place, for the validator, the repairer, the
writer and the reader.

A comment lives in the document's top-level `comments` list:
`{id, author, initials?, date?, text, replyTo?, done?}`. The text it is about is the BODY
runs whose `comments` list names its id, consecutive in body order (`run_walk`), so a
range may cross paragraphs, list items and table cells, and comments may overlap. A run
with `text: ""` that names an id is a point. A reply names the first comment of its thread
in `replyTo` and is anchored by nothing of its own: Word puts it on the thread's range.

Body only. Word cannot put a comment in a header or footer, and one in a footnote would
anchor across two parts, so both are refused.

`author` and `initials` are display text a person or a file chose, never an identity. They
are still held to a strict alphabet, because a name is read by a person deciding whose
comment this is: no control characters, no bidi controls, no zero-width characters and no
leading or trailing space of any kind. The sets are explicit codepoint classes, not a
runtime's own `strip()`. Mirrors PHP `Schema\\Comments`.
"""

from __future__ import annotations

import datetime
import re
from typing import Any, NamedTuple

from . import run_walk

MAX_COMMENTS = 10000

#: Comments one run may carry: how deep ranges may overlap.
MAX_PER_RUN = 32

#: Characters (code points) in one comment's text, an author and initials.
MAX_TEXT = 32768
MAX_AUTHOR = 255
MAX_INITIALS = 16

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")

#: An ISO 8601 date-time, as `w:date` (xsd:dateTime) holds it.
_DATE = re.compile(
    r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.[0-9]{1,7})?(?:Z|[+-]([0-9]{2}):([0-9]{2}))?"
)

#: Refused anywhere in a name: C0 and C1 controls, bidi marks, embeddings, overrides and
#: isolates, zero-width characters and joiners, the byte-order mark, line and paragraph
#: separators, the two noncharacters, and half a surrogate pair (which PHP cannot be handed).
_NAME_REFUSED = re.compile(
    "[\\u0000-\\u001F\\u007F-\\u009F\\u061C\\u180E\\u200B-\\u200F\\u2028-\\u202E\\u2060-\\u2069\\uD800-\\uDFFF\\uFEFF\\uFFFE\\uFFFF]"
)

#: Space characters refused at either end of a name (inside, they are fine).
_EDGE_SPACE = "".join(map(chr, (0x20, 0xA0, 0x1680, *range(0x2000, 0x200B), 0x202F, 0x205F, 0x3000)))

#: Refused in a comment's text: what XML 1.0 cannot carry. Tab, LF and CR are fine.
_TEXT_REFUSED = re.compile("[\\u0000-\\u0008\\u000B\\u000C\\u000E-\\u001F\\uD800-\\uDFFF\\uFFFE\\uFFFF]")

_KEYS = ("id", "author", "initials", "date", "text", "replyTo", "done")


class Entry(NamedTuple):
    index: int
    reply: bool


def json_schema_def() -> dict[str, Any]:
    return {
        "type": "object",
        "required": ["id", "author", "text"],
        "additionalProperties": False,
        "description": (
            'A Word review comment. It is ABOUT the body runs whose "comments" list names its id: {"text": "18%", '
            '"comments": ["c1"]}. A range is those runs, consecutive in reading order; it may cross paragraphs and '
            'table cells, and comments may overlap. A run with text "" that names an id is a point. Body text only: '
            "not a header, footer or footnote."
        ),
        "properties": {
            "id": {
                "type": "string",
                "pattern": "^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$",
                "description": "Unique in the document. read() names them c1, c2 ... in file order.",
            },
            "author": {
                "type": "string",
                "minLength": 1,
                "maxLength": MAX_AUTHOR,
                "description": (
                    "Display name. No control or bidi characters and no leading or trailing space. A label, never an identity."
                ),
            },
            "initials": {
                "type": "string",
                "minLength": 1,
                "maxLength": MAX_INITIALS,
                "description": 'What Word shows in the margin, e.g. "AR". Same character rules as author.',
            },
            "date": {
                "type": "string",
                "description": (
                    'ISO 8601 date-time, e.g. "2026-11-21T09:30:00Z". Omit it for none: the writer never adds a '
                    "timestamp of its own."
                ),
            },
            "text": {
                "type": "string",
                "maxLength": MAX_TEXT,
                "description": 'The comment. "\\n" starts a new paragraph, "\\t" is a tab.',
            },
            "replyTo": {
                "type": "string",
                "description": (
                    "The id of the FIRST comment of the thread this replies to (Word threads are one level). A reply "
                    "is anchored by its thread: no run names it."
                ),
            },
            "done": {"type": "boolean", "description": 'Resolved in Word ("Resolve thread").'},
        },
    }


def run_json_schema() -> dict[str, Any]:
    return {
        "type": "array",
        "items": {"type": "string"},
        "uniqueItems": True,
        "maxItems": MAX_PER_RUN,
        "description": 'Ids of the comments (top-level "comments") this run is part of the range of. Body text only.',
    }


# ─── Character rules ─────────────────────────────────────────────────────


def is_id(value: Any) -> bool:
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def is_name(name: Any, cap: int) -> bool:
    """An author (cap `MAX_AUTHOR`) or initials (cap `MAX_INITIALS`)."""
    if not isinstance(name, str) or name == "" or len(name) > cap or _NAME_REFUSED.search(name) is not None:
        return False
    return name[0] not in _EDGE_SPACE and name[-1] not in _EDGE_SPACE


def has_refused_name_char(name: str) -> bool:
    return _NAME_REFUSED.search(name) is not None


def clean_name(name: str, cap: int) -> str:
    """A name cleaned into one `is_name()` accepts, or "" when nothing is left."""
    name = _NAME_REFUSED.sub("", name).strip(_EDGE_SPACE)
    return name[:cap].rstrip(_EDGE_SPACE) if len(name) > cap else name


def is_date(date: Any) -> bool:
    match = _DATE.fullmatch(date) if isinstance(date, str) else None
    if match is None:
        return False
    year, month, day, hour, minute, second = (int(v) for v in match.groups()[:6])
    try:
        datetime.date(year, month, day)
    except ValueError:
        return False
    if hour > 23 or minute > 59 or second > 59:
        return False
    return match.group(7) is None or (int(match.group(7)) <= 14 and int(match.group(8)) <= 59)


def text_problem(text: Any) -> str | None:
    """None when the text is fine, else the error code."""
    if not isinstance(text, str) or _TEXT_REFUSED.search(text) is not None:
        return "comment_text_invalid"
    return "comment_text_too_long" if len(text) > MAX_TEXT else None


def clean_text(text: str) -> str:
    """Text cleaned for the model: what XML cannot carry removed, line ends as newlines."""
    return _TEXT_REFUSED.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))


# ─── The document ────────────────────────────────────────────────────────


def index(doc: dict[str, Any]) -> dict[str, Entry]:
    """The comments well-formed enough to anchor to, by id. First wins on a duplicate."""
    out: dict[str, Entry] = {}
    listed = doc.get("comments")
    for i, comment in enumerate(listed if isinstance(listed, list) else []):
        if isinstance(comment, dict) and is_id(comment.get("id")):
            out.setdefault(comment["id"], Entry(i, "replyTo" in comment))
    return out


def _error(path: str, message: str, code: str) -> dict[str, str]:
    return {"path": path, "message": message, "code": code}


def validate(doc: dict[str, Any]) -> list[dict[str, str]]:
    """Every error the comments make: the list, each comment, each anchor, and what only
    the whole document can say (every thread anchored, every range unbroken)."""
    errors: list[dict[str, str]] = []
    listed: Any = doc.get("comments")
    if listed is None or listed == {}:
        listed = []
    if not isinstance(listed, list):
        errors.append(_error("comments", "comments must be a list of {id, author, text, ...} objects", "comment_invalid"))
        listed = []
    if len(listed) > MAX_COMMENTS:
        errors.append(_error("comments", f"a document holds at most {MAX_COMMENTS} comments", "comment_count_exceeded"))

    ids: dict[str, int] = {}
    for i, comment in enumerate(listed):
        _validate_comment(comment, i, ids, errors)

    # Threads: a reply names a comment that exists, is not itself, and is not a reply.
    known = index(doc)
    for i, comment in enumerate(listed):
        if not isinstance(comment, dict) or "replyTo" not in comment:
            continue
        to = comment["replyTo"]
        if not isinstance(to, str) or to not in known or to == comment.get("id") or known[to].reply:
            errors.append(
                _error(
                    f"comments[{i}].replyTo",
                    "replyTo must name the first comment of a thread: an existing comment that is not itself a reply",
                    "comment_reply_invalid",
                )
            )

    anchored = _validate_anchors(doc, known, errors)
    for name, entry in known.items():
        if not entry.reply and name not in anchored:
            errors.append(
                _error(
                    f"comments[{entry.index}]",
                    f'comment "{name}" is anchored by no run: put "{name}" in the comments of the runs it is about '
                    '(or a run with text "" for a point)',
                    "comment_unanchored",
                )
            )
    return errors


def _validate_comment(comment: Any, i: int, ids: dict[str, int], errors: list[dict[str, str]]) -> None:
    at = f"comments[{i}]"
    if not isinstance(comment, dict) or not comment:
        errors.append(
            _error(at, 'a comment must be an object: {"id": "c1", "author": "Ann", "text": "..."}', "comment_invalid")
        )
        return
    for key in comment:
        if key not in _KEYS:
            errors.append(_error(f"{at}.{key}", f'a comment has no "{key}"; it takes {", ".join(_KEYS)}', "comment_invalid"))
    name = comment.get("id")
    if not is_id(name):
        errors.append(
            _error(
                f"{at}.id",
                'comment id must be a letter or digit, then up to 63 letters, digits, "_", "." or "-" (ASCII)',
                "comment_id_invalid",
            )
        )
    elif name in ids:
        errors.append(_error(f"{at}.id", f'comment id "{name}" is already used by comments[{ids[name]}]', "comment_id_duplicate"))
    else:
        ids[name] = i
    if not is_name(comment.get("author"), MAX_AUTHOR):
        errors.append(
            _error(
                f"{at}.author",
                f"comment author must be 1-{MAX_AUTHOR} characters of text, with no control, bidi or zero-width "
                "characters and no space at either end",
                "comment_author_invalid",
            )
        )
    if "initials" in comment and not is_name(comment["initials"], MAX_INITIALS):
        errors.append(
            _error(
                f"{at}.initials",
                f"comment initials must be 1-{MAX_INITIALS} characters, with the same rules as author (or omitted)",
                "comment_initials_invalid",
            )
        )
    if "date" in comment and not is_date(comment["date"]):
        errors.append(
            _error(
                f"{at}.date",
                'comment date must be an ISO 8601 date-time such as "2026-11-21T09:30:00Z" (or omitted)',
                "comment_date_invalid",
            )
        )
    problem = text_problem(comment.get("text"))
    if problem is not None:
        errors.append(
            _error(
                f"{at}.text",
                f"comment text is at most {MAX_TEXT} characters"
                if problem == "comment_text_too_long"
                else 'comment requires "text": UTF-8 text without control characters other than tab and newline',
                problem,
            )
        )
    if "done" in comment and not isinstance(comment["done"], bool):
        errors.append(_error(f"{at}.done", "comment done must be a boolean", "comment_invalid"))


_OUTSIDE = {
    "band": "a header or footer cannot hold a comment (Word allows comments in body text only)",
    "textbox": "a text box cannot hold a comment here; comment on body text beside it instead",
    "footnote": "a footnote cannot hold a comment here; comment on the footnote mark in the body instead",
}


def _validate_anchors(doc: dict[str, Any], known: dict[str, Entry], errors: list[dict[str, str]]) -> set[str]:
    """Every run's `comments`, in body order; the ids some run anchors."""
    last: dict[str, int] = {}  # id -> body ordinal of the last run that named it
    ordinal = -1
    for run, path, where in run_walk.all_runs(doc):
        ordinal += where == "body"
        if "comments" not in run:
            continue
        at = f"{path}.comments"
        names = run["comments"]
        if where != "body":
            errors.append(_error(at, _OUTSIDE[where], "comment_outside_body"))
        elif not isinstance(names, list) or not all(isinstance(n, str) for n in names) or len(set(names)) != len(names):
            if names != {}:
                errors.append(_error(at, 'run comments must be a list of distinct comment ids, e.g. ["c1"]', "comment_anchor_invalid"))
        elif len(names) > MAX_PER_RUN:
            errors.append(_error(at, f"a run is part of at most {MAX_PER_RUN} comments", "comment_overlap_exceeded"))
        else:
            for name in names:
                if name not in known:
                    # An arbitrary string is never echoed back.
                    message = f'no comment has the id "{name}"' if is_id(name) else "an anchor names something that is not a comment id"
                    errors.append(_error(at, message, "comment_unknown"))
                    continue
                if known[name].reply:
                    errors.append(
                        _error(
                            at,
                            f'comment "{name}" is a reply: it is anchored by its thread, so name the thread\'s first comment instead',
                            "comment_reply_anchored",
                        )
                    )
                    continue
                if name in last and last[name] != ordinal - 1:
                    errors.append(
                        _error(
                            at,
                            f'comment "{name}" covers runs that are not consecutive: a range has no gaps; split it into two comments',
                            "comment_range_broken",
                        )
                    )
                last[name] = ordinal
    return set(last)


def repair(doc: dict[str, Any], notes: list[dict[str, str]]) -> dict[str, Any]:
    """Repair what can be repaired without guessing: a name's refused characters and edge
    spaces go (initials left empty go too); an anchor in a header, footer or footnote
    goes; an id that names no comment, a reply or a duplicate leaves the run; a range
    keeps its first unbroken stretch; and a comment nothing anchors goes, with its
    replies. Each with a note. An author with nothing left is NOT invented: that stays an
    error. Returns a new document. PHP `Comments::repair()`."""

    def note(path: str, message: str) -> None:
        notes.append({"path": path, "message": message})

    if isinstance(doc.get("comments"), list):
        doc = {**doc, "comments": [_repair_names(c, i, note) if isinstance(c, dict) else c for i, c in enumerate(doc["comments"])]}

    known = index(doc)
    last: dict[str, int] = {}
    closed: set[str] = set()
    ordinal = -1

    def anchors(run: dict[str, Any], path: str, where: str) -> dict[str, Any]:
        nonlocal ordinal
        ordinal += where == "body"
        if "comments" not in run:
            return run
        names = run["comments"]
        rest = {key: value for key, value in run.items() if key != "comments"}
        if where != "body" or not isinstance(names, (list, dict)):
            note(f"{path}.comments", "dropped run comments that are not a list" if where == "body" else "dropped comments outside body text")
            return rest
        kept: list[str] = []
        for name in names if isinstance(names, list) else names.values():
            ok = (
                isinstance(name, str)
                and name in known
                and not known[name].reply
                and name not in kept
                and name not in closed
                and len(kept) < MAX_PER_RUN
            )
            if ok and name in last and last[name] != ordinal - 1:
                closed.add(name)  # the range broke: keep its first stretch
                ok = False
            if not ok:
                shown = f'"{name}"' if is_id(name) else "a non-id"
                note(
                    f"{path}.comments",
                    f"dropped {shown} from the run: no such comment, a reply, a repeat, past a broken range or over the cap",
                )
                continue
            kept.append(name)
            last[name] = ordinal
        return {**run, "comments": kept} if kept else rest

    doc = run_walk.map_runs(doc, anchors)

    if isinstance(doc.get("comments"), list):
        out = []
        for i, comment in enumerate(doc["comments"]):
            own = comment.get("id") if isinstance(comment, dict) else None
            root = comment["replyTo"] if isinstance(comment, dict) and "replyTo" in comment else own
            if isinstance(root, str) and root in known and not known[root].reply and root not in last:
                note(f"comments[{i}]", "dropped a comment that no run anchors" + (" (a reply to one)" if root != own else ""))
                continue
            out.append(comment)
        doc = {**doc, "comments": out}
    return doc


def _repair_names(comment: dict[str, Any], i: int, note: Any) -> dict[str, Any]:
    comment = dict(comment)
    cleaned = "removed control, bidi and zero-width characters and edge spaces from the "
    author = comment.get("author")
    if isinstance(author, str) and not is_name(author, MAX_AUTHOR):
        clean = clean_name(author, MAX_AUTHOR)
        if clean != "":
            comment["author"] = clean
            note(f"comments[{i}].author", cleaned + "author")
    initials = comment.get("initials")
    if isinstance(initials, str) and not is_name(initials, MAX_INITIALS):
        clean = clean_name(initials, MAX_INITIALS)
        if clean == "":
            del comment["initials"]
            note(f"comments[{i}].initials", "dropped initials with no usable characters")
        else:
            comment["initials"] = clean
            note(f"comments[{i}].initials", cleaned + "initials")
    return comment


def describe(doc: dict[str, Any]) -> str | None:
    """What describe() says: "Comments: 7 (1 reply, 1 done)", or None without any."""
    listed = doc.get("comments")
    if not isinstance(listed, (list, dict)) or not listed:
        return None
    entries = [c for c in (listed if isinstance(listed, list) else listed.values()) if isinstance(c, dict)]
    replies = sum("replyTo" in c for c in entries)
    done = sum(c.get("done") is True for c in entries)
    parts = []
    if replies > 0:
        parts.append(f"{replies} repl{'y' if replies == 1 else 'ies'}")
    if done > 0:
        parts.append(f"{done} done")
    return f"Comments: {len(listed)}" + (f" ({', '.join(parts)})" if parts else "")
