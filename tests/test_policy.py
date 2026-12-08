import base64
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from test_admission import png

from dcc_mcp_designcraft import native as module
from dcc_mcp_designcraft.native import NativeOutcomeUnknown, NativeSession, SessionConfig


@pytest.fixture
def session(tmp_path, monkeypatch):
    # Policy-only tests perform no native process or platform mutation.
    monkeypatch.setattr(module, "require_publication_support", lambda: None)
    result = NativeSession(SessionConfig(cli=sys.executable, workspace=tmp_path))
    result._page_size = (320, 200)  # Simulate a previously completed reviewed new/open.
    yield result
    result.close()


@pytest.mark.parametrize(
    "name,args",
    [
        ("execute", {"command": "file.open", "params": {"path": "/outside"}}),
        ("script_run", {}),
        ("batch", {}),
        ("new_document", {"sample": True}),
        ("open_document", {"path": "other.idml"}),
        ("save_document", {"path": "../escape.designcraft"}),
        ("export_png", {"path": "frame.jpg", "page": 0, "scale": 1}),
        ("export_png", {"path": "frame.png", "page": 1, "scale": 1}),
        ("execute", {"command": "file.exportPdf", "params": {"path": "frame.pdf", "standard": "pdfa2b"}}),
    ],
)
def test_unreviewed_operations_never_submit_native_request(session, monkeypatch, name, args):
    monkeypatch.setattr(session.session, "call", lambda *_: pytest.fail("must not submit native request"))
    with pytest.raises((ValueError, FileNotFoundError)):
        session.call(name, args)


@pytest.mark.skipif(os.name != "posix", reason="staging uses POSIX no-follow descriptor operations")
def test_rejected_png_releases_staging_name_for_same_name_retry(session, tmp_path):
    source = tmp_path / "retry.png"
    source.write_bytes(b"not a PNG")
    with pytest.raises(ValueError):
        session.stage_input(source, "retry.png")
    assert not session.workspace.path("retry.png").exists()
    assert "retry.png" not in session._staged
    source.write_bytes(png())
    receipt = session.stage_input(source, "retry.png")
    assert receipt["bytes"] > 0 and receipt["sha256"]
    assert "retry.png" in session._staged


@pytest.mark.skipif(os.name != "posix", reason="staging uses POSIX no-follow descriptor operations")
def test_failed_restage_never_removes_an_existing_staged_file(session, tmp_path):
    source = tmp_path / "original.png"
    source.write_bytes(png())
    original = session.stage_input(source, "original.png")
    with pytest.raises(FileExistsError):
        session.stage_input(source, "original.png")
    assert session.workspace.path("original.png").read_bytes() == source.read_bytes()
    assert original["sha256"]


def test_place_image_preserves_exact_bytes_without_saved_source_link(session):
    source = session.workspace.path("original.png")
    original = png()
    source.write_bytes(original)
    session._staged.add("original.png")
    arguments, output = session._prepare(
        "place_image", {"path": "original.png", "spread": 0, "x": 0, "y": 0, "width": 320}
    )
    assert output is None and "path" not in arguments
    assert arguments["name"] == "original.png" and base64.b64decode(arguments["base64"], validate=True) == original
    assert len(json.dumps(arguments).encode()) < 1024 * 1024


def test_exact_qualified_showcase_metadata_is_retained_in_official_base64_embed(session):
    from pathlib import Path

    original = (Path(__file__).parent / "fixtures/vectorcraft-badge-rgb.png").read_bytes()
    session.workspace.path("qualified.png").write_bytes(original)
    session._staged.add("qualified.png")
    arguments, output = session._prepare(
        "place_image", {"path": "qualified.png", "spread": 0, "x": 0, "y": 0, "width": 320}
    )
    assert output is None and "path" not in arguments
    assert base64.b64decode(arguments["base64"], validate=True) == original
    assert len(json.dumps(arguments).encode()) < 1024 * 1024


def test_embed_budget_is_rejected_before_a_native_call(session, monkeypatch):
    source = session.workspace.path("original.png")
    source.write_bytes(b"x" * (512 * 1024 + 1))
    session._staged.add("original.png")
    monkeypatch.setattr(session.session, "call", lambda *_: pytest.fail("oversized image cannot reach SDK"))
    with pytest.raises(ValueError, match="524288-byte"):
        session.call("place_image", {"path": "original.png", "spread": 0, "x": 0, "y": 0, "width": 320})


def test_create_open_readiness_and_scaled_output_bounds_precede_native_submission(session, monkeypatch):
    monkeypatch.setattr(session.session, "call", lambda *_: pytest.fail("inadmissible export must not reach native"))
    session._page_size = None
    with pytest.raises(ValueError, match="create or open"):
        session.call("export_png", {"path": "frame.png", "page": 0, "scale": 1})
    session._page_size = (2000, 2000)
    with pytest.raises(ValueError, match="2000-pixel"):
        session.call("export_png", {"path": "frame.png", "page": 0, "scale": 2})


def test_only_completed_new_document_establishes_export_geometry(session, monkeypatch):
    arguments = {"width": 320, "height": 200, "pages": 1, "facingPages": False, "margins": 0}
    session._page_size = None
    monkeypatch.setattr(session.session, "call", lambda *_: {"isError": True, "content": []})
    session.call("new_document", arguments)
    assert session._page_size is None
    monkeypatch.setattr(session.session, "call", lambda *_: {"isError": False, "content": []})
    session.call("new_document", arguments)
    assert session._page_size == (320, 200)


def test_completed_native_error_is_preserved_without_publication(session, monkeypatch):
    error = {"isError": True, "content": [{"type": "text", "text": "official rejection"}]}
    monkeypatch.setattr(session.session, "call", lambda *_: error)
    assert session.call("export_png", {"path": "frame.png", "page": 0, "scale": 1}) == {
        "ok": False,
        "outcome": "completed",
        "native": error,
    }


def test_invalid_completed_artifact_revokes_reuse_and_is_not_replayed(session, monkeypatch):
    calls = []

    def native(_name, args):
        calls.append(args)
        session.workspace.path("frame.png").write_bytes(b"not a PNG")
        return {"isError": False, "content": []}

    monkeypatch.setattr(session.session, "call", native)
    with pytest.raises(NativeOutcomeUnknown, match="do not replay"):
        session.call("export_png", {"path": "frame.png", "page": 0, "scale": 1})
    assert len(calls) == 1 and session.state == "indeterminate"
    assert not (session.workspace.root / "frame.png").exists()


def test_same_name_concurrent_writes_hold_policy_through_publication(session, monkeypatch):
    entered, release = Event(), Event()
    calls = []

    def native(_name, args):
        calls.append(args)
        entered.set()
        assert release.wait(3)
        session.workspace.path("frame.png").write_bytes(png())
        return {"isError": False, "content": []}

    monkeypatch.setattr(session.session, "call", native)
    monkeypatch.setattr(session.workspace, "publish", lambda name: {"path": str(session.workspace.path(name))})
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(session.call, "export_png", {"path": "frame.png", "page": 0, "scale": 1})
        assert entered.wait(3)
        second = pool.submit(session.call, "export_png", {"path": "frame.png", "page": 0, "scale": 1})
        release.set()
        first.result(timeout=3)
        with pytest.raises(FileExistsError):
            second.result(timeout=3)
    assert len(calls) == 1
