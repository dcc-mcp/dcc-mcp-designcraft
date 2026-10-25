"""Core lifecycle, readiness and Skills; upstream owns the layout engine."""

from __future__ import annotations

from contextvars import ContextVar
from pathlib import Path
from typing import Any

from dcc_mcp_core import AdapterReadinessBinder, DccServerOptions, HostExecutionBridge
from dcc_mcp_core.server import run_skill_script
from dcc_mcp_core.server_base import DccServerBase

from . import __version__
from .native import NativeSession, SessionConfig

active_server: ContextVar[DesignCraftMcpServer | None] = ContextVar("designcraft_server", default=None)


class DesignCraftMcpServer(DccServerBase):
    def __init__(
        self,
        *,
        cli: str | Path | None = None,
        workspace: str | Path,
        input_paths: dict[str, str | Path] | None = None,
        timeout: float = 30,
        port: int = 0,
        gateway_port: int = 0,
        registry_dir: str | None = None,
        enable_gateway_failover: bool = False,
        enable_file_logging: bool = False,
        enable_job_persistence: bool = False,
        enable_telemetry: bool = False,
        enable_checkpoint_persistence: bool = False,
        enable_checkpoint_tools: bool = False,
    ):
        self.native = NativeSession(SessionConfig(cli=cli, workspace=workspace, timeout=timeout))
        try:
            self._configure(
                workspace=workspace,
                input_paths=input_paths,
                port=port,
                gateway_port=gateway_port,
                registry_dir=registry_dir,
                enable_gateway_failover=enable_gateway_failover,
                enable_file_logging=enable_file_logging,
                enable_job_persistence=enable_job_persistence,
                enable_telemetry=enable_telemetry,
                enable_checkpoint_persistence=enable_checkpoint_persistence,
                enable_checkpoint_tools=enable_checkpoint_tools,
            )
        except BaseException:
            self.native.close()
            raise

    def _configure(
        self,
        *,
        workspace,
        input_paths,
        port,
        gateway_port,
        registry_dir,
        enable_gateway_failover,
        enable_file_logging,
        enable_job_persistence,
        enable_telemetry,
        enable_checkpoint_persistence,
        enable_checkpoint_tools,
    ):
        self.input_receipts = [self.native.stage_input(source, name) for name, source in (input_paths or {}).items()]
        options = DccServerOptions.from_env(
            "designcraft",
            Path(__file__).resolve().parent / "skills",
            server_name="dcc-mcp-designcraft",
            server_version=__version__,
            port=port,
            instance_type="standalone",
            execution_bridge=HostExecutionBridge(runner=self._run_skill, default_thread_affinity="any"),
            gateway_remote_host="127.0.0.1",
            gateway_remote_port=0,
            gateway_port=gateway_port,
            registry_dir=registry_dir,
            enable_gateway_failover=enable_gateway_failover,
            enable_file_logging=enable_file_logging,
            enable_job_persistence=enable_job_persistence,
            enable_telemetry=enable_telemetry,
            enable_checkpoint_persistence=enable_checkpoint_persistence,
            enable_checkpoint_tools=enable_checkpoint_tools,
        )
        super().__init__(options)
        self.register_builtin_actions(include_bundled=False)

    def _run_skill(self, script_path: str, params: Any) -> Any:
        token = active_server.set(self)
        try:
            return run_skill_script(script_path, params)
        finally:
            active_server.reset(token)

    def start(self, **kwargs):
        if self._handle is not None:
            return self._handle
        try:
            # A filesystem hint is not host readiness: prove the native MCP
            # identity and live schema handshake before advertising ready.
            self.native.list_tools()
            self._readiness = AdapterReadinessBinder.bind_headless(
                self, dcc_ready_probe=lambda: self.native.state == "ready"
            )
            return super().start(**kwargs)
        except BaseException:
            self.native.close()
            raise

    def stop(self, **kwargs):
        try:
            return super().stop(**kwargs)
        finally:
            self.native.close()


def dispatch(action: str, **params) -> dict:
    instance = active_server.get()
    if instance is None:
        raise RuntimeError("DesignCraft action requires its owning Core server context")
    if action == "native_tools":
        return {"tools": instance.native.list_tools(), "server_info": instance.native.server_info}
    if action == "native_describe":
        return instance.native.describe_tool(params["name"])
    if action == "native_call":
        try:
            return instance.native.call(params["name"], params.get("arguments", {}))
        finally:
            if hasattr(instance, "_readiness"):
                instance._readiness.refresh_dcc_ready()
    raise ValueError("unknown adapter action")
