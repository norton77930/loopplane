"""An MCP server over stdio without the SDK, for tests that end its process.

Arguments: a port on 127.0.0.1 it stays connected to, so that a test sees the
process end, and optionally ``silent`` to answer nothing at all.
"""

import json
import os
import socket
import sys

alive = socket.create_connection(("127.0.0.1", int(sys.argv[1])))
silent = "silent" in sys.argv[2:]

for line in sys.stdin:
    message = json.loads(line)
    method = message["method"]
    if silent or "id" not in message:
        continue
    if method == "tools/call":
        os._exit(3)
    reply = {"jsonrpc": "2.0", "id": message["id"]}
    if method == "initialize":
        reply["result"] = {
            "protocolVersion": message["params"]["protocolVersion"],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "test", "version": "0"},
        }
    elif method == "tools/list":
        schema = {"type": "object"}
        reply["result"] = {"tools": [{"name": "exit", "inputSchema": schema}]}
    else:
        reply["error"] = {"code": -32601, "message": "method not found"}
    print(json.dumps(reply), flush=True)
