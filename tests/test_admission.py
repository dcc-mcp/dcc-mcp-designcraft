import json
import struct
import zipfile
import zlib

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
