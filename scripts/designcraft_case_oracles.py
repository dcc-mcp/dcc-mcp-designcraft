"""Independent bounded container, image and PDF oracles for one original layout.

Adapted from the MIT DCC-MCP VectorCraft and DeckCraft acceptance examples;
these are test-only validators, not a second native application parser/runtime.
"""

from __future__ import annotations

import hashlib
import json
import stat
import zipfile
from pathlib import PurePosixPath

SOURCE_SHA256 = "a3c7da85594ac1b08d0b2b7a94fa882e1c69a18e58d2d59cd8d332441dab2d25"
TITLE = "DCC-MCP original asset layout"
WIDTH, HEIGHT = 320, 200
MAX_PIXEL_MAE = 2.0


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def bounded_zip(path):
    require(path.stat().st_size <= 32 * 1024 * 1024, "native package exceeds32MiB")
    archive = zipfile.ZipFile(path)
    try:
        members = archive.infolist()
        names = [row.filename for row in members]
        require(0 < len(members) <= 128 and len(names) == len(set(names)), "invalid package member list")
        require(sum(row.file_size for row in members) <= 64 * 1024 * 1024, "native package inflation exceeds64MiB")
        for row in members:
            part = PurePosixPath(row.filename)
            mode = row.external_attr >> 16
            require(
                not part.is_absolute()
                and ".." not in part.parts
                and "\\" not in row.orig_filename
                and not row.is_dir()
                and not stat.S_ISLNK(mode)
                and (stat.S_IFMT(mode) in {0, stat.S_IFREG}),
                "nonregular or unsafe native package member",
            )
            require(row.file_size <= 16 * 1024 * 1024 and not row.flag_bits & 1, "large/encrypted package member")
        return archive
    except BaseException:
        archive.close()
        raise


def inspect_native(path):
    with bounded_zip(path) as archive:
        require(archive.read("mimetype") == b"application/vnd.designcraft+zip", "native MIME differs")
        meta = json.loads(archive.read("meta.json"))
        require(
            meta.get("format") == "designcraft" and type(meta.get("version")) is int and meta["version"] == 2,
            "native format/version differs",
        )
        document = json.loads(archive.read("document.json"))
        require(document["title"] == TITLE, "authored native title differs")
        settings = document["settings"]
        require(
            [settings["pageWidth"], settings["pageHeight"], settings["facingPages"]] == [WIDTH, HEIGHT, False],
            "native page settings differ",
        )
        spreads = document["spreads"]
        require(len(spreads) == 1 and len(spreads[0]["pages"]) == 1, "one native spread/page required")
        page = spreads[0]["pages"][0]
        require([page["width"], page["height"], page["x"]] == [WIDTH, HEIGHT, 0], "native page geometry differs")
        items = spreads[0]["items"]
        require(len(items) == 1 and items[0]["content"]["type"] == "graphic", "one authored graphic frame required")
        graphic = items[0]["content"]
        assets = document["assets"]
        require(isinstance(assets, dict) and len(assets) == 1, "one embedded asset required")
        asset_id = str(graphic["asset"])
        asset = assets[asset_id]
        require(asset["mime"] == "image/png" and asset.get("link") is None, "PNG must be embedded without link")
        require(asset["pixels"] == [WIDTH, HEIGHT], "native PNG dimensions differ")
        embedded = archive.read(f"assets/{asset_id}.png")
        require(digest(embedded) == SOURCE_SHA256, "native embedded producer PNG bytes differ")
        require(
            set(archive.namelist())
            <= {"mimetype", "meta.json", "document.json", "preview.png", f"assets/{asset_id}.png"},
            "native case must not retain unrelated resource members",
        )
        require(
            not document.get("dataMerge") and not document.get("hyperlinks") and not document.get("xml"),
            "native layout acquired unrelated external data",
        )
        return {
            "format": "designcraft",
            "version": 2,
            "generator": meta["generator"],
            "title": TITLE,
            "page_size_points": [WIDTH, HEIGHT],
            "page_count": 1,
            "frame_count": 1,
            "embedded_png_sha256": SOURCE_SHA256,
            "asset_id": asset_id,
            "linked_asset": False,
            "document_json_sha256": digest(archive.read("document.json")),
        }


def inspect_png(path, source):
    from PIL import Image, ImageChops, ImageStat

    with Image.open(path) as rendered, Image.open(source) as original:
        require(
            rendered.format == "PNG" and rendered.size == original.size == (WIDTH, HEIGHT),
            "rendered layout dimensions differ",
        )
        rgba = rendered.convert("RGBA")
        require(rgba.getextrema()[3] == (255, 255), "original layout requires opaque output")
        difference = ImageChops.difference(rendered.convert("RGB"), original.convert("RGB"))
        means = ImageStat.Stat(difference).mean
        mae = sum(means) / 3
        require(mae <= MAX_PIXEL_MAE, "full-frame layout/source pixel MAE exceeds predeclared2")
        return {
            "size": [WIDTH, HEIGHT],
            "mode": rendered.mode,
            "metadata_keys": sorted(rendered.info),
            "full_frame_rgb_mae": mae,
            "mae_ceiling": MAX_PIXEL_MAE,
            "decoded_rgb_sha256": digest(rendered.convert("RGB").tobytes()),
            "icc_ocio_equivalence_verified": False,
        }


def inspect_pdf(path, source):
    from PIL import Image
    from pypdf import PdfReader

    require(path.stat().st_size <= 32 * 1024 * 1024, "PDF exceeds32MiB")
    reader = PdfReader(path)
    require(not reader.is_encrypted and len(reader.pages) == 1, "one unencrypted PDF page required")
    page = reader.pages[0]
    require([float(value) for value in page.mediabox] == [0, 0, WIDTH, HEIGHT], "PDF MediaBox differs")
    require(int(page.get("/Rotate", 0)) % 360 == 0, "PDF page unexpectedly rotated")
    with Image.open(source) as original:
        rgb = original.convert("RGB").tobytes()
    seen, images = set(), []

    def visit(resources, depth=0):
        require(depth <= 8, "PDF form nesting exceeds oracle bounds")
        resources = resources.get_object() if hasattr(resources, "get_object") else resources
        objects = resources.get("/XObject", {})
        objects = objects.get_object() if hasattr(objects, "get_object") else objects
        for name, reference in objects.items():
            identity = (getattr(reference, "idnum", None), getattr(reference, "generation", None))
            if identity in seen and identity[0] is not None:
                continue
            seen.add(identity)
            require(len(seen) <= 128, "PDF object graph exceeds oracle bounds")
            obj = reference.get_object()
            if obj.get("/Subtype") == "/Form":
                visit(obj.get("/Resources", {}), depth + 1)
            elif obj.get("/Subtype") == "/Image":
                require(
                    int(obj["/Width"]) * int(obj["/Height"]) <= WIDTH * HEIGHT * 4, "PDF image exceeds original profile"
                )
                images.append((str(name), obj))

    visit(page.get("/Resources", {}))
    matches = []
    for name, image in images:
        if (
            image.get("/ColorSpace") == "/DeviceRGB"
            and image.get("/BitsPerComponent") == 8
            and [image.get("/Width"), image.get("/Height")] == [WIDTH, HEIGHT]
        ):
            data = image.get_data()
            if data == rgb:
                matches.append(name)
    require(len(matches) == 1, "PDF must retain one exact original DeviceRGB image plane")
    return {
        "pages": 1,
        "media_box_points": [0, 0, WIDTH, HEIGHT],
        "source_rgb_sha256": digest(rgb),
        "exact_source_image_xobject": matches[0],
        "pdfa_pdfx_print_color_verified": False,
    }
