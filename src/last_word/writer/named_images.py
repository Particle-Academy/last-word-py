"""Images the HOST registers with the writer, by name, so a model places
`{"type": "image", "src": "image:logo"}` instead of carrying the bytes -- or inventing an
image -- and a letterhead's logo goes in a header part as easily as in the body.

    images        {name: image}: PNG or JPEG bytes, a PNG or JPEG data URL, or
                  {data, widthPx?, heightPx?, alt?} with one of those as `data`. The size
                  and alt are what a block that names the image gets unless it sets its
                  own; a block setting either dimension takes neither registered one.
    image_limits  {maxBytes?, maxWidthPx?, maxHeightPx?, maxImages?}, positive integers.

Every image is checked as it is registered -- its type from its leading bytes, its size
before it is decoded, its pixel size from its header -- and a bad one raises `ImageRefused`
with a stable reason: the same checks, in the same order, as PHP and Node.

A name is resolved when the document is written. The writer never sees a name, so a named
image writes exactly what the same image as a data URL writes. Mirrors PHP
`Writer\\NamedImages`.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from typing import Any

from ..exceptions import ImageRefused, SchemaException
from ..helpers import image_size

#: What a block's `src` starts with to name a registered image.
PREFIX = "image:"

#: Secure defaults; a host raises or lowers each through `image_limits`.
DEFAULT_LIMITS = {"maxBytes": 5242880, "maxWidthPx": 4096, "maxHeightPx": 4096, "maxImages": 32}

_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
_IMAGE_KEYS = ("data", "widthPx", "heightPx", "alt")
_DATA_URL_TYPES = {"data:image/png;base64,": "png", "data:image/jpeg;base64,": "jpeg", "data:image/jpg;base64,": "jpeg"}
_BASE64 = re.compile(r"[A-Za-z0-9+/]*={0,2}")


class NamedImages:
    """The registered images, by name. Build one with `from_options()`."""

    def __init__(self, images: dict[str, dict[str, Any]]) -> None:
        self._images = images
        self._urls: dict[str, str] = {}

    @classmethod
    def from_options(cls, images: Any, image_limits: Any = None) -> NamedImages | None:
        """The two options as registered images, or None when no image is registered."""
        limits = _limits(image_limits)
        if images is None or images == {} or images == []:
            return None
        if isinstance(images, (list, tuple)):
            images = dict(enumerate(images))
        if not isinstance(images, dict):
            raise ImageRefused("image_option_invalid", "images must be an object of name => image.")
        if len(images) > limits["maxImages"]:
            raise ImageRefused("image_count_exceeded", f"at most {limits['maxImages']} images may be registered (imageLimits.maxImages).")
        registered: dict[str, dict[str, Any]] = {}
        for key, image in images.items():
            name = str(key)
            if _NAME.fullmatch(name) is None:
                raise ImageRefused("image_name_invalid", "an image name is a letter followed by up to 63 letters, digits, - or _.")
            registered[name] = _register(name, image, limits)
        return cls(registered)

    def names(self) -> list[str]:
        """The registered names, in registration order."""
        return list(self._images)

    def resolve(self, doc: dict[str, Any]) -> dict[str, Any]:
        """The document with every `image:<name>` src replaced by its data URL, and the
        registered size and alt filled in where the block sets none. `doc` is untouched."""
        return self._walk(doc, "")

    def _walk(self, node: Any, path: str) -> Any:
        if isinstance(node, list):
            return [self._walk(value, f"{path}[{i}]") for i, value in enumerate(node)]
        if not isinstance(node, dict):
            return node
        src = node.get("src")
        if node.get("type") == "image" and isinstance(src, str) and src.startswith(PREFIX):
            return self._placed(node, src[len(PREFIX) :], path)
        # A chart's ECharts option is not document content.
        return {
            key: value if key == "option" else self._walk(value, f"{path}.{key}" if path else str(key)) for key, value in node.items()
        }

    def _url(self, name: str) -> str:
        """A registered image as a data URL: one string, however many blocks place it."""
        if name not in self._urls:
            image = self._images[name]
            self._urls[name] = f"data:image/{image['type']};base64," + base64.b64encode(image["bytes"]).decode("ascii")
        return self._urls[name]

    def _placed(self, node: dict[str, Any], name: str, path: str) -> dict[str, Any]:
        image = self._images.get(name)
        if image is None:
            raise SchemaException("Document names an image that is not registered.", [unknown_error(f"{path}.src", name, self.names())])
        node = {**node, "src": self._url(name)}
        sized = "widthPx" in node or "heightPx" in node
        for key in ("widthPx", "heightPx", "alt"):
            if key in image and key not in node and (key == "alt" or not sized):
                node[key] = image[key]
        return node

    def guide_section(self) -> str:
        """What `guide()` appends: the names, their type, pixel size, placed size and alt."""
        lines = ""
        for name, image in self._images.items():
            line = f"- `{PREFIX}{name}`: {image['type'].upper()}, {image['width']} x {image['height']} px"
            if "widthPx" in image and "heightPx" in image:
                line += f"; placed at {image['widthPx']} x {image['heightPx']} px"
            elif "widthPx" in image:
                line += f"; placed {image['widthPx']} px wide"
            elif "heightPx" in image:
                line += f"; placed {image['heightPx']} px high"
            if "alt" in image:
                line += "; alt " + json.dumps(image["alt"], ensure_ascii=False)
            lines += line + "\n"
        return (
            "\n## Images you can place\n\n"
            'The host registered these images for this document. Place one with `{"type": "image", "src": "image:NAME"}`, '
            "in the body or in a header or footer that holds `blocks` (a letterhead puts its logo in `page.header` or "
            "`page.firstHeader`). Use only these names: never invent an image, and never write out a data URL for one of "
            "them. Each is placed at the size and with the alt text listed; set `widthPx` or `heightPx` on the block to "
            "resize it (the other follows the image's shape), or `alt` to describe it differently. Any other `image:` name "
            "is refused with `image_unknown`.\n\n" + lines
        )

    def patch_schema(self, schema: dict[str, Any]) -> dict[str, Any]:
        """The JSON Schema with the image block's `src` naming the registered images. Edits
        `schema`, which `Schema.json_schema()` builds afresh for every call."""
        names = self.names()
        for block in schema["$defs"]["block"]["oneOf"]:
            if block["properties"]["type"] == {"const": "image"}:
                src = block["properties"]["src"]
                src["pattern"] = f"^(data:image/(png|jpe?g);base64,|{PREFIX}({'|'.join(names)})$)"
                src["description"] = (
                    "PNG or JPEG data URL, or a registered image by name: "
                    + ", ".join(PREFIX + name for name in names)
                    + ". Use a registered name rather than inventing an image; any other image: name is refused (image_unknown)."
                )
        return schema


def unknown_error(path: str, name: str, names: list[str]) -> dict[str, str]:
    """The validation error for `image:<name>` naming nothing registered."""
    known = "; the registered ones are " + ", ".join(PREFIX + n for n in names) if names else "; none are, so use a PNG or JPEG data URL"
    return {"path": path, "message": f'no image named "{name}" is registered{known}', "code": "image_unknown"}


def _positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _limits(limits: Any) -> dict[str, int]:
    if limits is None or limits == []:
        return DEFAULT_LIMITS
    if not isinstance(limits, dict):
        raise ImageRefused("image_limits_invalid", "imageLimits must be an object of {maxBytes?, maxWidthPx?, maxHeightPx?, maxImages?}.")
    for key, value in limits.items():
        if key not in DEFAULT_LIMITS:
            raise ImageRefused("image_limits_invalid", "imageLimits takes maxBytes, maxWidthPx, maxHeightPx and maxImages only.")
        if not _positive_int(value):
            raise ImageRefused("image_limits_invalid", f"imageLimits.{key} must be a positive integer.")
    return {**DEFAULT_LIMITS, **limits}


def _register(name: str, image: Any, limits: dict[str, int]) -> dict[str, Any]:
    """One image, checked: its options, its bytes, its type, its pixel size."""

    def refuse(reason: str, message: str) -> ImageRefused:
        return ImageRefused(reason, f"image {name}{message}", name)

    options: dict[str, Any] = {}
    if isinstance(image, (dict, list, tuple)):
        fields = image if isinstance(image, dict) else dict(enumerate(image))
        if any(key not in _IMAGE_KEYS for key in fields):
            raise refuse("image_option_invalid", " takes data, widthPx, heightPx and alt only.")
        if not isinstance(fields.get("data"), (str, bytes, bytearray)):
            raise refuse("image_data_invalid", " needs its data: PNG or JPEG bytes, or a data URL.")
        for dim in ("widthPx", "heightPx"):
            if dim in fields:
                if not _positive_int(fields[dim]):
                    raise refuse("image_option_invalid", f" {dim} must be a positive integer.")
                options[dim] = fields[dim]
        if "alt" in fields:
            if not isinstance(fields["alt"], str) or not _encodes(fields["alt"]):
                raise refuse("image_option_invalid", " alt must be text.")
            options["alt"] = fields["alt"]
        image = fields["data"]
    if not isinstance(image, (str, bytes, bytearray)):
        raise refuse("image_data_invalid", " must be PNG or JPEG bytes, a data URL, or {data, widthPx?, heightPx?, alt?}.")

    declared, data = _bytes(image, limits["maxBytes"], refuse)
    kind = "png" if data.startswith(b"\x89PNG\r\n\x1a\n") else "jpeg" if data.startswith(b"\xff\xd8\xff") else None
    if kind is None or declared not in (None, kind):
        raise refuse("image_type_unsupported", " must be a PNG or JPEG" + ("." if kind is None else " whose bytes match its data URL type."))
    size = image_size.png(data) if kind == "png" else image_size.jpeg(data)
    if size is None:
        raise refuse("image_dimensions_unreadable", ": its pixel size cannot be read.")
    if size["width"] > limits["maxWidthPx"] or size["height"] > limits["maxHeightPx"]:
        raise refuse(
            "image_dimensions_too_large",
            f" is {size['width']} x {size['height']} px; at most {limits['maxWidthPx']} x {limits['maxHeightPx']} "
            "(imageLimits.maxWidthPx / maxHeightPx).",
        )
    return {"type": kind, "bytes": data, "width": size["width"], "height": size["height"], **options}


def _encodes(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _bytes(image: str | bytes | bytearray, limit: int, refuse: Any) -> tuple[str | None, bytes]:
    """The bytes, and the type a data URL declares (None for raw bytes). A data URL is
    measured before it is decoded, so an oversized one costs nothing."""
    too_large = f" is over {limit} bytes (imageLimits.maxBytes)."
    if not isinstance(image, str) or not image.startswith("data:"):
        if len(image) == 0:
            raise refuse("image_data_invalid", " is empty.")
        if len(image) > limit:
            raise refuse("image_too_large", too_large)
        return None, image.encode("utf-8", "replace") if isinstance(image, str) else bytes(image)
    head, comma, payload = image.partition(",")
    declared = _DATA_URL_TYPES.get(head + comma)
    if declared is None:
        raise refuse("image_type_unsupported", " must be a base64 PNG or JPEG data URL.")
    if payload == "" or len(payload) % 4 != 0 or _BASE64.fullmatch(payload) is None:
        raise refuse("image_data_invalid", " is not valid base64.")
    if len(payload) // 4 * 3 - payload.count("=") > limit:
        raise refuse("image_too_large", too_large)
    try:
        data = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError):
        data = b""
    if data == b"":
        raise refuse("image_data_invalid", " is not valid base64.")
    return declared, data
