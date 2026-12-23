"""One document through every public function of both engines, compared.

`problems()` takes named documents and returns one line per disagreement between
this port and the PHP package: the validation errors (paths, messages, codes, in
order), what `validate_and_repair` makes of the document, `describe`,
`to_markdown`, every part the writer writes, and the model read back from it.
`file_problems()` does the read half for files neither engine wrote. A feature's
parity test is then a table of documents and one assertion.

Answers are compared as the JSON PHP prints (`php_json_view`): key order and
list-or-object count. A whole number is one whether an engine holds it as an int or
a float, as it is in the JSON both write by default.
"""

from __future__ import annotations

import base64
import json
from typing import Any, Callable

import last_word
from last_word.exceptions import SchemaException
from last_word.ops._php_array import php_json_view
from tests import _oracle


def _text(value: Any) -> str:
    return json.dumps(_whole(php_json_view(value)), ensure_ascii=False, indent=1)


def _whole(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _whole(one) for key, one in value.items()}
    if isinstance(value, list):
        return [_whole(one) for one in value]
    return int(value) if isinstance(value, float) and value.is_integer() else value


def _attempt(call: Callable[[], Any]) -> Any:
    try:
        return {"result": call()}
    except SchemaException as error:
        return {"schemaErrors": error.errors}


def _first_difference(ours: str, theirs: str) -> str:
    at = next((i for i, (a, b) in enumerate(zip(ours, theirs)) if a != b), min(len(ours), len(theirs)))
    start = max(0, at - 120)
    return f"\n  python: ...{ours[start:at + 160]!r}\n  php:    ...{theirs[start:at + 160]!r}"


def problems(docs: dict[str, dict[str, Any]], read_options: dict[str, Any] | None = None) -> list[str]:
    options = read_options or {}
    python_options = {_snake(key): value for key, value in options.items()}
    calls = []
    for doc in docs.values():
        calls += [
            {"fn": "validate", "doc": doc},
            {"fn": "repair", "doc": doc},
            {"fn": "describe", "doc": doc},
            {"fn": "toMarkdown", "doc": doc},
            {"fn": "write", "doc": doc, "options": options},
        ]
    answers = _oracle.php_ops(calls)

    out: list[str] = []
    for n, (name, doc) in enumerate(docs.items()):
        validated, repaired, described, markdown, written = answers[n * 5 : n * 5 + 5]
        pairs = [
            ("validate", {"errors": last_word.validate(doc)}, validated),
            ("validate_and_repair", {"result": last_word.validate_and_repair(doc)}, repaired),
            ("describe", {"text": last_word.describe(doc)}, described),
            ("to_markdown", {"text": last_word.to_markdown(doc)}, markdown),
        ]
        ours = _attempt(lambda doc=doc: last_word.to_bytes(doc))
        if "schemaErrors" in ours or "schemaErrors" in written:
            pairs.append(("write refusal", {"schemaErrors": ours.get("schemaErrors")}, {"schemaErrors": written.get("schemaErrors")}))
        elif "base64" not in written:
            out.append(f"{name}: PHP could not write it: {written}")
        else:
            mine, php = (
                {part: xml.decode("utf-8", "replace") for part, xml in _oracle.per_drawing(_oracle.parts(raw)).items()}
                for raw in (ours["result"], base64.b64decode(written["base64"]))
            )
            if list(mine) != list(php):
                out.append(f"{name}: parts {list(mine)} are not PHP's {list(php)}")
            for part in php:
                if part.endswith(".xlsx") and part in mine:
                    # A zip in the zip: its envelope is each language's own, its parts are not.
                    ours_raw, php_raw = _oracle.parts(ours["result"])[part], _oracle.parts(base64.b64decode(written["base64"]))[part]
                    if _oracle.parts(ours_raw) != _oracle.parts(php_raw):
                        out.append(f"{name}: {part} differs")
                elif part in mine and mine[part] != php[part]:
                    out.append(f"{name}: {part} differs{_first_difference(mine[part], php[part])}")
            pairs.append(("read", last_word.read(ours["result"], **python_options), written["read"]))
        for what, a, b in pairs:
            if _text(a) != _text(b):
                out.append(f"{name}: {what} differs{_first_difference(_text(a), _text(b))}")
    return out


def file_problems(files: dict[str, bytes], read_options: dict[str, Any] | None = None) -> list[str]:
    """Files through both readers, and what each read validates and writes back to."""
    options = read_options or {}
    python_options = {_snake(key): value for key, value in options.items()}
    answers = _oracle.php_ops(
        [{"fn": "read", "base64": base64.b64encode(raw).decode("ascii"), "options": options} for raw in files.values()]
    )
    out: list[str] = []
    for (name, raw), theirs in zip(files.items(), answers):
        try:
            ours: Any = last_word.read(raw, **python_options)
        except Exception as error:  # noqa: BLE001 - compared below, message and all
            ours = {"message": str(error)}
            # The options are named as each language names them.
            theirs = {"message": str(theirs.get("message")).replace("refuseTrackedChanges", "refuse_tracked_changes")}
        if _text(ours) != _text(theirs):
            out.append(f"{name}: read differs{_first_difference(_text(ours), _text(theirs))}")
        elif "blocks" in ours and last_word.validate(ours):
            out.append(f"{name}: what was read does not validate: {last_word.validate(ours)[:3]}")
    return out


def _snake(key: str) -> str:
    return "".join("_" + c.lower() if c.isupper() else c for c in key)


def assert_parity(docs: dict[str, dict[str, Any]], read_options: dict[str, Any] | None = None) -> None:
    found = problems(docs, read_options)
    assert not found, f"{len(found)} disagreements over {len(docs)} documents:\n" + "\n".join(found[:12])


def assert_files_read_alike(files: dict[str, bytes], read_options: dict[str, Any] | None = None) -> None:
    found = file_problems(files, read_options)
    assert not found, f"{len(found)} disagreements over {len(files)} files:\n" + "\n".join(found[:12])
