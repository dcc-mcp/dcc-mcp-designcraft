import json
import os
from pathlib import Path

import pytest

from dcc_mcp_designcraft.host import _manifest_flags, _read_manifest, resolve_cli


def executable(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    path.chmod(path.stat().st_mode | 0o111)
    return path.resolve()


def test_invalid_explicit_configuration_never_falls_back(monkeypatch, tmp_path):
    found = executable(tmp_path / "path-cli")
    monkeypatch.setattr("shutil.which", lambda _: str(found))
    with pytest.raises(FileNotFoundError):
        resolve_cli(tmp_path / "missing")
    with pytest.raises(ValueError, match="empty"):
        resolve_cli("")


def test_constructor_precedes_environment_and_path(monkeypatch, tmp_path):
    selected = executable(tmp_path / "own-cli")
    monkeypatch.setenv("DESIGNCRAFT_CLI", "not-selected")
    assert resolve_cli(selected) == (selected, "constructor")


@pytest.mark.skipif(os.name != "posix", reason="launcher descriptor reads require POSIX O_NOFOLLOW/O_NONBLOCK")
def test_launcher_reads_real_bounded_apps_manifest(monkeypatch, tmp_path):
    launcher = tmp_path / "launcher"
    launcher.mkdir()
    gui = executable(tmp_path / "installed" / "designcraft.exe")
    cli = executable(gui.parent / ("designcraft-cli.exe" if os.name == "nt" else "designcraft-cli"))
    (launcher / "installed.json").write_text(json.dumps({"apps": {"designcraft": {"path": str(gui)}}}))
    monkeypatch.delenv("DESIGNCRAFT_CLI", raising=False)
    monkeypatch.setenv("ARTCRAFT_LAUNCHER_DATA_DIR", str(launcher))
    monkeypatch.setattr("shutil.which", lambda _: None)
    assert resolve_cli() == (cli, "Launcher hint")


def test_large_launcher_manifest_is_not_read(monkeypatch, tmp_path):
    launcher = tmp_path / "launcher"
    launcher.mkdir()
    (launcher / "installed.json").write_bytes(b" " * (1024 * 1024 + 1))
    monkeypatch.delenv("DESIGNCRAFT_CLI", raising=False)
    monkeypatch.setattr("shutil.which", lambda _: None)
    monkeypatch.setattr("dcc_mcp_designcraft.host._launcher_directories", lambda: [launcher])
    monkeypatch.setattr("dcc_mcp_designcraft.host._executable", lambda _: (_ for _ in ()).throw(FileNotFoundError()))
    original = Path.open

    def guarded(path, *args, **kwargs):
        assert path.name != "installed.json"
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded)
    assert resolve_cli()[0] is None


@pytest.mark.skipif(_manifest_flags() is not None, reason="exercises platforms lacking descriptor capabilities")
def test_manifest_discovery_is_skipped_when_descriptor_capabilities_are_missing(monkeypatch, tmp_path):
    launcher = tmp_path / "launcher"
    launcher.mkdir()
    gui = tmp_path / "installed" / "designcraft.exe"
    executable(gui)
    executable(gui.parent / ("designcraft-cli.exe" if os.name == "nt" else "designcraft-cli"))
    (launcher / "installed.json").write_text(json.dumps({"apps": {"designcraft": {"path": str(gui)}}}))
    monkeypatch.delenv("DESIGNCRAFT_CLI", raising=False)
    monkeypatch.setattr("shutil.which", lambda _: None)
    monkeypatch.setattr("dcc_mcp_designcraft.host._launcher_directories", lambda: [launcher])
    opened = []
    descriptor = os.open

    def guarded(path, *args, **kwargs):
        opened.append(path)
        return descriptor(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", guarded)
    assert resolve_cli()[0] is None
    assert not any(str(path).endswith("installed.json") for path in opened)


@pytest.mark.skipif(_manifest_flags() is None, reason="POSIX nonblocking/no-follow descriptor probe")
def test_fifo_and_final_symlink_launcher_hints_are_refused_without_blocking(tmp_path):
    fifo = tmp_path / "installed.json"
    os.mkfifo(fifo)
    with pytest.raises(ValueError, match="regular"):
        _read_manifest(fifo)
    target = tmp_path / "regular.json"
    target.write_text("{}")
    link = tmp_path / "linked.json"
    link.symlink_to(target)
    with pytest.raises(OSError):
        _read_manifest(link)
