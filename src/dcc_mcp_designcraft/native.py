"""Reviewed DesignCraft policy around its owned official MCP SDK session."""

from __future__ import annotations

import base64
import copy
import json
import math
import threading
from dataclasses import dataclass
from pathlib import Path

from .admission import MAX_EMBED_PNG, validate_document_input, validate_png_input
from .host import resolve_cli
from .sdk import ManagedMcpSession, NativeOutcomeUnknown, StdioMcpConfig
from .workspace import Workspace, logical_name, require_publication_support

REVIEWED_TOOLS = frozenset(
    {"inspect_document", "new_document", "open_document", "save_document", "place_image", "export_png", "execute"}
)


@dataclass(frozen=True)
class SessionConfig:
    cli: str | Path | None
    workspace: str | Path
    timeout: float = 30


def _closed(args, allowed, required=()):
    if not isinstance(args, dict) or set(args) - set(allowed) or not set(required) <= set(args):
        raise ValueError("arguments are outside the reviewed DesignCraft operation")


def _number(value, lower, upper):
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or not lower <= value <= upper
    ):
        raise ValueError("geometry is outside the finite reviewed range")


class NativeSession:
    def __init__(self, config: SessionConfig):
        self.config = config
        self._operation_lock = threading.RLock()
        self.binary, self.binary_source = resolve_cli(config.cli)
        if self.binary is None:
            raise FileNotFoundError("DesignCraft CLI not found; configure DESIGNCRAFT_CLI or cli explicitly")
        self.workspace = Workspace(Path(config.workspace))
        root = str(self.workspace.private)
        self.session = ManagedMcpSession(
            StdioMcpConfig(
                product="designcraft",
                binary=self.binary,
                args=["mcp", "--automation-read-root", root, "--automation-write-root", root],
                cwd=self.workspace.private,
                timeout=config.timeout,
            )
        )
        self._staged: set[str] = set()
        self._page_size: tuple[float, float] | None = None

    @property
    def state(self):
        return self.session.state

    @property
    def server_info(self):
        return self.session.server_info

    def list_tools(self):
        return [dict(tool, adapter_callable=tool["name"] in REVIEWED_TOOLS) for tool in self.session.list_tools()]

    def describe_tool(self, name):
        return dict(self.session.describe_tool(name), adapter_callable=name in REVIEWED_TOOLS)

    def stage_input(self, source, name=None):
        with self._operation_lock:
            if self.state not in {"new", "ready"}:
                raise RuntimeError("cannot stage input in a closed or indeterminate session")
            filename = logical_name(name if name is not None else Path(source).name)
            if Path(filename).suffix.lower() not in {".png", ".designcraft"}:
                raise ValueError("only PNG or admitted .designcraft input is reviewed")
            staged_path = self.workspace.path(filename)
            receipt = self.workspace.stage(Path(source), filename)
            try:
                if Path(filename).suffix.lower() == ".png":
                    validate_png_input(staged_path, maximum=MAX_EMBED_PNG)
                else:
                    self._validate(staged_path)
            except BaseException:
                # Validation happens after the create-new copy. A rejected
                # artifact must release the private staging name so a corrected
                # same-name file can be staged later in this session. A stage
                # failure (including a name collision) leaves existing files
                # untouched because it happens before this try block.
                self.workspace.discard(filename)
                raise
            self._staged.add(filename)
            return receipt

    @staticmethod
    def _validate(path):
        if path.suffix.lower() == ".png":
            validate_png_input(path)
        else:
            validate_document_input(path)

    def _prepare(self, name, arguments):
        if name not in REVIEWED_TOOLS:
            raise ValueError("native tool is outside the reviewed DesignCraft policy")
        if not isinstance(arguments, dict):
            raise ValueError("arguments must be an object")
        try:
            if len(json.dumps(arguments, allow_nan=False).encode()) > 1024 * 1024:
                raise ValueError("arguments exceed 1 MiB")
            args = copy.deepcopy(arguments)
        except (TypeError, OverflowError, RecursionError) as exc:
            raise ValueError("arguments must be finite bounded JSON") from exc
        output = None
        if name in {"place_image", "save_document", "export_png", "execute"} and self._page_size is None:
            raise ValueError("create or open a reviewed document before editing or exporting")
        if name != "inspect_document":
            require_publication_support()
        if name == "inspect_document":
            _closed(args, ())
        elif name == "new_document":
            _closed(
                args,
                {"width", "height", "pages", "facingPages", "margins", "title", "intent", "units"},
                {"width", "height", "pages", "facingPages", "margins"},
            )
            for key in ("width", "height"):
                _number(args[key], 1, 2000)
            if (
                args["pages"] != 1
                or isinstance(args["pages"], bool)
                or args["facingPages"] is not False
                or args["margins"] != 0
                or isinstance(args["margins"], bool)
            ):
                raise ValueError("only one nonfacing page with zero margins is reviewed")
            if args.get("intent", "web") not in {"print", "web"} or args.get("units", "points") != "points":
                raise ValueError("only points with print/web intent are reviewed")
            if "title" in args and (not isinstance(args["title"], str) or len(args["title"]) > 200):
                raise ValueError("title exceeds reviewed profile")
        elif name in {"open_document", "save_document"}:
            _closed(args, {"path"}, {"path"})
            filename = logical_name(args["path"])
            if Path(filename).suffix.lower() != ".designcraft":
                raise ValueError("only native .designcraft is reviewed")
            path = self.workspace.path(filename)
            if name == "open_document":
                if filename not in self._staged:
                    raise ValueError("open requires an explicitly staged native document")
                validate_document_input(path)
            else:
                output = filename
            args["path"] = str(path)
        elif name == "place_image":
            _closed(args, {"path", "spread", "x", "y", "width"}, {"path", "spread", "x", "y", "width"})
            filename = logical_name(args.pop("path"))
            if filename not in self._staged or Path(filename).suffix.lower() != ".png":
                raise ValueError("place_image requires an explicitly staged PNG")
            path = self.workspace.path(filename)
            validate_png_input(path, maximum=MAX_EMBED_PNG)
            if args["spread"] != 0 or isinstance(args["spread"], bool):
                raise ValueError("only spread zero is reviewed")
            for key in ("x", "y"):
                _number(args[key], 0, 2000)
            _number(args["width"], 1, 2000)
            # The official base64 alternative embeds exact staged bytes with
            # link=None, so a saved project cannot relink an old session path.
            args.update(base64=base64.b64encode(path.read_bytes()).decode("ascii"), name=filename)
        elif name == "export_png":
            _closed(args, {"path", "page", "scale"}, {"path", "page", "scale"})
            output = logical_name(args["path"])
            if Path(output).suffix.lower() != ".png" or args["page"] != 0 or isinstance(args["page"], bool):
                raise ValueError("only PNG of page zero is reviewed")
            _number(args["scale"], 0.25, 2)
            if any(size * args["scale"] > 2000 for size in self._page_size):
                raise ValueError("export dimensions exceed the reviewed 2000-pixel output bound")
            args["path"] = str(self.workspace.path(output))
        elif name == "execute":
            _closed(args, {"command", "params"}, {"command", "params"})
            if args["command"] != "file.exportPdf":
                raise ValueError("only file.exportPdf is admitted; generic commands are not")
            params = args["params"]
            _closed(params, {"path", "standard", "title"}, {"path", "standard"})
            if params["standard"] != "none":
                raise ValueError("only PDF standard none is reviewed")
            if "title" in params and (not isinstance(params["title"], str) or len(params["title"]) > 200):
                raise ValueError("PDF title exceeds reviewed profile")
            output = logical_name(params["path"])
            if Path(output).suffix.lower() != ".pdf":
                raise ValueError("PDF output requires .pdf extension")
            params["path"] = str(self.workspace.path(output))
        if output is not None and (self.workspace.path(output).exists() or (self.workspace.root / output).exists()):
            raise FileExistsError("output already exists; native edits are never replayed or overwrites permitted")
        return args, output

    def call(self, name, arguments=None):
        with self._operation_lock:
            args, output = self._prepare(name, arguments if arguments is not None else {})
            opening_size = None
            if name == "open_document":
                settings = validate_document_input(Path(args["path"]))["settings"]
                opening_size = (settings["pageWidth"], settings["pageHeight"])
            native = self.session.call(name, args)
            result = {"ok": not native.get("isError", False), "outcome": "completed", "native": native}
            if not native.get("isError"):
                if name == "new_document":
                    self._page_size = (args["width"], args["height"])
                elif opening_size is not None:
                    self._page_size = opening_size
            if output is not None and not native.get("isError"):
                try:
                    path = self.workspace.path(output)
                    if path.suffix.lower() in {".png", ".designcraft"}:
                        self._validate(path)
                    result["published"] = self.workspace.publish(output)
                except BaseException as exc:
                    self.session.invalidate("native write completed but artifact admission/publication failed")
                    raise NativeOutcomeUnknown(
                        "native write completed but publication is unknown; do not replay"
                    ) from exc
            return result

    def close(self):
        with self._operation_lock:
            self.session.close()
