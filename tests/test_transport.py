import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from mcp_probe.inspector import inspect_server
from mcp_probe.transport import Client, ProtocolError


def test_stdio_handshake_and_tool_discovery(command):
    with Client(command) as client:
        catalog = inspect_server(client)
        assert len(catalog["tools"]) == 7
        assert catalog["resources"][0]["uri"] == "mock://sample"
        assert catalog["init_ms"] > 0
    assert client.proc.returncode is not None


def test_wrong_id_closes_transport():
    code = """input()
print('{"jsonrpc":"2.0","id":99,"result":{}}', flush=True)"""
    with Client([sys.executable, "-c", code]) as client:
        with pytest.raises(ProtocolError, match="id"):
            client.request("test")
        assert client.proc.returncode is not None


@pytest.mark.parametrize("mode", ["json", "stream", "sse", "redirect"])
def test_http_transports(mode):
    posted = threading.Event()
    calls = []
    reply = b'{"jsonrpc":"2.0","id":1,"result":{"hello":true}}'
    event = b": heartbeat\n\ndata: " + reply + b"\n\n"

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            endpoint = (
                b"https://example.org/" if mode == "redirect" else b"/messages?id=1"
            )
            self.wfile.write(b"event: endpoint\ndata: " + endpoint + b"\n\n")
            if mode == "sse" and posted.wait(2):
                self.wfile.write(event)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.path, self.headers, body))
            posted.set()
            if mode == "sse" or "id" not in body:
                self.send_response(202)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Mcp-Session-Id", "abc")
            self.send_header(
                "Content-Type",
                "text/event-stream" if mode == "stream" else "application/json",
            )
            self.end_headers()
            self.wfile.write(event if mode == "stream" else reply)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, args=(0.02,))
    thread.start()
    try:
        path = "sse" if mode in ("sse", "redirect") else "mcp"
        with Client(
            f"http://127.0.0.1:{server.server_port}/{path}",
            2,
            {"Authorization": "Bearer test"},
        ) as client:
            if mode == "redirect":
                with pytest.raises(ProtocolError, match="cross-origin"):
                    client.request("hello")
                assert not calls
                return
            assert client.request("hello") == {"hello": True}
            assert calls[0][1]["Authorization"] == "Bearer test"
            if mode == "sse":
                assert calls[0][0] == "/messages?id=1"
            else:
                client.request("ready", notify=True)
                assert calls[1][1]["Mcp-Session-Id"] == "abc"
                assert "id" not in calls[1][2]
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_notification_before_result():
    code = """input()
print('{"jsonrpc":"2.0","method":"notifications/message"}')
print('{"jsonrpc":"2.0","id":1,"result":{}}', flush=True)"""
    with Client([sys.executable, "-c", code]) as client:
        assert client.request("test") == {}
