"""Synthetic MCP peer only. Never evidence of an official DesignCraft run."""

import json
import sys

calls = 0
for line in sys.stdin:
    request = json.loads(line)
    if "id" not in request:
        continue
    method = request["method"]
    if method == "initialize":
        result = {
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "designcraft", "version": "fixture"},
        }
    elif method == "tools/list":
        result = {
            "tools": [
                {
                    "name": name,
                    "description": "synthetic fixture",
                    "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
                }
                for name in ("inspect_document", "run_command")
            ]
        }
    elif method == "tools/call":
        calls += 1
        result = {"content": [{"type": "text", "text": json.dumps({"calls": calls})}], "isError": False}
    else:
        result = {}
    print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}), flush=True)
