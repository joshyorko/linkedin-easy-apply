"""Disposable container only: native catalog and Linux Unix-peer boundary, no tools/call."""
import http.client
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import time
import urllib.error
import urllib.request


ENDPOINT = Path('/run/easy-apply-mcp-peer/mcp.sock')
APP_UID = 10001
PEER_UID = 12053


def identity(uid):
    os.setgroups([])
    os.setgid(PEER_UID)
    os.setuid(uid)


def unix_request(uid, message, extra=None):
    read_fd, write_fd = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(read_fd)
        try:
            identity(uid)
            body = json.dumps(message).encode()
            headers = {'Host': 'mcp.private', 'Content-Type': 'application/json',
                       'Accept': 'application/json', 'Content-Length': str(len(body))}
            headers.update(extra or {})
            with socket.socket(socket.AF_UNIX) as peer:
                peer.settimeout(15)
                peer.connect(str(ENDPOINT))
                peer.sendall(('POST /mcp HTTP/1.0\r\n' + ''.join(
                    f'{key}: {value}\r\n' for key, value in headers.items()) + '\r\n').encode() + body)
                response = http.client.HTTPResponse(peer)
                response.begin()
                raw = response.read(2 * 1024 * 1024 + 1)
                result = {'status': response.status, 'body': raw.decode(),
                          'session': response.getheader('Mcp-Session-Id')}
        except (OSError, http.client.HTTPException):
            result = {'status': 0}
        with os.fdopen(write_fd, 'w') as output:
            json.dump(result, output)
        os._exit(0)
    os.close(write_fd)
    with os.fdopen(read_fd) as source:
        result = json.load(source)
    _, status = os.waitpid(pid, 0)
    assert status == 0
    return result


def main():
    assert os.geteuid() == 0 and not ENDPOINT.parent.exists(), 'Fresh disposable root container required'
    # No real state, profile, account or database is mounted into this container.
    ENDPOINT.parent.mkdir(mode=0o2750)
    os.chown(ENDPOINT.parent, APP_UID, PEER_UID)
    ENDPOINT.parent.chmod(0o2750)
    key = secrets.token_hex(32)
    key_file = Path('/tmp/synthetic-runtime-key')
    with key_file.open('x') as output:
        output.write(key)
    os.chown(key_file, APP_UID, APP_UID)
    key_file.chmod(0o400)
    env = dict(os.environ, EASY_APPLY_PRIVATE_MCP_UNIX_ENABLED='1',
               EASY_APPLY_PRIVATE_MCP_PEER_UID=str(PEER_UID), ACTION_SERVER_API_KEY_FILE=str(key_file),
               DATABASE_TYPE='sqlite', SQLITE_PATH='/tmp/unused-synthetic.sqlite', PYTHON_DOTENV_DISABLED='1')
    initialize = {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
        'protocolVersion': '2025-03-26', 'capabilities': {},
        'clientInfo': {'name': 'synthetic-unix-qualification', 'version': '1'}}}
    listing = {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}
    with Path('/tmp/synthetic-runtime.log').open('w') as log:
        runtime = subprocess.Popen(['/usr/local/bin/start-easy-apply'], env=env,
                                   preexec_fn=lambda: identity(APP_UID), stdout=log, stderr=log)
        try:
            deadline = time.monotonic() + 240
            while True:
                try:
                    with urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:8080/openapi.json',
                            headers={'Authorization': 'Bearer ' + key}), timeout=2):
                        break
                except (OSError, urllib.error.URLError):
                    assert runtime.poll() is None and time.monotonic() < deadline, 'Synthetic startup failed'
                    time.sleep(1)
            assert unix_request(PEER_UID + 1, listing)['status'] == 0
            assert unix_request(APP_UID, listing)['status'] == 0
            for header in ('Authorization', 'Cookie', 'Origin', 'Forwarded', 'X-Forwarded-For'):
                assert unix_request(PEER_UID, listing, {header: 'synthetic'})['status'] == 403
            assert unix_request(PEER_UID, listing, {'Host': 'wrong.invalid'})['status'] == 403
            reply = unix_request(PEER_UID, initialize)
            assert reply['status'] == 200 and reply['session'] is None
            assert json.loads(reply['body'])['result']['protocolVersion'] == '2025-03-26'
            reply = unix_request(PEER_UID, listing)
            assert reply['status'] == 200 and reply['session'] is None
            tools = json.loads(reply['body'])['result']['tools']
            expected = json.loads(Path('/opt/native-tool-names.json').read_text())
            assert sorted(tool['name'] for tool in tools) == expected
            assert len(tools) == 36
            for credential in (None, 'synthetic-wrong-key'):
                headers = {'Content-Type': 'application/json'}
                if credential:
                    headers['Authorization'] = 'Bearer ' + credential
                try:
                    urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:8080/mcp',
                        data=json.dumps(initialize).encode(), headers=headers), timeout=5)
                except urllib.error.HTTPError as error:
                    assert error.code in (401, 403)
                else:
                    raise AssertionError('Existing runtime authentication bypassed')
            assert not Path('/tmp/unused-synthetic.sqlite').exists()
            print(json.dumps({'native_catalog_count': len(tools), 'authorized_kernel_peer': True,
                'wrong_peer_rejected': True, 'same_app_uid_rejected': True, 'headers_rejected': True,
                'runtime_auth_preserved': True, 'tool_calls': 0, 'profile_or_browser_used': False}))
        finally:
            runtime.send_signal(signal.SIGTERM)
            try:
                runtime.wait(timeout=20)
            except subprocess.TimeoutExpired:
                runtime.kill()
                runtime.wait(timeout=5)
            key_file.unlink()
    assert not ENDPOINT.exists(), 'Owned socket not removed on shutdown'


if __name__ == '__main__':
    main()
