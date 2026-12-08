"""Original DesignCraft layout: CoreMCP, owned CLI, save/reopen/export and real Pdf consumer.

Adapted from MIT DCC-MCP native acceptance examples; no dependency on Craft runtime.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import stat
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path

from designcraft_case_client import McpClient
from designcraft_case_oracles import (
    HEIGHT,
    SOURCE_SHA256,
    TITLE,
    WIDTH,
    inspect_native,
    inspect_pdf,
    inspect_png,
    require,
)
from fetch_qualification_runtime import PROFILE

SOURCE_COMMIT = "dcce40fb8731213c1f8e31cdd23444995afc62ce"
SOURCE_TAG = "v0.13.0"
PDF_CLI_SHA256 = "2283260fc06a2cadc32c2836fcdd29ed2996418ab3c03291e01a3d20328d157e"
ROOT = Path(__file__).resolve().parents[1]
MAX_DIAGNOSTIC_BYTES = 16 * 1024 * 1024


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check(report, condition, label):
    report["checks"].append({"name": label, "ok": bool(condition)})
    require(condition, label)


def detail(value):
    return value["result"] if isinstance(value, dict) and "result" in value else value


def exception_receipt(exc):
    receipt = {"type": type(exc).__name__, "message": str(exc)[:1500]}
    if exc.args and isinstance(exc.args[0], dict):
        receipt["mcp_response"] = exc.args[0]
    return receipt


def preserve_unadmitted_output(workspace, private, attempt, staged_names=()):
    """Quarantine one failed owned output as opaque bytes, never publication.

    Hidden native workspaces are excluded by the artifact uploader. Preserve
    only the explicit failed output, not staged inputs or registry contents.
    This is diagnostic evidence and grants no production admission capability.
    """
    if attempt.get("passed"):
        return None
    tool, arguments = attempt["tool"], attempt["arguments"]
    if tool in {"save_document", "export_png"}:
        filename = arguments.get("path")
        extension = ".designcraft" if tool == "save_document" else ".png"
    elif tool == "execute" and arguments.get("command") == "file.exportPdf":
        filename = arguments.get("params", {}).get("path")
        extension = ".pdf"
    else:
        return None
    require(
        isinstance(filename, str)
        and filename not in {"", ".", ".."}
        and Path(filename).name == filename
        and "/" not in filename
        and "\\" not in filename,
        "diagnostic output must be the explicit logical basename",
    )
    require(Path(filename).suffix.lower() == extension, "diagnostic output extension differs from the attempted tool")
    if filename in staged_names:
        return None
    require(os.name == "posix" and hasattr(os, "O_NOFOLLOW"), "diagnostic copy requires POSIX no-follow support")
    workspace, private = Path(workspace).resolve(strict=True), Path(private)
    require(
        not private.is_symlink() and private.resolve(strict=True).parent == workspace,
        "diagnostic input must remain in the owned private child",
    )
    private_fd = os.open(private, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    source_fd = None
    try:
        source_fd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=private_fd)
        before = os.fstat(source_fd)
        require(
            stat.S_ISREG(before.st_mode) and before.st_size <= MAX_DIAGNOSTIC_BYTES,
            "diagnostic blob must be a regular file of at most16MiB",
        )
        diagnostic = workspace / "diagnostics"
        diagnostic.mkdir(mode=0o700, exist_ok=False)
        digest, count = hashlib.sha256(), 0
        diagnostic_fd = os.open(diagnostic, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            descriptor = os.open(
                "unadmitted-output.bin",
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=diagnostic_fd,
            )
            with os.fdopen(descriptor, "wb") as target:
                while block := os.read(source_fd, 1024 * 1024):
                    count += len(block)
                    require(count <= MAX_DIAGNOSTIC_BYTES, "diagnostic blob grew beyond16MiB")
                    target.write(block)
                    digest.update(block)
                target.flush()
                os.fsync(target.fileno())
        finally:
            os.close(diagnostic_fd)
        after = os.fstat(source_fd)
        require(
            before.st_size == after.st_size == count and before.st_mtime_ns == after.st_mtime_ns,
            "diagnostic source changed while read; it remains unadmitted",
        )
        return {
            "path": "diagnostics/unadmitted-output.bin",
            "original_logical_name": filename,
            "bytes": count,
            "sha256": digest.hexdigest(),
            "unadmitted": True,
            "format_verified": False,
            "native_publication_succeeded": False,
        }
    finally:
        if source_fd is not None:
            os.close(source_fd)
        os.close(private_fd)


def native_json(result):
    native = result["native"]
    require(not native.get("isError"), "native returned a tool error")
    texts = [item["text"] for item in native.get("content", []) if item.get("type") == "text"]
    require(len(texts) == 1, "native case requires one JSON text result")
    return json.loads(texts[0])


def validate_runtime_provenance(provenance, cli_sha256):
    """Bind this fixed-release qualification to its audited runtime receipt."""
    require(isinstance(provenance, dict), "runtime provenance object required")
    require(provenance.get("repository") == "storytold/designcraft", "runtime repository differs from this case")
    require(provenance.get("tag") == SOURCE_TAG, "runtime tag differs from this fixed-release case")
    require(provenance.get("source_commit") == SOURCE_COMMIT, "runtime source commit differs from this case")
    require(provenance.get("cli_sha256") == cli_sha256, "CLI differs from audited runtime provenance")
    require(cli_sha256 == PROFILE["cli_sha256"], "CLI differs from fixed audited release executable")
    for field in ("archive_sha256", "license_mit_sha256", "notice_sha256"):
        require(provenance.get(field) == PROFILE[field], "runtime source/license receipt differs: " + field)


def initialize(client, product, report):
    result = client.request(
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "designcraft-native-handoff-proof", "version": "1"},
        },
    )
    client.request("notifications/initialized", {}, notification=True)
    check(report, result["serverInfo"]["name"] == "dcc-mcp-" + product, "genuine Core MCP initialized: " + product)
    loaded = client.call("load_skill", {"skill_name": product + "-core"})
    check(report, loaded.get("loaded") is True, "packaged Skill loaded: " + product)
    names = [row["name"] for row in client.tools()]

    def name(suffix):
        matches = [item for item in names if item == suffix or item.endswith("__" + suffix)]
        require(len(matches) == 1, "one typed Core tool required: " + suffix)
        return matches[0]

    return name


def sync_source(args, report):
    from dcc_mcp_core import AssetSyncConflictError, FileAssetSyncStore

    source = args.source_image.resolve(strict=True)
    check(
        report,
        not args.source_image.is_symlink() and sha(source) == SOURCE_SHA256,
        "exact qualified VectorCraft PNG admitted",
    )
    store = FileAssetSyncStore(args.output / "asset-sync-store")
    revision = store.publish(
        source,
        channel_id="vectorcraft-designcraft",
        asset_id="badge",
        format="png",
        mime="image/png",
        expected_head_revision=0,
        metadata={"producer": "VectorCraft0.16.0", "purpose": "original interoperability acceptance example"},
    )
    manifest = revision.to_dict()
    encoded = json.dumps(manifest)
    check(
        report,
        str(source) not in encoded and str(args.output) not in encoded,
        "Core AssetSync revision manifest contains no process-local source or destination path",
    )
    check(
        report,
        revision.digest == "sha256:" + SOURCE_SHA256 and revision.revision == 1,
        "Core AssetSync created immutable revision1 with expected digest",
    )
    conflict = False
    try:
        store.publish(
            source,
            channel_id="vectorcraft-designcraft",
            asset_id="badge",
            format="png",
            mime="image/png",
            expected_head_revision=0,
        )
    except AssetSyncConflictError:
        conflict = True
    check(
        report,
        conflict and store.read_head("vectorcraft-designcraft", "badge").to_dict() == manifest,
        "stale expected revision conflicts without changing the head",
    )
    inputs = args.output / "consumer-inputs"
    inputs.mkdir(mode=0o700)
    materialized = store.materialize(revision, inputs)
    check(
        report,
        materialized.parent == inputs and sha(materialized) == SOURCE_SHA256,
        "Core materialized exact revision beneath operator-owned consumer root",
    )
    (args.output / "asset-sync-revision.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    report["asset_sync"] = {
        "revision": manifest,
        "optimistic_conflict_verified": conflict,
        "source_unchanged": sha(source) == SOURCE_SHA256,
        "materialized_sha256": sha(materialized),
    }
    return materialized


def phase(args, workspace, inputs, steps, report):
    from dcc_mcp_designcraft import DesignCraftMcpServer

    completed = []
    phase_receipt = {"workspace": workspace.name, "steps": completed, "passed": False}
    report.setdefault("phases", []).append(phase_receipt)
    workspace.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(prefix="core-registry-", dir=workspace) as registry:
        server = DesignCraftMcpServer(
            cli=str(args.designcraft_cli),
            workspace=workspace,
            input_paths=inputs,
            registry_dir=registry,
            port=0,
            enable_gateway_failover=False,
        )
        port, client = None, None
        try:
            handle = server.start(install_atexit_hook=False)
            port = handle.port
            phase_receipt.update(core_instance_id=server.instance_id, core_listener_port=port)
            client = McpClient(handle.mcp_url())
            name = initialize(client, "designcraft", report)
            raw_catalog = client.call(name("native_tools"), {})
            phase_receipt["catalog_mcp_result"] = raw_catalog
            catalog = detail(raw_catalog)
            phase_receipt.update(native_identity=server.native.server_info, input_receipts=server.input_receipts)
            available = {row["name"] for row in catalog["tools"]}
            check(report, {tool for tool, _ in steps} <= available, "live installed schemas cover this phase")
            for tool, arguments in steps:
                attempt = {"tool": tool, "arguments": arguments}
                completed.append(attempt)
                try:
                    raw = client.call(name("native_call"), {"name": tool, "arguments": arguments})
                    attempt["mcp_result"] = raw
                    result = detail(raw)
                    attempt["result"] = result
                    check(
                        report,
                        result.get("ok") is True and result.get("outcome") == "completed",
                        "native completed: " + tool,
                    )
                    native_json(result)
                    if "published" in result:
                        receipt = result["published"]
                        path = Path(receipt["path"])
                        check(
                            report,
                            path.parent == workspace and not path.is_symlink(),
                            "publication remains under owned output root",
                        )
                        check(
                            report,
                            sha(path) == receipt["sha256"] and path.stat().st_size == receipt["bytes"],
                            "published output bytes match native adapter receipt",
                        )
                    attempt["passed"] = True
                except BaseException as exc:
                    attempt["error"] = exception_receipt(exc)
                    raise
            phase_receipt["passed"] = True
        except BaseException as exc:
            phase_receipt["error"] = exception_receipt(exc)
            if completed and completed[-1]["tool"] in {"save_document", "export_png", "execute"}:
                try:
                    diagnostic = preserve_unadmitted_output(
                        workspace,
                        server.native.workspace.private,
                        completed[-1],
                        {Path(receipt["path"]).name for receipt in server.input_receipts},
                    )
                    if diagnostic is not None:
                        phase_receipt["unadmitted_diagnostic"] = diagnostic
                except BaseException as diagnostic_error:
                    phase_receipt["diagnostic_error"] = exception_receipt(diagnostic_error)
            raise
        finally:
            primary_failure = sys.exc_info()[0] is not None
            if client is not None:
                phase_receipt["mcp_requests"] = client.counter
            try:
                server.stop()
                check(report, server.native.state == "closed", "owned native MCP session closed")
                if port is not None:
                    with socket.socket() as probe:
                        check(report, probe.connect_ex(("127.0.0.1", port)) != 0, "owned Core MCP listener closed")
            except BaseException as exc:
                phase_receipt["passed"] = False
                phase_receipt["cleanup_error"] = exception_receipt(exc)
                report.setdefault("cleanup_errors", []).append(phase_receipt["cleanup_error"])
                if not primary_failure:
                    raise


def consume_pdf(args, pdf, report):
    if args.pdfcraft_cli is None:
        report["pdfcraft_consumer"] = {"completed": False, "reason": "no explicit audited PdfCraft CLI supplied"}
        return
    from dcc_mcp_pdfcraft import PdfCraftMcpServer

    consumer = {"completed": False, "attempts": []}
    report["pdfcraft_consumer"] = consumer
    output = args.output / "pdfcraft-consumer"
    output.mkdir(mode=0o700)
    preview = output / "designcraft-readback.png"
    before = sha(pdf)
    consumer["input_pdf_sha256"] = before
    with tempfile.TemporaryDirectory(prefix="core-registry-", dir=output) as registry:
        server = PdfCraftMcpServer(
            cli_binary=str(args.pdfcraft_cli),
            root=str(args.output),
            registry_dir=registry,
            port=0,
            gateway_port=0,
            enable_gateway_failover=False,
            enable_file_logging=False,
            enable_job_persistence=False,
            enable_telemetry=False,
            enable_checkpoint_persistence=False,
            enable_checkpoint_tools=False,
        )
        port, client = None, None
        try:
            handle = server.start(install_atexit_hook=False)
            port = handle.port
            client = McpClient(handle.mcp_url())
            name = initialize(client, "pdfcraft", report)
            steps = [
                {"tool": "doc_open", "args": {"path": str(pdf)}},
                {"tool": "doc_info", "args": {"doc": 1}},
                {"tool": "page_render", "args": {"doc": 1, "page": 1, "dpi": 72}, "out": str(preview)},
                {"tool": "doc_close", "args": {"doc": 1}},
            ]
            attempt = {"tool": "execute_pdfcraft_batch", "arguments": {"steps": steps}}
            consumer["attempts"].append(attempt)
            try:
                raw = client.call(name("execute_pdfcraft_batch"), {"steps": steps})
                attempt["mcp_result"] = raw
                result = detail(raw)
                attempt["result"] = result
                consumer["result"] = result
            except BaseException as exc:
                attempt["error"] = exception_receipt(exc)
                raise
            check(report, len(result["steps"]) == 4, "actual PdfCraft native open/info/render/close completed")
            pages = result["steps"][1].get("pages")
            check(
                report, isinstance(pages, list) and len(pages) == 1, "actual PdfCraft doc_info reports one layout page"
            )
            check(
                report,
                len(result["outputs"]) == 1 and sha(preview) == result["outputs"][0]["sha256"],
                "PdfCraft render matches publication receipt",
            )
            consumer["preview"] = inspect_png(preview, args.source_image)
            consumer.update(completed=True, native_steps=4)
        except BaseException as exc:
            consumer["error"] = exception_receipt(exc)
            raise
        finally:
            primary_failure = sys.exc_info()[0] is not None
            if client is not None:
                consumer["mcp_requests"] = client.counter
            try:
                server.stop()
                if port is not None:
                    with socket.socket() as probe:
                        check(report, probe.connect_ex(("127.0.0.1", port)) != 0, "PdfCraft Core listener closed")
            except BaseException as exc:
                consumer["completed"] = False
                consumer["cleanup_error"] = exception_receipt(exc)
                report.setdefault("cleanup_errors", []).append(consumer["cleanup_error"])
                if not primary_failure:
                    raise
    check(report, sha(pdf) == before, "real PdfCraft consumption leaves exported DesignCraft PDF unchanged")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--designcraft-cli", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source-image", type=Path, required=True)
    parser.add_argument("--runtime-provenance", type=Path, required=True)
    parser.add_argument("--pdfcraft-cli", type=Path, required=True)
    args = parser.parse_args(argv)
    require(os.name == "posix", "native write qualification requires POSIX publication")
    args.designcraft_cli = args.designcraft_cli.resolve(strict=True)
    args.pdfcraft_cli = args.pdfcraft_cli.resolve(strict=True)
    args.source_image = args.source_image.resolve(strict=True)
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=False, mode=0o700)
    report = {
        "passed": False,
        "checks": [],
        "phases": [],
        "transport": "Core MCP HTTP -> packaged Skill -> official SDK -> owned headless CLI",
        "sample_label": "Original interoperability acceptance example, not final promotional artwork",
        "case_source": {"repository": "storytold/designcraft", "tag": SOURCE_TAG, "commit": SOURCE_COMMIT},
        "runtime_cli_sha256": sha(args.designcraft_cli),
        "pdfcraft_cli_sha256": sha(args.pdfcraft_cli),
        "source_image_sha256": SOURCE_SHA256,
        "versions": {name: version(name) for name in ("dcc-mcp-core", "dcc-mcp-designcraft", "mcp")},
        "gui_verified": False,
        "indesign_binary_compatibility_verified": False,
        "icc_ocio_equivalence_verified": False,
        "publisher_created_or_package_uploaded": False,
    }
    try:
        check(
            report,
            report["pdfcraft_cli_sha256"] == PDF_CLI_SHA256,
            "existing PdfCraft0.13.0 consumer executable matches its independently pinned hash",
        )
        provenance = json.loads(args.runtime_provenance.read_text(encoding="utf-8"))
        validate_runtime_provenance(provenance, report["runtime_cli_sha256"])
        report["runtime_provenance"] = provenance
        check(report, True, "exact official release executable, source and license provenance matched")
        materialized = sync_source(args, report)
        create = args.output / "create"
        phase(
            args,
            create,
            {"vectorcraft.png": materialized},
            [
                (
                    "new_document",
                    {"width": WIDTH, "height": HEIGHT, "pages": 1, "facingPages": False, "margins": 0, "title": TITLE},
                ),
                ("place_image", {"path": "vectorcraft.png", "spread": 0, "x": 0, "y": 0, "width": WIDTH}),
                ("inspect_document", {}),
                ("save_document", {"path": "handoff.designcraft"}),
                ("export_png", {"path": "layout.png", "page": 0, "scale": 1}),
                (
                    "execute",
                    {"command": "file.exportPdf", "params": {"path": "layout.pdf", "standard": "none", "title": TITLE}},
                ),
            ],
            report,
        )
        report["created_native"] = inspect_native(create / "handoff.designcraft")
        report["created_png"] = inspect_png(create / "layout.png", args.source_image)
        report["created_pdf"] = inspect_pdf(create / "layout.pdf", args.source_image)
        check(report, True, "original native container, full-frame PNG and exact PDF RGB plane oracles passed")
        project = create / "handoff.designcraft"
        project_before = sha(project)
        reopened = args.output / "reopen"
        phase(
            args,
            reopened,
            {"handoff.designcraft": project},
            [
                ("open_document", {"path": "handoff.designcraft"}),
                ("inspect_document", {}),
                ("save_document", {"path": "reopened.designcraft"}),
                ("export_png", {"path": "reopened.png", "page": 0, "scale": 1}),
                (
                    "execute",
                    {
                        "command": "file.exportPdf",
                        "params": {"path": "reopened.pdf", "standard": "none", "title": TITLE},
                    },
                ),
            ],
            report,
        )
        report["reopened_native"] = inspect_native(reopened / "reopened.designcraft")
        report["reopened_png"] = inspect_png(reopened / "reopened.png", args.source_image)
        report["reopened_pdf"] = inspect_pdf(reopened / "reopened.pdf", args.source_image)
        check(report, sha(project) == project_before, "fresh reopening leaves original saved project bytes unchanged")
        check(
            report,
            sha(create / "layout.png") == sha(reopened / "reopened.png"),
            "fresh reopen PNG is byte-identical to pre-save-state export",
        )
        consume_pdf(args, reopened / "reopened.pdf", report)
        check(
            report,
            sha(args.source_image) == sha(materialized) == SOURCE_SHA256,
            "original and Core materialized producer PNG remain unchanged",
        )
        report["native_designcraft_steps"] = sum(len(item["steps"]) for item in report["phases"])
        report["artifacts"] = [
            {"path": str(path.relative_to(args.output)), "bytes": path.stat().st_size, "sha256": sha(path)}
            for folder in (create, reopened, args.output / "pdfcraft-consumer")
            for path in sorted(folder.iterdir())
            if path.is_file()
        ]
        report["passed"] = True
    except BaseException as exc:
        report["error"] = exception_receipt(exc)
        raise
    finally:
        (args.output / "designcraft-native-report.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf-8"
        )
        print(json.dumps({"passed": report["passed"], "checks": len(report["checks"])}))


if __name__ == "__main__":
    main()
