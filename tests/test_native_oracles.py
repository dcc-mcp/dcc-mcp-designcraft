import copy
import io
import json
import os
import sys
import tarfile
import types
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import designcraft_case_oracles as oracle
import fetch_qualification_runtime as fetch
import native_acceptance as case


def fixture_package(tmp_path, monkeypatch, mutation=None, extra=None):
    original = b"original generated image placeholder"
    monkeypatch.setattr(oracle, "SOURCE_SHA256", oracle.digest(original))
    document = {
        "title": oracle.TITLE,
        "settings": {"pageWidth": 320, "pageHeight": 200, "facingPages": False},
        "spreads": [
            {"pages": [{"width": 320, "height": 200, "x": 0}], "items": [{"content": {"type": "graphic", "asset": 7}}]}
        ],
        "assets": {"7": {"mime": "image/png", "pixels": [320, 200]}},
    }
    if mutation:
        mutation(document)
    path = tmp_path / "case.designcraft"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/vnd.designcraft+zip")
        archive.writestr("meta.json", json.dumps({"format": "designcraft", "version": 2, "generator": "synthetic"}))
        archive.writestr("document.json", json.dumps(document))
        archive.writestr("assets/7.png", original)
        if extra:
            archive.writestr(*extra)
    return path


def test_independent_native_oracle_checks_authored_geometry_and_exact_embedding(tmp_path, monkeypatch):
    path = fixture_package(tmp_path, monkeypatch)
    result = oracle.inspect_native(path)
    assert result["page_size_points"] == [320, 200]
    assert result["embedded_png_sha256"] == oracle.digest(b"original generated image placeholder")
    assert result["linked_asset"] is False


@pytest.mark.parametrize(
    "mutation",
    [
        lambda doc: doc["settings"].update(pageWidth=640),
        lambda doc: doc["assets"]["7"].update(link="/secret/other.png"),
        lambda doc: doc["assets"]["7"].update(mime="image/svg+xml"),
        lambda doc: doc["assets"]["7"].update(pixels=[300, 200]),
        lambda doc: doc.update(dataMerge={"source": "/secret/table.csv"}),
        lambda doc: doc.update(xml={"dtd": "file:///secret/data"}),
        lambda doc: doc["spreads"][0]["items"].append(copy.deepcopy(doc["spreads"][0]["items"][0])),
    ],
)
def test_native_oracle_rejects_semantically_wrong_same_container(tmp_path, monkeypatch, mutation):
    with pytest.raises(ValueError):
        oracle.inspect_native(fixture_package(tmp_path, monkeypatch, mutation))


@pytest.mark.parametrize("name", ["../other", "/etc/other", "assets\\other"])
def test_native_zip_oracle_rejects_path_escape(tmp_path, monkeypatch, name):
    path = fixture_package(tmp_path, monkeypatch, extra=(name.replace("\\", "/"), b"bad"))
    if "\\" in name:
        path.write_bytes(path.read_bytes().replace(name.replace("\\", "/").encode(), name.encode()))
    with pytest.raises(ValueError, match="unsafe"):
        oracle.inspect_native(path)


def test_runtime_provenance_rejects_correct_tag_but_different_executable():
    receipt = {
        "repository": "storytold/designcraft",
        "tag": case.SOURCE_TAG,
        "source_commit": case.SOURCE_COMMIT,
        "cli_sha256": "a" * 64,
    }
    with pytest.raises(ValueError, match="fixed audited"):
        case.validate_runtime_provenance(receipt, "a" * 64)


@pytest.mark.parametrize("diagnostic_fails", [False, True])
def test_native_phase_retains_raw_error_before_assertion_and_separate_cleanup(tmp_path, monkeypatch, diagnostic_fails):
    native_error = {"isError": True, "content": [{"type": "text", "text": "native failed"}]}
    tool = "save_document" if diagnostic_fails else "new_document"

    class Server:
        def __init__(self, **kwargs):
            self.native = types.SimpleNamespace(server_info={"name": "designcraft"}, state="ready")
            self.native.workspace = types.SimpleNamespace(private=tmp_path / "owned" / ".native-child")
            self.input_receipts = []
            self.instance_id = "synthetic-test-instance"

        def start(self, **kwargs):
            return types.SimpleNamespace(port=None, mcp_url=lambda: "http://unused")

        def stop(self):
            raise ValueError("cleanup failed too")

    class Client:
        counter = 0

        def __init__(self, _url):
            pass

        def request(self, method, _params, **kwargs):
            return {"serverInfo": {"name": "dcc-mcp-designcraft"}}

        def tools(self):
            return [{"name": "native_tools"}, {"name": "native_call"}]

        def call(self, name, _arguments):
            if name == "load_skill":
                return {"loaded": True}
            if name == "native_tools":
                return {"tools": [{"name": tool}]}
            raise RuntimeError(native_error)

    module = types.ModuleType("dcc_mcp_designcraft")
    module.DesignCraftMcpServer = Server
    monkeypatch.setitem(sys.modules, "dcc_mcp_designcraft", module)
    monkeypatch.setattr(case, "McpClient", Client)
    if diagnostic_fails:

        def failed_diagnostic(*_args):
            raise ValueError("diagnostic source unavailable")

        monkeypatch.setattr(case, "preserve_unadmitted_output", failed_diagnostic)
    report = {"checks": [], "phases": []}
    with pytest.raises(RuntimeError) as error:
        case.phase(types.SimpleNamespace(designcraft_cli="unused"), tmp_path / "owned", {}, [(tool, {})], report)
    assert error.value.args[0] == native_error
    phase = report["phases"][0]
    assert phase["steps"][0]["error"]["mcp_response"] == native_error
    assert phase["cleanup_error"]["message"] == "cleanup failed too"
    assert not phase["passed"]
    if diagnostic_fails:
        assert phase["diagnostic_error"]["message"] == "diagnostic source unavailable"
        assert "unadmitted_diagnostic" not in phase


def test_tar_extraction_copies_only_one_regular_cli_without_executing(tmp_path):
    archive = tmp_path / "official.tar.gz"
    with tarfile.open(archive, "w:gz") as bundle:
        info = tarfile.TarInfo("official/bin/designcraft-cli")
        info.size = 3
        bundle.addfile(info, io.BytesIO(b"ELF"))
        other = tarfile.TarInfo("official/app")
        other.size = 5
        bundle.addfile(other, io.BytesIO(b"other"))
    output = tmp_path / "runtime"
    output.mkdir()
    cli, member = fetch.extract_cli(archive, output, "designcraft")
    assert cli.read_bytes() == b"ELF" and member == "official/bin/designcraft-cli"
    assert [path.name for path in output.iterdir()] == ["designcraft-cli"]


@pytest.mark.skipif(os.name != "posix", reason="diagnostic no-follow copying requires POSIX")
def test_failed_owned_blob_is_opaque_diagnostic_not_a_successful_project(tmp_path):
    private = tmp_path / ".owned-native"
    private.mkdir()
    original = b"raw native output rejected by admission"
    (private / "handoff.designcraft").write_bytes(original)
    receipt = case.preserve_unadmitted_output(
        tmp_path, private, {"tool": "save_document", "arguments": {"path": "handoff.designcraft"}}
    )
    assert receipt["unadmitted"] and not receipt["format_verified"] and not receipt["native_publication_succeeded"]
    assert receipt["path"].endswith(".bin") and receipt["sha256"] == oracle.digest(original)
    assert (tmp_path / receipt["path"]).read_bytes() == original
    assert not (tmp_path / "handoff.designcraft").exists()
    assert (private / "handoff.designcraft").read_bytes() == original


@pytest.mark.skipif(os.name != "posix", reason="diagnostic no-follow copying requires POSIX")
@pytest.mark.parametrize("failure", ["symlink", "oversize", "missing"])
def test_diagnostic_source_refuses_unowned_or_unbounded_inputs(tmp_path, monkeypatch, failure):
    private = tmp_path / ".owned-native"
    private.mkdir()
    source = private / "handoff.designcraft"
    if failure == "symlink":
        outside = tmp_path / "outside"
        outside.write_bytes(b"not diagnostic input")
        source.symlink_to(outside)
    elif failure == "oversize":
        source.write_bytes(b"12345")
        monkeypatch.setattr(case, "MAX_DIAGNOSTIC_BYTES", 4)
    with pytest.raises((ValueError, OSError)):
        case.preserve_unadmitted_output(
            tmp_path, private, {"tool": "save_document", "arguments": {"path": "handoff.designcraft"}}
        )
    assert not (tmp_path / "diagnostics").exists()


def test_diagnostic_copy_never_sweeps_inputs_or_accepts_path_traversal(tmp_path):
    assert case.preserve_unadmitted_output(tmp_path, None, {"tool": "new_document", "arguments": {}}) is None
    assert (
        case.preserve_unadmitted_output(tmp_path, None, {"tool": "save_document", "arguments": {}, "passed": True})
        is None
    )
    with pytest.raises(ValueError, match="basename"):
        case.preserve_unadmitted_output(
            tmp_path, None, {"tool": "save_document", "arguments": {"path": "../unowned.designcraft"}}
        )
    assert (
        case.preserve_unadmitted_output(
            tmp_path, None, {"tool": "export_png", "arguments": {"path": "original.png"}}, {"original.png"}
        )
        is None
    )
    with pytest.raises(ValueError, match="extension"):
        case.preserve_unadmitted_output(
            tmp_path, None, {"tool": "save_document", "arguments": {"path": "original.png"}}
        )


def test_png_oracle_uses_complete_frame_and_fixed_error_ceiling(tmp_path):
    image = pytest.importorskip("PIL.Image")
    original, output = tmp_path / "source.png", tmp_path / "output.png"
    image.new("RGB", (320, 200), (36, 120, 229)).save(original)
    image.new("RGB", (320, 200), (36, 120, 229)).save(output)
    assert oracle.inspect_png(output, original)["full_frame_rgb_mae"] == 0
    image.new("RGB", (320, 200), (39, 123, 232)).save(output)
    with pytest.raises(ValueError, match="MAE"):
        oracle.inspect_png(output, original)


def test_pdf_oracle_dereferences_resources_and_rejects_same_size_wrong_plane(tmp_path):
    image = pytest.importorskip("PIL.Image")
    pypdf = pytest.importorskip("pypdf")
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject

    original = tmp_path / "source.png"
    rgb = image.new("RGB", (320, 200), (36, 120, 229))
    rgb.save(original)

    def write_pdf(path, data):
        writer = pypdf.PdfWriter()
        page = writer.add_blank_page(width=320, height=200)
        embedded = DecodedStreamObject()
        embedded.set_data(data)
        for key, value in {"/Type": "/XObject", "/Subtype": "/Image", "/ColorSpace": "/DeviceRGB"}.items():
            embedded[NameObject(key)] = NameObject(value)
        for key, value in {"/Width": 320, "/Height": 200, "/BitsPerComponent": 8}.items():
            embedded[NameObject(key)] = NumberObject(value)
        objects = DictionaryObject({NameObject("/Original"): writer._add_object(embedded)})
        resources = DictionaryObject({NameObject("/XObject"): writer._add_object(objects)})
        page[NameObject("/Resources")] = writer._add_object(resources)
        writer.write(path)

    output = tmp_path / "layout.pdf"
    write_pdf(output, rgb.tobytes())
    assert oracle.inspect_pdf(output, original)["exact_source_image_xobject"] == "/Original"
    write_pdf(output, b"\0" * len(rgb.tobytes()))
    with pytest.raises(ValueError, match="exact original"):
        oracle.inspect_pdf(output, original)
