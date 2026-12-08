"""Read-only CLI discovery; hints are locations, never executable provenance."""

from __future__ import annotations

import json
import os
import shutil
import stat
import sys
from pathlib import Path


def _manifest_flags() -> int | None:
    """Descriptor flags that reject a final symlink and cannot block on a FIFO."""
    nofollow = getattr(os, "O_NOFOLLOW", None)
    nonblock = getattr(os, "O_NONBLOCK", None)
    if nofollow is None or nonblock is None:
        return None
    return os.O_RDONLY | nofollow | nonblock


def _read_manifest(path: Path) -> dict:
    # Skip discovery entirely on platforms that cannot provide both guarantees:
    # a best-effort open without them would reintroduce symlink/FIFO exposure.
    flags = _manifest_flags()
    if flags is None:
        raise ValueError("Launcher manifest discovery requires O_NOFOLLOW and O_NONBLOCK")
    descriptor = os.open(path, flags)
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 1024 * 1024:
            raise ValueError("Launcher manifest must be a bounded regular file")
        with os.fdopen(descriptor, "rb", closefd=False) as source:
            data = source.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise ValueError("Launcher manifest exceeded its byte bound")
        result = json.loads(data)
        if not isinstance(result, dict):
            raise ValueError("Launcher manifest must be an object")
        return result
    finally:
        os.close(descriptor)


def _executable(path: Path) -> Path:
    path = path.expanduser().resolve(strict=True)
    if not path.is_file() or (os.name != "nt" and not os.access(path, os.X_OK)):
        raise ValueError("configured DesignCraft CLI is not an executable file")
    return path


def resolve_cli(configured: str | Path | None = None) -> tuple[Path | None, str]:
    """An invalid explicit setting fails closed rather than choosing another CLI."""
    selected = configured if configured is not None else os.environ.get("DESIGNCRAFT_CLI")
    if selected is not None:
        if not str(selected).strip():
            raise ValueError("DESIGNCRAFT_CLI must not be empty")
        return _executable(Path(selected)), "constructor" if configured is not None else "environment"
    found = shutil.which("designcraft-cli")
    if found:
        return _executable(Path(found)), "PATH"
    # Official Launcher hints are deliberately bounded and do not install/update.
    for directory in _launcher_directories():
        path = directory / "installed.json"
        try:
            location = _read_manifest(path)["apps"]["designcraft"]["path"]
            if not isinstance(location, str) or not Path(location).is_absolute():
                continue
            recorded = Path(location)
            if recorded.suffix.lower() == ".app":
                continue  # A desktop app bundle does not prove a separate CLI.
            if recorded.name.lower() in {"designcraft", "designcraft.exe"}:
                roots = [recorded.parent]
            elif recorded.is_dir():
                roots = [recorded / "bin", recorded]
            else:
                roots = []
            for root in roots:
                for name in ("designcraft-cli.exe", "designcraft-cli"):
                    try:
                        return _executable(root / name), "Launcher hint"
                    except (OSError, ValueError):
                        continue
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            continue
    candidates = []
    if os.name == "nt":
        candidates.append(Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "DesignCraft/designcraft-cli.exe")
    elif sys.platform != "darwin":
        candidates.extend((Path("/usr/bin/designcraft-cli"), Path("/usr/local/bin/designcraft-cli")))
    for candidate in candidates:
        try:
            return _executable(candidate), "platform hint"
        except (OSError, ValueError):
            continue
    return None, "not found"


def _launcher_directories() -> list[Path]:
    home = Path.home()
    configured = os.environ.get("ARTCRAFT_LAUNCHER_DATA_DIR")
    roots = [Path(configured)] if configured and Path(configured).is_absolute() else []
    if sys.platform == "win32":
        roots.append(Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local")) / "ArtCraft Launcher")
    elif sys.platform == "darwin":
        roots.append(home / "Library/Application Support/ArtCraft Launcher")
    else:
        roots.extend(
            [
                Path(os.environ.get("XDG_DATA_HOME", home / ".local/share")) / "artcraft-launcher",
                home / ".var/app/ai.storyteller.artcraft-launcher/data/artcraft-launcher",
            ]
        )
    return list(dict.fromkeys(roots))
