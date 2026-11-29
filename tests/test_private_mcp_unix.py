import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import pytest
from threading import Thread
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location(
    "private_mcp_unix", Path(__file__).resolve().parents[1] / "deployment/private_mcp_unix.py",
)
private = importlib.util.module_from_spec(spec)
spec.loader.exec_module(private)


def request(path, headers="", *, body=None, host="mcp.private", target="/mcp", method="POST"):
    body = body or b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
    packet = (
        f"{method} {target} HTTP/1.0\r\nHost: {host}\r\n{headers}"
        "Content-Type: application/json\r\n"
        f"Content-Length: {len(body)}\r\n\r\n"
    ).encode() + body
    with socket.socket(socket.AF_UNIX) as peer:
        peer.settimeout(3)
        peer.connect(str(path))
        peer.sendall(packet)
        with peer.makefile("rb") as stream:
            return stream.read()


def test_kernel_peer_gate_and_existing_local_api_auth(tmp_path):
    path = tmp_path / "mcp.sock"
    key = "synthetic-runtime-key-" + "x" * 32
    response = Mock(status=200)
    response.getheader.side_effect = lambda name, default=None: (
        "application/json" if name == "Content-Type" else default
    )
    response.read.return_value = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"tools": []}}).encode()
    backend = Mock()
    backend.getresponse.return_value = response
    with private.PrivateMcpServer(str(path), private.McpRequest) as server:
        server.peer_uid = os.getuid() + 1
        server.runtime_key = key
        server.runtime_port = 8080
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with patch.object(private.http.client, "HTTPConnection", return_value=backend) as connection:
                try:
                    denied = request(path)
                except ConnectionResetError:
                    denied = b""
                assert denied == b""
                server.peer_uid = os.getuid()
                assert request(path, "X-Forwarded-For: 127.0.0.1\r\n").startswith(b"HTTP/1.0 403")
                assert request(path, "Authorization: Bearer fake\r\n").startswith(b"HTTP/1.0 403")
                connection.assert_not_called()
                result = request(path)
                assert result.startswith(b"HTTP/1.0 200")
                assert key.encode() not in result
                connection.assert_called_once_with("127.0.0.1", 8080, timeout=30)
                method, endpoint, _, headers = backend.request.call_args.args
                assert (method, endpoint, headers["Authorization"]) == ("POST", "/mcp", "Bearer " + key)
        finally:
            server.shutdown()
            worker.join(timeout=3)


@pytest.fixture
def boundary(tmp_path):
    path = tmp_path / "mcp.sock"
    response = Mock(status=200)
    response.getheader.side_effect = lambda name, default=None: (
        "application/json" if name == "Content-Type" else default
    )
    response.read.return_value = b'{"jsonrpc":"2.0","id":1,"result":{}}'
    backend = Mock()
    backend.getresponse.return_value = response
    with private.PrivateMcpServer(str(path), private.McpRequest) as server:
        server.peer_uid = os.getuid()
        server.runtime_key = "synthetic-" + "x" * 32
        server.runtime_port = 8099
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with patch.object(private.http.client, "HTTPConnection", return_value=backend) as connect:
                yield path, backend, response, connect
        finally:
            server.shutdown()
            worker.join(timeout=3)


@pytest.mark.parametrize("headers", [
    "Authorization: Bearer synthetic\r\n", "Cookie: synthetic=yes\r\n",
    "Origin: https://example.test\r\n", "Forwarded: for=127.0.0.1\r\n",
    "X-Forwarded-Host: mcp.private\r\n", "X-Real-IP: 127.0.0.1\r\n",
    "Mcp-Session-Id: synthetic\r\n", "Transfer-Encoding: chunked\r\n",
    "Host: mcp.private\r\n",
])
def test_client_identity_headers_rejected_before_upstream(boundary, headers):
    path, _, _, connect = boundary
    assert request(path, headers).startswith(b"HTTP/1.0 403")
    connect.assert_not_called()


@pytest.mark.parametrize("kwargs,status", [
    ({"host": "localhost"}, 403), ({"target": "/openapi.json"}, 404),
    ({"target": "/mcp?next=other"}, 404), ({"method": "GET"}, 405),
    ({"headers": "Content-Length: 1\r\n"}, 400),
    ({"headers": "Content-Type: text/plain\r\n"}, 415),
    ({"headers": "MCP-Protocol-Version: one\r\nMCP-Protocol-Version: two\r\n"}, 400),
    ({"body": b'[]'}, 400),
    ({"body": b'{"jsonrpc":"2.0","method":"unknown"}'}, 400),
])
def test_fixed_http_and_json_contract(boundary, kwargs, status):
    path, _, _, connect = boundary
    assert request(path, **kwargs).startswith(f"HTTP/1.0 {status}".encode())
    connect.assert_not_called()


def test_full_catalog_is_forwarded_unchanged(boundary):
    import ast
    root = Path(__file__).parents[1] / "src"
    names = []
    for source in root.rglob("*.py"):
        for node in ast.walk(ast.parse(source.read_text())):
            if isinstance(node, ast.FunctionDef) and any(
                (isinstance(d, ast.Name) and d.id == "action") or
                (isinstance(d, ast.Call) and isinstance(d.func, ast.Name) and d.func.id == "action")
                for d in node.decorator_list
            ):
                names.append(node.name)
    assert len(names) == 29
    names += ["canvas_" + suffix for suffix in ("apply", "create", "get", "inspect", "open", "preview", "release")]
    assert len(set(names)) == 36
    assert {"query_database", "get_project_file", "list_project_files"}.isdisjoint(names)
    path, backend, response, _ = boundary
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": n} for n in names]}}).encode()
    response.read.return_value = payload
    output = request(path)
    assert output.split(b"\r\n\r\n", 1)[1] == payload
    assert backend.request.call_args.args[3]["Accept"] == "application/json"


@pytest.mark.parametrize("method", sorted(private.METHODS))
def test_only_tool_calls_extend_response_timeout_after_request(boundary, method):
    path, backend, response, connect = boundary
    events = []
    backend.request.side_effect = lambda *args: events.append("request")
    backend.sock.settimeout.side_effect = lambda timeout: events.append("response-timeout")
    backend.getresponse.side_effect = lambda: (events.append("response"), response)[1]
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method}).encode()
    assert request(path, body=body).startswith(b"HTTP/1.0 200")
    connect.assert_called_once_with("127.0.0.1", 8099, timeout=30)
    if method == "tools/call":
        assert events == ["request", "response-timeout", "response"]
        backend.sock.settimeout.assert_called_once_with(300)
    else:
        assert events == ["request", "response"]
        backend.sock.settimeout.assert_not_called()


def test_slow_synthetic_call_succeeds_but_discovery_keeps_short_timeout(tmp_path, monkeypatch):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import time

    seen = []
    class Upstream(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(message["method"])
            time.sleep(0.3)
            payload = b'{"jsonrpc":"2.0","id":1,"result":{}}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            try:
                self.wfile.write(payload)
            except BrokenPipeError:
                pass

    monkeypatch.setattr(private, "CONNECT_TIMEOUT", 0.1)
    monkeypatch.setattr(private, "TOOL_CALL_TIMEOUT", 2)
    path = tmp_path / "mcp.sock"
    with ThreadingHTTPServer(("127.0.0.1", 0), Upstream) as upstream, private.PrivateMcpServer(str(path), private.McpRequest) as server:
        server.peer_uid = os.getuid()
        server.runtime_key = "synthetic-" + "x" * 32
        server.runtime_port = upstream.server_port
        workers = [Thread(target=s.serve_forever, daemon=True) for s in (upstream, server)]
        for worker in workers:
            worker.start()
        try:
            call = b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"synthetic"}}'
            assert request(path, body=call).startswith(b"HTTP/1.0 200")
            assert request(path).startswith(b"HTTP/1.0 502")
            assert seen == ["tools/call", "tools/list"]
        finally:
            server.shutdown()
            upstream.shutdown()
            for worker in workers:
                worker.join(timeout=3)


@pytest.mark.parametrize("kind,session,body", [
    ("text/event-stream", None, b'data: {}\n\n'),
    ("application/json", "", b'{}'),
    ("application/json", None, b'not json'),
    ("application/json", None, b'[]'),
    ("application/json", None, b'x' * (private.LIMIT + 1)),
])
def test_non_stateless_or_invalid_upstream_rejected(boundary, kind, session, body):
    path, _, response, _ = boundary
    response.getheader.side_effect = lambda name, default=None: (
        kind if name == "Content-Type" else session if name == "Mcp-Session-Id" else default
    )
    response.read.return_value = body
    assert request(path).startswith(b"HTTP/1.0 502")


@pytest.mark.parametrize("peer", ["0", str(os.getuid()), "-1", "4294967295", "not-a-uid"])
def test_startup_refuses_implicit_or_unsafe_peer(monkeypatch, peer):
    monkeypatch.setenv("EASY_APPLY_PRIVATE_MCP_UNIX_ENABLED", "1")
    monkeypatch.setenv("EASY_APPLY_PRIVATE_MCP_PEER_UID", peer)
    with patch.object(private.subprocess, "Popen") as spawn, pytest.raises(ValueError):
        private.main(["synthetic-runtime"])
    spawn.assert_not_called()


def test_default_off(monkeypatch):
    monkeypatch.delenv("EASY_APPLY_PRIVATE_MCP_UNIX_ENABLED", raising=False)
    with patch.object(private.subprocess, "Popen") as spawn, pytest.raises(ValueError):
        private.main(["synthetic-runtime"])
    spawn.assert_not_called()


def test_single_child_exit_removes_owned_socket(monkeypatch, tmp_path):
    import sys
    directory = tmp_path / "peer"
    directory.mkdir(mode=0o2750)
    directory.chmod(0o2750)
    endpoint = directory / "mcp.sock"
    key = tmp_path / "key"
    key.write_text("synthetic-key-" + "x" * 32)
    monkeypatch.setattr(private, "SOCKET", endpoint)
    monkeypatch.setenv("ACTION_SERVER_API_KEY_FILE", str(key))
    monkeypatch.setenv("EASY_APPLY_PRIVATE_MCP_UNIX_ENABLED", "1")
    monkeypatch.setenv("EASY_APPLY_PRIVATE_MCP_PEER_UID", str(os.getuid() + 1))
    assert private.main([sys.executable, "-c", "raise SystemExit(17)"]) == 17
    assert not endpoint.exists()


@pytest.mark.parametrize("mode", [0o750, 0o2770, 0o777])
def test_unsafe_directory_refused(monkeypatch, tmp_path, mode):
    directory = tmp_path / "peer"
    directory.mkdir()
    directory.chmod(mode)
    monkeypatch.setattr(private, "SOCKET", directory / "mcp.sock")
    monkeypatch.setenv("EASY_APPLY_PRIVATE_MCP_UNIX_ENABLED", "1")
    monkeypatch.setenv("EASY_APPLY_PRIVATE_MCP_PEER_UID", str(os.getuid() + 1))
    with patch.object(private.subprocess, "Popen") as spawn, pytest.raises(ValueError):
        private.main(["synthetic-runtime"])
    spawn.assert_not_called()


@pytest.mark.parametrize("value", ["", "None"])
def test_entrypoint_still_refuses_missing_authentication(tmp_path, value):
    key = tmp_path / "key"
    key.write_text(value)
    entrypoint = Path(__file__).parents[1] / "deployment/start.sh"
    result = subprocess.run(["sh", str(entrypoint)], env={"ACTION_SERVER_API_KEY_FILE": str(key)},
                            capture_output=True, text=True)
    assert result.returncode != 0


def test_default_entrypoint_keeps_one_authenticated_loopback_runtime(tmp_path):
    key = tmp_path / "key"
    key.write_text("synthetic-local-key")
    stub = tmp_path / "action-server"
    stub.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    stub.chmod(0o700)
    entrypoint = Path(__file__).parents[1] / "deployment/start.sh"
    result = subprocess.run(["sh", str(entrypoint)], env={
        "PATH": str(tmp_path) + ":/usr/bin:/bin", "ACTION_SERVER_API_KEY_FILE": str(key),
        "ACTION_SERVER_PORT": "18080"}, capture_output=True, text=True, check=True)
    arguments = result.stdout.splitlines()
    assert arguments[0] == "start"
    assert arguments[arguments.index("--address") + 1] == "127.0.0.1"
    assert arguments[arguments.index("--port") + 1] == "18080"
    assert arguments[arguments.index("--api-key") + 1] == key.read_text()
    assert "--actions-sync=true" in arguments
