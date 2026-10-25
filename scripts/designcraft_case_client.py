"""Bounded test-only Core MCP HTTP client; no retry or native transport implementation."""

from __future__ import annotations

import json
import urllib.request


class McpClient:
    def __init__(self, url):
        self.url = url
        self.counter = 0
        self.session_id = None

    def request(self, method, params, *, notification=False):
        self.counter += 1
        request_id = self.counter
        body = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notification:
            body["id"] = request_id
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        request = urllib.request.Request(self.url, data=json.dumps(body).encode(), headers=headers)
        with urllib.request.urlopen(request, timeout=180) as response:
            self.session_id = response.headers.get("Mcp-Session-Id", self.session_id)
            raw = response.read(4 * 1024 * 1024 + 1)
        if len(raw) > 4 * 1024 * 1024:
            raise ValueError("Core MCP proof response exceeds4MiB")
        if notification and not raw:
            return None
        text = raw.decode("utf-8")
        if text.startswith(("event:", "data:")):
            text = next(line[5:].strip() for line in text.splitlines() if line.startswith("data:"))
        result = json.loads(text)
        if result.get("id") != request_id or "error" in result:
            raise RuntimeError(result)
        return result["result"]

    def call(self, name, arguments):
        response = self.request("tools/call", {"name": name, "arguments": arguments})
        if response.get("isError"):
            raise RuntimeError(response)
        if "structuredContent" in response:
            return response["structuredContent"]
        texts = [item["text"] for item in response.get("content", []) if item.get("type") == "text"]
        return json.loads(texts[0]) if texts else response

    def tools(self):
        tools, cursor, seen = [], None, set()
        for _ in range(32):
            result = self.request("tools/list", {"cursor": cursor} if cursor else {})
            tools.extend(result["tools"])
            cursor = result.get("nextCursor")
            if not cursor:
                return tools
            if cursor in seen:
                raise RuntimeError("Core proof tools/list repeated its pagination cursor")
            seen.add(cursor)
        raise RuntimeError("Core proof tool discovery exceeds32pages")
