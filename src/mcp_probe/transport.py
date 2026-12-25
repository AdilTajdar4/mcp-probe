"""Sequential JSON-RPC over newline-delimited pipes or HTTP with SSE."""

import http.client
import json
import os
import queue
import shlex
import signal
import socket
import subprocess
import threading
from contextlib import suppress
from urllib.parse import urljoin, urlsplit

LIMIT = 8 * 1024 * 1024


class ProtocolError(ValueError):
    pass


class RPCError(ProtocolError):
    def __init__(self, code):
        self.code = code
        super().__init__(f"RPC error {code}")


def _events(stream):
    data, event, size = [], "message", 0
    while line := stream.readline(LIMIT + 1):
        size += len(line)
        if size > LIMIT:
            raise ProtocolError("oversized SSE event")
        line = line.decode().rstrip("\r\n")
        if not line:
            if data:
                yield event, "\n".join(data)
            data, event, size = [], "message", 0
        else:
            key, _, value = line.partition(":")
            if key == "data":
                data.append(value.removeprefix(" "))
            elif key == "event":
                event = value.strip()
    raise ProtocolError("SSE stream ended")


def _result(raw, expected):
    if not raw:
        raise ProtocolError("server closed connection")
    if len(raw) > LIMIT:
        raise ProtocolError("oversized response")
    msg = json.loads(raw)
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        raise ProtocolError("invalid JSON-RPC envelope")
    if "method" in msg and "id" not in msg:
        return None
    if type(msg.get("id")) is not int or msg["id"] != expected:
        raise ProtocolError("unexpected response id")
    if isinstance(msg.get("error"), dict) and "result" not in msg:
        raise RPCError(msg["error"].get("code"))
    if "error" in msg or not isinstance(msg.get("result"), dict):
        raise ProtocolError("invalid MCP result")
    return msg["result"]


class Client:
    """One in-flight operation. A failed transport must be reinitialized."""

    def __init__(self, target, timeout=5.0, headers=None, env=None):
        self.timeout = timeout
        self.headers = dict(headers or {})
        self.seq = 0
        self.closed = False
        self.proc = self.events = self.stream = None
        self.connections = {}
        if isinstance(target, str) and target.startswith(("http://", "https://")):
            self.url = target
        else:
            argv = shlex.split(target) if isinstance(target, str) else target
            if not argv:
                raise ValueError("empty command")
            self.proc = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=os.name == "posix",
                env={**os.environ, **(env or {})},
            )

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.proc:
            p = self.proc
            with suppress(ProcessLookupError):
                if os.name == "posix":
                    os.killpg(p.pid, signal.SIGKILL)
                else:
                    p.kill()
            p.wait()
            for pipe in (p.stdin, p.stdout):
                with suppress(OSError):
                    pipe.close()
        for conn, sock in self.connections.copy().items():
            if sock:
                with suppress(OSError):
                    sock.shutdown(socket.SHUT_RDWR)
            conn.close()
        if self.stream:
            self.stream.close()

    def request(self, method, params=None, *, notify=False):
        if self.closed:
            raise ProtocolError("client closed")
        msg = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify:
            self.seq += 1
            msg["id"] = self.seq
        payload = json.dumps(msg, allow_nan=False).encode()
        done = queue.Queue()

        def run():
            try:
                done.put(self._exchange(payload, msg.get("id")))
            except http.client.HTTPException as exc:
                done.put(ProtocolError(type(exc).__name__))
            except Exception as exc:  # noqa: BLE001 - forward worker failures to caller
                done.put(exc)

        # Bound the whole exchange, including blocked writes and SSE heartbeats.
        threading.Thread(target=run, daemon=True).start()
        try:
            result = done.get(timeout=self.timeout)
        except queue.Empty:
            self.close()
            raise TimeoutError(f"{method} timed out") from None
        if isinstance(result, Exception):
            if not isinstance(result, RPCError):
                self.close()
            raise result
        return result

    def _exchange(self, payload, expected):
        if self.proc:
            self.proc.stdin.write(payload + b"\n")
            self.proc.stdin.flush()
            if expected is None:
                return
            while True:
                result = _result(self.proc.stdout.readline(LIMIT + 1), expected)
                if result is not None:
                    return result

        url = urlsplit(self.url)
        if not url.hostname or url.username is not None:
            raise ValueError("invalid HTTP endpoint")
        if self.events is None and url.path.rstrip("/").endswith("/sse"):
            self.stream = self._http("GET")
            self.events = _events(self.stream)
            event, endpoint = next(self.events)
            dest = urljoin(self.url, endpoint)
            parsed = urlsplit(dest)
            if event != "endpoint" or (parsed.scheme, parsed.netloc) != (
                url.scheme,
                url.netloc,
            ):
                raise ProtocolError("invalid or cross-origin SSE endpoint")
            self.url = dest

        response = self._http("POST", payload)
        try:
            if expected is None:
                return
            events = self.events
            if events is None:
                if response.headers.get_content_type() == "text/event-stream":
                    events = _events(response)
                else:
                    result = _result(response.read(LIMIT + 1), expected)
                    if result is None:
                        raise ProtocolError("missing response")
                    return result
            for event, data in events:
                if event == "message":
                    result = _result(data, expected)
                    if result is not None:
                        return result
        finally:
            response.close()
            self.post.close()
            self.connections.pop(self.post, None)

    def _http(self, method, body=None):
        url = urlsplit(self.url)
        cls = (
            http.client.HTTPSConnection
            if url.scheme == "https"
            else http.client.HTTPConnection
        )
        conn = cls(url.hostname, url.port, timeout=self.timeout)
        if self.closed:
            raise TimeoutError("client closed")
        conn.connect()
        # HTTP/1.0 may detach the socket from the connection on getresponse.
        self.connections[conn] = conn.sock
        if self.closed:
            conn.close()
            raise TimeoutError("client closed")
        conn.auto_open = False
        headers = dict(self.headers)
        headers["Accept"] = "text/event-stream"
        if body:
            self.post = conn
            headers["Accept"] += ", application/json"
            headers["Content-Type"] = "application/json"
        path = url.path or "/"
        conn.request(
            method, path + ("?" + url.query if url.query else ""), body, headers
        )
        response = conn.getresponse()
        if not 200 <= response.status < 300:
            response.close()
            raise ProtocolError(f"HTTP {response.status}")
        if session := response.getheader("Mcp-Session-Id"):
            self.headers["Mcp-Session-Id"] = session
        return response
