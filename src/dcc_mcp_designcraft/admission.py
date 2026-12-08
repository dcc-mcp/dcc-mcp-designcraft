"""Bounded PNG-only native documents before the official importer runs.

The format remains owned by DesignCraft. This accepts a deliberately small,
self-contained ZIP capability, not arbitrary IDML/INDD or legacy JSON input.
"""

from __future__ import annotations

import json
import math
import re
import stat
import struct
import zipfile
import zlib
from pathlib import Path, PurePosixPath

MAX_PNG = 8 * 1024 * 1024
MAX_EMBED_PNG = 512 * 1024  # Base64 plus geometry fits the SDK's 1 MiB budget.
MAX_PNG_TEXT_CHUNK = 4096
MAX_PNG_TEXT_TOTAL = 16 * 1024
MAX_PNG_TEXT_CHUNKS = 16
MAX_ENTRY = 16 * 1024 * 1024
MAX_TOTAL = 64 * 1024 * 1024
MAX_JSON = 4 * 1024 * 1024
_ASSET = re.compile(r"assets/[0-9]+\.png\Z")


def _require(condition, message):
    if not condition:
        raise ValueError("DesignCraft admission: " + message)


def validate_png_bytes(data: bytes) -> tuple[int, int]:
    _require(len(data) <= MAX_PNG and data[:8] == b"\x89PNG\r\n\x1a\n", "PNG signature/size")
    offset, header, kinds, compressed = 8, None, [], bytearray()
    idat_seen, idat_ended, text_bytes, text_chunks = False, False, 0, 0
    while offset < len(data):
        _require(offset + 12 <= len(data), "truncated PNG chunk")
        length, kind = struct.unpack(">I4s", data[offset : offset + 8])
        end = offset + length + 12
        _require(end <= len(data), "truncated PNG payload")
        payload = data[offset + 8 : end - 4]
        _require(zlib.crc32(kind + payload) & 0xFFFFFFFF == struct.unpack(">I", data[end - 4 : end])[0], "PNG CRC")
        _require(
            kind in {b"IHDR", b"IDAT", b"IEND", b"sRGB", b"pHYs", b"gAMA", b"cHRM", b"tEXt"},
            "PNG metadata/capability outside profile",
        )
        _require(bool(kinds) or kind == b"IHDR", "PNG must begin with IHDR")
        if kind == b"IHDR":
            _require(header is None and length == 13, "duplicate/invalid IHDR")
            header = struct.unpack(">IIBBBBB", payload)
        elif kind == b"IDAT":
            _require(not idat_ended, "invalid IDAT order: image data chunks must be consecutive")
            idat_seen = True
            compressed.extend(payload)
        elif kind == b"tEXt":
            text_chunks += 1
            text_bytes += length
            _require(
                length <= MAX_PNG_TEXT_CHUNK
                and text_bytes <= MAX_PNG_TEXT_TOTAL
                and text_chunks <= MAX_PNG_TEXT_CHUNKS,
                "PNG tEXt metadata exceeds its chunk/aggregate bound",
            )
            keyword, separator, text = payload.partition(b"\0")
            _require(
                separator == b"\0"
                and 1 <= len(keyword) <= 79
                and not keyword.startswith(b" ")
                and not keyword.endswith(b" ")
                and b"  " not in keyword
                and all(32 <= byte <= 126 or 161 <= byte <= 255 for byte in keyword),
                "PNG tEXt keyword is invalid",
            )
            _require(
                all(byte in {9, 10} or 32 <= byte <= 126 or 161 <= byte <= 255 for byte in text),
                "PNG tEXt value must be bounded uncompressed Latin-1 text",
            )
        if kind != b"IDAT" and idat_seen:
            idat_ended = True
        if kind in {b"sRGB", b"pHYs", b"gAMA", b"cHRM"}:
            _require(not idat_seen, "PNG color/physical metadata must precede IDAT")
        kinds.append(kind)
        offset = end
        if kind == b"IEND":
            _require(length == 0 and end == len(data), "invalid PNG end")
            break
    _require(header is not None and kinds[-1:] == [b"IEND"] and b"IDAT" in kinds, "incomplete PNG")
    width, height, depth, color, compression, filtering, interlace = header
    _require(0 < width <= 2000 and 0 < height <= 2000, "PNG dimensions exceed 2000")
    _require(
        (depth, color, compression, filtering, interlace) in {(8, 2, 0, 0, 0), (8, 6, 0, 0, 0)},
        "only static RGB8/RGBA8 PNG",
    )
    stride = width * (3 if color == 2 else 4) + 1
    expected = stride * height
    try:
        decoder = zlib.decompressobj()
        pixels = decoder.decompress(bytes(compressed), expected + 1)
        _require(
            len(pixels) == expected and decoder.eof and not decoder.unused_data and not decoder.unconsumed_tail,
            "PNG inflated size/trailing stream",
        )
        _require(all(pixels[row * stride] <= 4 for row in range(height)), "invalid PNG scanline filter")
    except zlib.error as exc:
        raise ValueError("DesignCraft admission: invalid PNG compression") from exc
    return width, height


def validate_png_input(path: Path, maximum: int = MAX_PNG) -> None:
    _require(path.stat().st_size <= maximum, f"PNG file exceeds reviewed {maximum}-byte bound")
    validate_png_bytes(path.read_bytes())


def _object(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result, "duplicate JSON key")
        result[key] = value
    return result


def _json(data):
    _require(len(data) <= MAX_JSON, "JSON part exceeds 4 MiB")
    try:
        return json.loads(data, object_pairs_hook=_object, parse_constant=lambda _: _require(False, "nonfinite JSON"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("DesignCraft admission: malformed JSON") from exc


def _item_path(value):
    """The exact v2 Item.path is geometry, never a file or arbitrary JSON."""
    _require(isinstance(value, dict) and set(value) == {"subpaths"}, "invalid Item.path geometry object")
    subpaths = value["subpaths"]
    _require(isinstance(subpaths, list) and len(subpaths) <= 8, "Item.path subpath bound")
    count = 0
    for subpath in subpaths:
        _require(
            isinstance(subpath, dict)
            and set(subpath) <= {"anchors", "closed"}
            and isinstance(subpath.get("anchors"), list)
            and type(subpath.get("closed", False)) is bool,
            "invalid Item.path subpath",
        )
        count += len(subpath["anchors"])
        _require(count <= 1024, "Item.path anchor bound")
        for anchor in subpath["anchors"]:
            _require(
                isinstance(anchor, dict)
                and "p" in anchor
                and set(anchor) <= {"p", "in", "out", "kind"}
                and isinstance(anchor.get("kind", "Corner"), str)
                and anchor.get("kind", "Corner") in {"Corner", "Smooth"},
                "invalid Item.path anchor",
            )
            for key in ("p", "in", "out"):
                if key not in anchor:
                    continue
                point = anchor[key]
                _require(isinstance(point, list) and len(point) == 2, "Item.path v2 point pair required")
                for coordinate in point:
                    _require(
                        not isinstance(coordinate, bool)
                        and isinstance(coordinate, (int, float))
                        and abs(coordinate) <= 4096
                        and math.isfinite(coordinate),
                        "Item.path coordinate outside finite geometry bound",
                    )


def _resources(value, depth=0, location=()):
    _require(depth <= 64, "JSON nesting exceeds 64")
    if isinstance(value, dict):
        for key, child in value.items():
            folded = key.casefold().replace("_", "").replace("-", "")
            if (
                key == "path"
                and len(location) == 4
                and location[0] in {"spreads", "parents"}
                and isinstance(location[1], int)
                and location[2] == "items"
                and isinstance(location[3], int)
            ):
                _item_path(child)
                continue
            # These are external resources/actions, not ordinary typography names.
            if folded in {
                "link",
                "path",
                "filepath",
                "sourcepath",
                "fontpath",
                "url",
                "uri",
                "datasource",
                "datasources",
                "datamerge",
                "books",
                "book",
                "assetdata",
                "graphiclayeroptions",
                "pdflayers",
            }:
                _require(child in (None, "", [], {}), "external/unsupported document resource: " + key)
            _resources(child, depth + 1, location + (key,))
    elif isinstance(value, list):
        _require(len(value) <= 10000, "JSON array exceeds 10000")
        for index, child in enumerate(value):
            _resources(child, depth + 1, location + (index,))
    elif isinstance(value, float):
        _require(math.isfinite(value), "nonfinite document geometry")


def _profile(document):
    for key in ("xml", "hyperlinks", "dataMerge"):
        _require(document.get(key) in (None, {}, []), "unsupported native capability: " + key)
    settings = document.get("settings")
    _require(
        isinstance(settings, dict) and settings.get("facingPages") is False,
        "single nonfacing native document required",
    )
    for key in ("pageWidth", "pageHeight"):
        value = settings.get(key)
        _require(
            not isinstance(value, bool)
            and isinstance(value, (int, float))
            and math.isfinite(value)
            and 1 <= value <= 2000,
            "native page geometry outside profile",
        )
    spreads, parents = document.get("spreads"), document.get("parents", [])
    _require(
        isinstance(spreads, list) and len(spreads) == 1 and isinstance(parents, list) and len(parents) <= 4,
        "single native body spread required",
    )
    body = spreads[0]
    _require(
        isinstance(body, dict) and isinstance(body.get("pages"), list) and len(body["pages"]) == 1,
        "single native page required",
    )
    page = body["pages"][0]
    _require(isinstance(page, dict), "native page object required")
    # Page geometry is independent from DocSettings in the official model.
    # The first slice keeps them identical so the post-open export budget
    # derived from the admitted settings also bounds the actual rendered page.
    for key, setting in (("width", "pageWidth"), ("height", "pageHeight")):
        value = page.get(key)
        _require(
            not isinstance(value, bool)
            and isinstance(value, (int, float))
            and math.isfinite(value)
            and 1 <= value <= 2000
            and value == settings[setting],
            "actual native page geometry must match admitted settings within 2000 points",
        )
    for spread in spreads + parents:
        _require(
            isinstance(spread, dict)
            and isinstance(spread.get("items", []), list)
            and len(spread.get("items", [])) <= 128,
            "native item count exceeds 128",
        )
    stories = document.get("stories", {})
    _require(isinstance(stories, dict) and len(stories) <= 128, "native story count exceeds 128")


def validate_document_input(path: Path) -> dict:
    _require(path.suffix.lower() == ".designcraft", "only .designcraft input is reviewed")
    try:
        with zipfile.ZipFile(path) as package:
            entries = package.infolist()
            _require(3 <= len(entries) <= 128, "native ZIP entry count")
            names, parts, total = set(), {}, 0
            for entry in entries:
                relative = PurePosixPath(entry.filename)
                _require(
                    not relative.is_absolute()
                    and ".." not in relative.parts
                    and "\\" not in entry.filename
                    and ":" not in entry.filename,
                    "unsafe ZIP member",
                )
                _require(
                    entry.filename in {"mimetype", "meta.json", "document.json", "preview.png"}
                    or bool(_ASSET.fullmatch(entry.filename)),
                    "unsupported ZIP member",
                )
                _require(entry.filename.casefold() not in names, "duplicate ZIP member")
                names.add(entry.filename.casefold())
                _require(
                    stat.S_IFMT(entry.external_attr >> 16) in {0, stat.S_IFREG} and not entry.flag_bits & 1,
                    "ZIP links/special files/encryption",
                )
                _require(
                    entry.compress_type in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED} and entry.file_size <= MAX_ENTRY,
                    "ZIP compression/member bound",
                )
                total += entry.file_size
                _require(total <= MAX_TOTAL, "ZIP total exceeds 64 MiB")
                with package.open(entry) as stream:
                    data = stream.read(MAX_ENTRY + 1)
                _require(len(data) == entry.file_size and len(data) <= MAX_ENTRY, "actual ZIP inflation bound")
                parts[entry.filename] = data
            _require(parts.get("mimetype") == b"application/vnd.designcraft+zip", "native mimetype")
            meta = _json(parts["meta.json"])
            _require(
                isinstance(meta, dict) and meta.get("format") == "designcraft" and meta.get("version") == 2,
                "only native format capability 2 is reviewed",
            )
            document = _json(parts["document.json"])
            _require(isinstance(document, dict), "native document object required")
            _resources(document)
            _profile(document)
            assets = document.get("assets", {})
            _require(isinstance(assets, dict) and len(assets) <= 32, "native assets map exceeds profile")
            expected_assets = set()
            for key, asset in assets.items():
                _require(str(key).isdigit() and isinstance(asset, dict), "native asset entry")
                _require(
                    asset.get("mime") == "image/png" and asset.get("link") is None,
                    "only embedded unlinked PNG assets",
                )
                name = "assets/" + str(key) + ".png"
                _require(name in parts, "missing embedded PNG")
                validate_png_bytes(parts[name])
                expected_assets.add(name)
            _require(
                {name for name in parts if name.startswith("assets/")} == expected_assets,
                "extra/unreferenced embedded media",
            )
            if "preview.png" in parts:
                validate_png_bytes(parts["preview.png"])
            return document
    except (OSError, zipfile.BadZipFile, KeyError, RuntimeError, RecursionError) as exc:
        raise ValueError("DesignCraft admission: unreadable native package") from exc
