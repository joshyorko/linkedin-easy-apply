"""Opt-in Unix MCP frontend for the existing private Actions Server."""
import http.client
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import socket
from socketserver import ThreadingMixIn, UnixStreamServer
import stat
import struct
import subprocess
import sys
from threading import Thread

SOCKET = Path("/run/easy-apply-mcp-peer/mcp.sock")
HOST = "mcp.private"
LIMIT = 2 * 1024 * 1024
CONNECT_TIMEOUT = 30
TOOL_CALL_TIMEOUT = 300
METHODS = {"initialize", "notifications/initialized", "tools/list", "tools/call", "ping"}
REJECTED_HEADERS = {"authorization", "cookie", "forwarded", "x-real-ip", "origin",
                    "transfer-encoding", "mcp-session-id"}


class PrivateMcpServer(ThreadingMixIn, UnixStreamServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # Never emit request bodies, headers, tool results or runtime credentials.
        pass

    def verify_request(self, request, client_address):
        request.settimeout(30)
        _, uid, _ = struct.unpack("iII", request.getsockopt(
            socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("iII")
        ))
        return uid == self.peer_uid


class McpRequest(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.send_error(405)

    def do_POST(self):
        if self.path != "/mcp":
            self.send_error(404)
            return
        names = {name.lower() for name in self.headers.keys()}
        if (self.headers.get_all("Host") != [HOST] or names & REJECTED_HEADERS
                or any(name.startswith("x-forwarded-") for name in names)):
            self.send_error(403)
            return
        if self.headers.get_all("Content-Type") != ["application/json"]:
            self.send_error(415)
            return
        versions = self.headers.get_all("MCP-Protocol-Version", [])
        if len(versions) > 1:
            self.send_error(400)
            return
        sizes = self.headers.get_all("Content-Length", [])
        if len(sizes) != 1 or not sizes[0].isascii() or not sizes[0].isdecimal() or len(sizes[0]) > 7:
            self.send_error(400)
            return
        size = int(sizes[0])
        if not 1 <= size <= LIMIT:
            self.send_error(413)
            return
        try:
            body = self.rfile.read(size)
            if len(body) != size:
                raise ValueError
            message = json.loads(body)
            if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or message.get("method") not in METHODS:
                raise ValueError
        except (OSError, ValueError, TypeError):
            self.send_error(400)
            return

        backend = http.client.HTTPConnection("127.0.0.1", self.server.runtime_port, timeout=CONNECT_TIMEOUT)
        try:
            # The existing loopback API is shared on the Pi host. Keep its
            # original authentication, with its key consumed only inside this app.
            headers = {
                "Authorization": "Bearer " + self.server.runtime_key,
                "Content-Type": "application/json",
                "Accept": "application/json",
            }
            if len(versions) == 1:
                headers["MCP-Protocol-Version"] = versions[0]
            backend.request("POST", "/mcp", body, headers)
            if message["method"] == "tools/call":
                backend.sock.settimeout(TOOL_CALL_TIMEOUT)
            response = backend.getresponse()
            content_type = response.getheader("Content-Type", "").split(";", 1)[0].lower()
            if response.getheader("Mcp-Session-Id") is not None or response.status not in {200, 202, 204}:
                raise ValueError
            if response.status == 200 and content_type != "application/json":
                raise ValueError
            result = response.read(LIMIT + 1)
            if len(result) > LIMIT:
                raise ValueError
            if response.status == 200:
                payload = json.loads(result)
                if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
                    raise ValueError
            elif result:
                raise ValueError
        except (OSError, ValueError, http.client.HTTPException):
            self.send_error(502)
            return
        finally:
            backend.close()
        self.send_response(response.status)
        if response.status == 200:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(result)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(result)


def main(runtime_command):
    if os.environ.get("EASY_APPLY_PRIVATE_MCP_UNIX_ENABLED") != "1":
        raise ValueError
    owner = os.geteuid()
    peer = int(os.environ["EASY_APPLY_PRIVATE_MCP_PEER_UID"])
    if owner == 0 or not 0 < peer < 2**32 - 1 or peer == owner:
        raise ValueError
    port = int(os.environ.get("ACTION_SERVER_PORT", "8080"))
    if not 1 <= port <= 65535 or not runtime_command:
        raise ValueError
    directory = SOCKET.parent.lstat()
    if (not stat.S_ISDIR(directory.st_mode) or directory.st_uid != owner
            or stat.S_IMODE(directory.st_mode) != 0o2750 or SOCKET.exists() or SOCKET.is_symlink()):
        raise ValueError
    key = Path(os.environ.get("ACTION_SERVER_API_KEY_FILE", "/run/secrets/runtime-api-key")).read_text().strip()
    if len(key) < 32 or not key.isascii() or any(not 33 <= ord(c) <= 126 for c in key):
        raise ValueError
    previous_mask = os.umask(0o117)
    try:
        server = PrivateMcpServer(str(SOCKET), McpRequest)
    finally:
        os.umask(previous_mask)
    with server:
        identity = SOCKET.lstat()
        try:
            if (not stat.S_ISSOCK(identity.st_mode) or identity.st_uid != owner
                    or identity.st_gid != directory.st_gid or stat.S_IMODE(identity.st_mode) != 0o660):
                raise ValueError
            server.peer_uid = peer
            server.runtime_key = key
            server.runtime_port = port
            child = subprocess.Popen(runtime_command)
            worker = Thread(target=server.serve_forever, daemon=True)
            try:
                worker.start()
                return child.wait()
            finally:
                server.shutdown()
                worker.join(timeout=5)
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait(timeout=5)
        finally:
            try:
                current = SOCKET.lstat()
                if (current.st_dev, current.st_ino) == (identity.st_dev, identity.st_ino):
                    SOCKET.unlink()
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    import signal

    def stop(_signum, _frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception:
        sys.exit("Private Easy Apply Unix MCP startup refused")
