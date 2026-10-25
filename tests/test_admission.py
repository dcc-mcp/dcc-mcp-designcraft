import hashlib
import json
import struct
import zipfile
import zlib
from pathlib import Path

import pytest

from dcc_mcp_designcraft.admission import MAX_EMBED_PNG, validate_document_input, validate_png_bytes, validate_png_input


def png(width=2, height=2, *, compressed=None):
    def chunk(kind, value):
        return struct.pack(">I", len(value)) + kind + value + struct.pack(">I", zlib.crc32(kind + value) & 0xFFFFFFFF)

    pixels = b"".join(b"\0" + bytes([30, 80, 160, 255]) * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", compressed if compressed is not None else zlib.compress(pixels))
        + chunk(b"IEND", b"")
    )


def document():
    return {
        "settings": {"pageWidth": 320, "pageHeight": 200, "facingPages": False},
        "spreads": [{"pages": [{"width": 320, "height": 200}], "items": []}],
        "parents": [],
        "stories": {},
        "assets": {"4": {"id": 4, "name": "badge.png", "mime": "image/png", "pixels": [2, 2]}},
    }


def package(tmp_path, value=None, *, meta=None, extra=None):
    target = tmp_path / "input.designcraft"
    with zipfile.ZipFile(target, "w") as archive:
        archive.writestr("mimetype", b"application/vnd.designcraft+zip")
        archive.writestr("meta.json", json.dumps(meta if meta is not None else {"format": "designcraft", "version": 2}))
        archive.writestr("document.json", json.dumps(value if value is not None else document()))
        archive.writestr("assets/4.png", png())
        if extra:
            archive.writestr(*extra)
    return target


def test_png_and_self_contained_native_document_are_admitted_without_a_host(tmp_path):
    assert validate_png_bytes(png()) == (2, 2)
    assert validate_document_input(package(tmp_path))["assets"]["4"]["mime"] == "image/png"


def insert_png_chunk(data, kind, payload, *, before_idat=True):
    offset = 8
    while offset < len(data):
        length, name = struct.unpack(">I4s", data[offset : offset + 8])
        if name == (b"IDAT" if before_idat else b"IEND"):
            chunk = struct.pack(">I", len(payload)) + kind + payload
            chunk += struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
            return data[:offset] + chunk + data[offset:]
        offset += length + 12
    raise AssertionError("fixture PNG lacks insertion point")


def test_exact_qualified_showcase_png_with_text_metadata_is_admitted_unchanged(tmp_path):
    source = Path(__file__).parent / "fixtures/vectorcraft-badge-rgb.png"
    original = source.read_bytes()
    expected_sha = "a3c7da85594ac1b08d0b2b7a94fa882e1c69a18e58d2d59cd8d332441dab2d25"
    assert hashlib.sha256(original).hexdigest() == expected_sha
    validate_png_input(source, maximum=MAX_EMBED_PNG)
    assert validate_png_bytes(original) == (320, 200)
    value = document()
    value["assets"]["4"]["pixels"] = [320, 200]
    target = tmp_path / "original.designcraft"
    with zipfile.ZipFile(target, "w") as archive:
        archive.writestr("mimetype", b"application/vnd.designcraft+zip")
        archive.writestr("meta.json", json.dumps({"format": "designcraft", "version": 2}))
        archive.writestr("document.json", json.dumps(value))
        archive.writestr("assets/4.png", original)
    assert validate_document_input(target)["assets"]["4"]["pixels"] == [320, 200]
    assert hashlib.sha256(source.read_bytes()).hexdigest() == expected_sha


@pytest.mark.parametrize("before_idat", [True, False])
def test_bounded_uncompressed_text_can_precede_or_follow_image_data(before_idat):
    data = insert_png_chunk(png(), b"tEXt", b"Title\0Original scene\nsecond line", before_idat=before_idat)
    assert validate_png_bytes(data) == (2, 2)


@pytest.mark.parametrize(
    "payload",
    [
        b"missing separator",
        b"\0value",
        b"a" * 80 + b"\0value",
        b" Leading\0value",
        b"Trailing \0value",
        b"Two  spaces\0value",
        b"Bad\x7f\0value",
        b"Key\0embedded\0nul",
        b"Key\0" + b"a" * 4096,
    ],
)
def test_text_keyword_value_and_chunk_bounds_are_validated(payload):
    with pytest.raises(ValueError, match="tEXt"):
        validate_png_bytes(insert_png_chunk(png(), b"tEXt", payload))


def test_text_aggregate_chunk_count_and_crc_bounds():
    data = png()
    for _ in range(5):
        data = insert_png_chunk(data, b"tEXt", b"Key\0" + b"a" * 3996)
    with pytest.raises(ValueError, match="aggregate"):
        validate_png_bytes(data)
    data = png()
    for _ in range(17):
        data = insert_png_chunk(data, b"tEXt", b"Key\0value")
    with pytest.raises(ValueError, match="aggregate"):
        validate_png_bytes(data)
    data = insert_png_chunk(png(), b"tEXt", b"Key\0value")
    where = data.index(b"Key\0value")
    data = data[:where] + b"X" + data[where + 1 :]
    with pytest.raises(ValueError, match="CRC"):
        validate_png_bytes(data)


def test_text_cannot_interrupt_idat_stream():
    data = png()
    offset = data.index(b"IDAT") - 4
    length = struct.unpack(">I", data[offset : offset + 4])[0]
    payload = data[offset + 8 : offset + 8 + length]
    first, second = payload[: len(payload) // 2], payload[len(payload) // 2 :]

    def chunk(kind, value):
        return struct.pack(">I", len(value)) + kind + value + struct.pack(">I", zlib.crc32(kind + value) & 0xFFFFFFFF)

    malformed = (
        data[:offset]
        + chunk(b"IDAT", first)
        + chunk(b"tEXt", b"Title\0scene")
        + chunk(b"IDAT", second)
        + data[offset + length + 12 :]
    )
    with pytest.raises(ValueError, match="consecutive"):
        validate_png_bytes(malformed)


@pytest.mark.parametrize("kind", [b"zTXt", b"iTXt", b"iCCP", b"eXIf"])
def test_compressed_or_unreviewed_metadata_remains_rejected(kind):
    with pytest.raises(ValueError, match="outside profile"):
        validate_png_bytes(insert_png_chunk(png(), kind, b"not admitted"))


@pytest.mark.parametrize("change", ["crc", "trailing", "too-wide", "inflated", "second-stream"])
def test_png_validation_limits_actual_inflation_and_structure(change):
    data = png()
    if change == "crc":
        data = data[:-1] + bytes([data[-1] ^ 1])
    elif change == "trailing":
        data += b"trailing"
    elif change == "too-wide":
        data = png(2001, 1)
    elif change == "inflated":
        data = png(compressed=zlib.compress(b"x" * 100000))
    else:
        data = png(compressed=zlib.compress(b"\0" * 18) + zlib.compress(b"unreviewed"))
    with pytest.raises(ValueError):
        validate_png_bytes(data)


def test_large_valid_png_is_explicitly_outside_embed_budget_before_sdk_submission(tmp_path):
    # This uncompressed PNG is valid and below the native-file8MiB limit, but
    # its base64 would exceed the SDK argument budget. Reject at input admission.
    width, height = 512, 512
    raw = b"\0" * ((width * 4 + 1) * height)
    source = tmp_path / "large.png"
    source.write_bytes(png(width, height, compressed=zlib.compress(raw, level=0)))
    validate_png_input(source)
    with pytest.raises(ValueError, match="524288-byte"):
        validate_png_input(source, maximum=MAX_EMBED_PNG)


@pytest.mark.parametrize(
    "resource", ["link", "path", "fontPath", "sourcePath", "uri", "dataMerge", "xml", "hyperlinks"]
)
def test_native_external_resources_are_refused_before_official_open(tmp_path, resource):
    value = document()
    value[resource] = {"source": "/outside/secret"}
    with pytest.raises(ValueError):
        validate_document_input(package(tmp_path, value))


def rectangle_geometry():
    return {
        "subpaths": [{"closed": True, "anchors": [{"p": point} for point in ([0, 0], [320, 0], [320, 200], [0, 200])]}]
    }


def test_v2_item_path_is_admitted_as_scoped_finite_geometry_not_a_file(tmp_path):
    value = document()
    value["spreads"][0]["items"] = [{"path": rectangle_geometry()}]
    assert validate_document_input(package(tmp_path, value))["spreads"][0]["items"][0]["path"] == rectangle_geometry()
    value["parents"] = [{"items": [{"path": rectangle_geometry()}]}]
    assert validate_document_input(package(tmp_path, value))["parents"][0]["items"][0]["path"] == rectangle_geometry()


@pytest.mark.parametrize(
    "path_value",
    [
        "/outside/image.png",
        {"path": "/outside"},
        {"subpaths": [{"anchors": [{"p": [True, 0]}]}]},
        {"subpaths": [{"anchors": [{"p": [5000, 0]}]}]},
        {"subpaths": [{"anchors": [{"p": [0, 0], "filePath": "/outside"}]}]},
        {"subpaths": [{"anchors": [{"p": [0, 0], "kind": "file"}]}]},
        {"subpaths": [{"anchors": [{"p": [0, 0]}] * 1025}]},
        {"subpaths": [{"anchors": [], "closed": "yes"}]},
        {"subpaths": [{"anchors": [{"p": {"x": 0, "y": 0}}]}]},
    ],
)
def test_item_path_cannot_hide_external_or_unbounded_json(tmp_path, path_value):
    value = document()
    value["spreads"][0]["items"] = [{"path": path_value}]
    with pytest.raises(ValueError, match="Item.path"):
        validate_document_input(package(tmp_path, value))


def test_geometry_shaped_path_is_not_globally_allowed_in_resources(tmp_path):
    value = document()
    value["assets"]["4"]["path"] = rectangle_geometry()
    with pytest.raises(ValueError, match="external/unsupported"):
        validate_document_input(package(tmp_path, value))


@pytest.mark.parametrize(
    "extra",
    [
        ("../escape", b"data"),
        ("Document Fonts/font.otf", b"data"),
        ("assets/8.svg", b"<svg/>"),
        ("assets/9.png", b"data"),
    ],
)
def test_native_unreviewed_members_never_reach_importer(tmp_path, extra):
    with pytest.raises(ValueError):
        validate_document_input(package(tmp_path, extra=extra))


def test_native_links_and_future_capabilities_are_not_treated_as_embedded_png(tmp_path):
    value = document()
    value["assets"]["4"]["link"] = "/outside/badge.png"
    with pytest.raises(ValueError):
        validate_document_input(package(tmp_path, value))
    with pytest.raises(ValueError, match="capability 2"):
        validate_document_input(package(tmp_path, meta={"format": "designcraft", "version": 4}))


def test_native_page_and_item_complexity_are_bounded(tmp_path):
    value = document()
    value["spreads"][0]["pages"].append({"width": 320, "height": 200})
    with pytest.raises(ValueError, match="single native page"):
        validate_document_input(package(tmp_path, value))
    value = document()
    value["spreads"][0]["items"] = [{}] * 129
    with pytest.raises(ValueError, match="item count"):
        validate_document_input(package(tmp_path, value))


@pytest.mark.parametrize(
    "dimension,value",
    [("width", 4000), ("height", 4000), ("width", 321), ("height", 201), ("width", False), ("height", 0)],
)
def test_actual_page_dimensions_cannot_bypass_settings_export_budget(tmp_path, dimension, value):
    # The original counterexample claimed settings320x200 while the actual
    # serde Page independently held width4000. The same native ZIP capability
    # and image remain unchanged; admission must refuse before official open.
    value_document = document()
    value_document["spreads"][0]["pages"][0][dimension] = value
    with pytest.raises(ValueError, match="actual native page geometry"):
        validate_document_input(package(tmp_path, value_document))
    assert validate_document_input(package(tmp_path))["spreads"][0]["pages"][0] == {"width": 320, "height": 200}


def test_legacy_json_and_duplicate_zip_members_are_refused(tmp_path):
    target = tmp_path / "input.designcraft"
    target.write_text(json.dumps(document()))
    with pytest.raises(ValueError):
        validate_document_input(target)
    with pytest.warns(UserWarning, match="Duplicate"):
        target = package(tmp_path, extra=("document.json", b"{}"))
    with pytest.raises(ValueError, match="duplicate ZIP"):
        validate_document_input(target)


def test_zip_inflation_is_bounded_before_content_decoding(tmp_path, monkeypatch):
    import dcc_mcp_designcraft.admission as admission

    target = package(tmp_path)
    monkeypatch.setattr(admission, "MAX_ENTRY", 8)
    with pytest.raises(ValueError, match="bound"):
        validate_document_input(target)
