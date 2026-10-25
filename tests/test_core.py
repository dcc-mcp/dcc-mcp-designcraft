import json
import socket
import sys
import urllib.request
from dataclasses import replace
from pathlib import Path

import pytest

from dcc_mcp_designcraft import NativeSession
from dcc_mcp_designcraft import native as native_module
from dcc_mcp_designcraft import server as server_module
from dcc_mcp_designcraft.server import DesignCraftMcpServer


class CoreClient:
    def __init__(self, url):
        self.url, self.session, self.counter = url, None, 0

    def rpc(self, method, params):
        self.counter += 1
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        request = urllib.request.Request(
            self.url,
            headers=headers,
            data=json.dumps({"jsonrpc": "2.0", "id": self.counter, "method": method, "params": params}).encode(),
        )
        with urllib.request.urlopen(request, timeout=15) as response:
            self.session = response.headers.get("Mcp-Session-Id", self.session)
            return json.load(response)["result"]

    def call(self, name, arguments=None):
        result = self.rpc("tools/call", {"name": name, "arguments": arguments or {}})
        assert not result.get("isError"), result
        return result.get("structuredContent") or json.loads(result["content"][0]["text"])


@pytest.fixture
def fake_native(monkeypatch):
    real_session = native_module.ManagedMcpSession
    configurations = []

    def session(config):
        configurations.append(config)
        return real_session(
            replace(
                config, binary=Path(sys.executable), args=[str(Path(__file__).with_name("designcraft_fake_native.py"))]
            )
        )

    monkeypatch.setattr(native_module, "ManagedMcpSession", session)
    return configurations


def test_core_http_skill_routing_uses_owned_persistent_headless_session(fake_native, monkeypatch, tmp_path):
    captured = []
    original = server_module.DccServerOptions.from_env

    def options(*args, **kwargs):
        configured = original(*args, **kwargs)
        captured.append(configured)
        return configured

    monkeypatch.setattr(server_module.DccServerOptions, "from_env", options)
    instance = DesignCraftMcpServer(cli=sys.executable, workspace=tmp_path, registry_dir=str(tmp_path / "registry"))
    try:
        handle = instance.start(install_atexit_hook=False)
        assert captured[0].instance_type == "standalone" and captured[0].diagnostics.dcc_pid is None
        assert captured[0].gateway.port == 0 and captured[0].gateway.remote_port == 0
        assert captured[0].gateway.remote_host == "127.0.0.1"
        (config,) = fake_native
        assert config.product == "designcraft" and list(config.args) == [
            "mcp",
            "--automation-read-root",
            str(instance.native.workspace.private),
            "--automation-write-root",
            str(instance.native.workspace.private),
        ]
        client = CoreClient(handle.mcp_url())
        initialized = client.rpc(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "designcraft-source-test", "version": "1"},
            },
        )
        assert initialized["serverInfo"]["name"] == "dcc-mcp-designcraft"
        loaded = client.call("load_skill", {"skill_name": "designcraft-core"})
        assert loaded["loaded"] and loaded["tool_count"] == 3
        tools = client.call("designcraft_core__native_tools")
        assert tools["server_info"]["name"] == "designcraft"
        assert any(row["name"] == "run_command" and not row["adapter_callable"] for row in tools["tools"])
        first = client.call("designcraft_core__native_call", {"name": "inspect_document"})
        second = client.call("designcraft_core__native_call", {"name": "inspect_document"})
        assert json.loads(first["native"]["content"][0]["text"])["calls"] == 1
        assert json.loads(second["native"]["content"][0]["text"])["calls"] == 2
        rejected = client.rpc(
            "tools/call",
            {
                "name": "designcraft_core__native_call",
                "arguments": {"name": "run_command", "arguments": {"command": "file.save"}},
            },
        )
        assert rejected.get("isError")
    finally:
        instance.stop()
    assert instance.native.state == "closed"
    with socket.socket() as probe:
        assert probe.connect_ex(("127.0.0.1", handle.port)) != 0


def test_location_hint_does_not_advertise_native_readiness(monkeypatch, tmp_path):
    def refused(_self):
        raise RuntimeError("native handshake refused")

    monkeypatch.setattr(NativeSession, "list_tools", refused)
    instance = DesignCraftMcpServer(cli=sys.executable, workspace=tmp_path, registry_dir=str(tmp_path / "registry"))
    with pytest.raises(RuntimeError, match="handshake refused"):
        instance.start(install_atexit_hook=False)
    assert instance._handle is None and instance.native.state == "closed"
