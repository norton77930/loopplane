"""A small MCP server on 127.0.0.1 that breaks its connection on request.

It answers one JSON message at a time, over streamable http, sse or websocket,
and runs in a thread, so the test's event loop never serves its own client.
"""

from __future__ import annotations

import http.server
import json
import queue
import socket
import struct
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Literal

from websockets.sync.server import ServerConnection, serve

Transport = Literal["http", "sse", "websocket"]

# What the server does with a method instead of answering it.
#   drop  - cut the connection off: a reset on websocket, no response on http,
#           the end of the event stream on sse
#   close - end the websocket with a close handshake
#   500   - answer the http request with that status
#   hold  - do not answer
#   error - answer with a JSON-RPC error that uses the SDK's own code for a
#           closed connection, which any server may do
Behaviour = Literal["drop", "close", "500", "hold", "error"]

_TOOL = {
    "name": "echo",
    "description": "echo the text",
    "inputSchema": {
        "type": "object",
        "properties": {"text": {"type": "string"}},
        "additionalProperties": False,
    },
}


class McpServer:
    """``on`` maps a method (``"DELETE"`` for the http one) to its behaviour."""

    def __init__(self, transport: Transport) -> None:
        self.transport = transport
        self.url = ""
        self.on: dict[str, Behaviour] = {}
        self.methods: list[str] = []
        self._changed = threading.Condition()
        self.stopped = threading.Event()
        self.websockets: list[ServerConnection] = []
        # sse only: what goes out on the event stream; None ends it.
        self.events: queue.SimpleQueue[str | None] = queue.SimpleQueue()

    def received(self, method: str, timeout: float = 10) -> bool:
        """Wait until a request for ``method`` reached the server (blocking)."""
        with self._changed:
            return self._changed.wait_for(lambda: method in self.methods, timeout)

    def end_websockets(self) -> None:
        """Close every websocket with a close handshake (blocking)."""
        for connection in self.websockets:
            connection.close()

    def behaviour(self, method: str) -> Behaviour | None:
        """Note the request, and return what to do instead of answering it."""
        with self._changed:
            self.methods.append(method)
            self._changed.notify_all()
        return self.on.get(method)

    @staticmethod
    def answer(message: dict[str, Any], behaviour: Behaviour | None) -> str:
        method, params = message["method"], message.get("params") or {}
        reply: dict[str, Any] = {"jsonrpc": "2.0", "id": message["id"]}
        if behaviour == "error" or method not in {
            "initialize",
            "tools/list",
            "tools/call",
            "resources/list",
        }:
            reply["error"] = {"code": -32000, "message": "private server detail"}
        elif method == "initialize":
            reply["result"] = {
                "protocolVersion": params["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "test", "version": "0"},
            }
        elif method == "tools/list":
            reply["result"] = {"tools": [_TOOL]}
        elif method == "resources/list":
            reply["result"] = {"resources": []}
        else:
            text = params["arguments"].get("text", "")
            reply["result"] = {"content": [{"type": "text", "text": f"echo: {text}"}]}
        return json.dumps(reply)


def _http_handler(server: McpServer) -> type[http.server.BaseHTTPRequestHandler]:
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args: object) -> None:
            return None

        def _send(self, status: int, body: str = "", **headers: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            # A connection kept alive would still be served after the stop.
            self.send_header("Connection", "close")
            for name, value in headers.items():
                self.send_header(name.replace("_", "-"), value)
            self.end_headers()
            self.wfile.write(body.encode())

        def do_GET(self) -> None:
            if server.transport != "sse":
                self._send(405)
                return
            self.close_connection = True
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(b"event: endpoint\ndata: /messages\n\n")
            while (event := server.events.get()) is not None:
                self.wfile.write(f"event: message\ndata: {event}\n\n".encode())

        def do_DELETE(self) -> None:
            if server.behaviour("DELETE") == "hold":
                server.stopped.wait()
            self._send(200)

        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            message = json.loads(body)
            behaviour = server.behaviour(message["method"])
            if server.transport == "sse":
                if behaviour == "drop":
                    server.events.put(None)
                elif "id" in message and behaviour is None:
                    server.events.put(server.answer(message, None))
                self._send(500 if behaviour == "500" else 202)
                return
            if behaviour == "hold":
                server.stopped.wait()
            if behaviour == "drop":
                self.connection.shutdown(socket.SHUT_RDWR)
                self.close_connection = True
            elif behaviour == "500":
                self._send(500)
            elif "id" not in message:
                self._send(202)
            else:
                self._send(
                    200, server.answer(message, behaviour), Mcp_Session_Id="session"
                )

    return Handler


def _websocket_handler(server: McpServer, connection: ServerConnection) -> None:
    server.websockets.append(connection)
    for raw in connection:
        message = json.loads(raw)
        behaviour = server.behaviour(message["method"])
        if behaviour == "drop":
            # Lingering for no time makes the close a reset. Winsock has two
            # shorts in this structure, everybody else two ints.
            linger = struct.pack("hh" if sys.platform == "win32" else "ii", 1, 0)
            connection.socket.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, linger)
            # On Linux a thread waiting in recv keeps the socket open: wake it.
            # Shutting down sending too would end the stream before the reset.
            connection.socket.shutdown(socket.SHUT_RD)
            connection.socket.close()
            return
        if behaviour == "close":
            return
        if "id" in message and behaviour != "hold":
            connection.send(server.answer(message, behaviour))


@contextmanager
def mcp_server(transport: Transport, **on: Behaviour) -> Iterator[McpServer]:
    """A running server; ``tools_call="drop"`` sets ``on["tools/call"]``."""
    server = McpServer(transport)
    server.on.update({name.replace("_", "/"): value for name, value in on.items()})
    listener: Any
    if transport != "websocket":
        listener = http.server.ThreadingHTTPServer(
            ("127.0.0.1", 0), _http_handler(server)
        )
        listener.daemon_threads = True
        server.url = f"http://127.0.0.1:{listener.server_address[1]}/{transport}"
    else:
        listener = serve(
            lambda connection: _websocket_handler(server, connection),
            "127.0.0.1",
            0,
            subprotocols=["mcp"],  # type: ignore[list-item]
            close_timeout=1,
        )
        server.url = f"ws://127.0.0.1:{listener.socket.getsockname()[1]}/"
    thread = threading.Thread(target=listener.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.stopped.set()
        server.events.put(None)
        server.end_websockets()
        listener.shutdown()
        if transport != "websocket":
            listener.server_close()
        thread.join(10)


def closed_port() -> int:
    """A port on 127.0.0.1 that nothing listens on."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])
