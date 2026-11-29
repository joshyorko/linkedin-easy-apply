"""Verify a public-source image; optional strict content audit for arbitrary local builds."""
from __future__ import annotations

import argparse
import bz2
import gzip
import lzma
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile

CHUNK = 1024 * 1024
OVERLAP = 4096
PATTERNS = (
    re.compile(rb'-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----'),
    re.compile(rb'\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|xox[baprs]-[A-Za-z0-9-]{20,})'),
    re.compile(rb'\bAKIA[A-Z0-9]{16}\b'),
    re.compile(rb'''(?:postgres(?:ql)?|mysql|redis|https?)://[^\s"':/]+:[^\s"'@]+@'''),
    re.compile(rb'\bsk-(?:proj-)?[A-Za-z0-9_-]{32,}'),
    re.compile(rb'(?i)(?:authorization\s*[:=]\s*["\']?bearer\s+)[A-Za-z0-9._~-]{20,}'),
    re.compile(rb'(?i)(?:api[_-]?key|access[_-]?token|refresh[_-]?token|password)\s*[=:]\s*["\'][A-Za-z0-9._~-]{24,}["\']'),
)
SENSITIVE_PARTS = {'.ssh', '.aws', '.azure', '.gnupg', '.kube', '.docker', 'browser_context', 'uploaded_files', 'Default', 'Local Storage', 'Session Storage'}
SENSITIVE_NAMES = {'.env', '.netrc', '.npmrc', '.pypirc', 'Cookies', 'Login Data', 'Web Data', 'History', 'Local State', 'runtime-api-key', 'Preferences', 'Secure Preferences'}


class UnsafeImage(ValueError):
    pass


def sha(data):
    return hashlib.sha256(data).hexdigest()


# These paths contain public distribution/runtime dependencies in the reviewed
# application build. Only the source-only CI build opts out of arbitrary
# credential-signature and sample-database heuristics here; local archives
# still receive the strict whole-image audit.
PUBLIC_DEPENDENCY_ROOTS = (
    'usr', 'lib', 'lib64', 'bin', 'sbin', 'opt/conda',
    'var/lib/easy-apply/home/.actions', 'var/lib/easy-apply/home/.cache',
    'home/action-user/.cache', 'root/.cache',
)


def dependency_path(name):
    return any(name == root or name.startswith(root + '/') for root in PUBLIC_DEPENDENCY_ROOTS)


def check_path(name, *, vendor_content=False):
    path = PurePosixPath(name.removeprefix('./'))
    if path.is_absolute() or '..' in path.parts:
        raise UnsafeImage('unsafe archive path')
    # Even for public dependencies, refuse explicit credential directories
    # and runtime secret filenames. Do not interpret public browser fixtures
    # or package databases as private state.
    if vendor_content:
        if set(path.parts) & {'.ssh', '.aws', '.azure', '.gnupg', '.kube', '.docker'} or path.name in {'.env', '.netrc', '.npmrc', '.pypirc', 'runtime-api-key'}:
            raise UnsafeImage('credential or browser/profile path: ' + str(path))
        return str(path)
    if set(path.parts) & SENSITIVE_PARTS or path.name in SENSITIVE_NAMES:
        raise UnsafeImage('credential or browser/profile path: ' + str(path))
    if path.suffix.lower() in {'.sqlite', '.sqlite3', '.db', '.db3'}:
        raise UnsafeImage('database state requires explicit source proof: ' + str(path))
    return str(path)


def scan(stream, label):
    digest = hashlib.sha256()
    overlap = b''
    first = True
    while block := stream.read(CHUNK):
        digest.update(block)
        data = overlap + block
        if first and block.startswith(b'SQLite format 3\x00'):
            raise UnsafeImage('SQLite state: ' + label)
        if any(pattern.search(data) for pattern in PATTERNS):
            raise UnsafeImage('credential signature: ' + label)
        overlap = data[-OVERLAP:]
        first = False
    return digest.hexdigest()

def public_files(source, expected_source):
    revision = subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True).strip()
    if revision != expected_source:
        raise UnsafeImage('wrong application source revision')
    if subprocess.check_output(['git', '-C', str(source), 'status', '--porcelain'], text=True).strip():
        raise UnsafeImage('application checkout is not clean')
    names = subprocess.check_output(['git', '-C', str(source), 'ls-files', '-z']).decode().split('\0')
    result = {}
    for name in filter(None, names):
        path = source / name
        if path.is_symlink():
            raise UnsafeImage('source symlink')
        result[name] = sha(path.read_bytes())
    return result



class LayerBytes:
    def __init__(self, stream):
        prefix = stream.read(6)
        stream.seek(0)
        if prefix.startswith(b'\x1f\x8b'):
            self.stream = gzip.GzipFile(fileobj=stream)
        elif prefix.startswith(b'BZh'):
            self.stream = bz2.BZ2File(stream)
        elif prefix.startswith(b'\xfd7zXZ\x00'):
            self.stream = lzma.LZMAFile(stream)
        else:
            self.stream = stream
        self.digest = hashlib.sha256()

    def read(self, size=-1):
        data = self.stream.read(size)
        self.digest.update(data)
        return data


def verify_identity(image, entry, expected, config_bytes):
    """Bind Docker config IDs and Docker 29 manifest IDs to the saved bytes."""
    config_digest = 'sha256:' + sha(config_bytes)
    if expected['Id'] == config_digest:
        return config_digest
    descriptor = expected.get('Descriptor', {})
    if descriptor.get('digest') != expected['Id']:
        raise UnsafeImage('image/config digest mismatch')
    index = json.load(image.extractfile('index.json'))
    manifests = index.get('manifests', [])
    if len(manifests) != 1 or any(manifests[0].get(key) != descriptor.get(key) for key in ('digest', 'size')):
        raise UnsafeImage('OCI index/inspection mismatch')
    if len(index.get('manifests', [])) != 1 or index['manifests'][0] != descriptor:
        raise UnsafeImage('image/index descriptor mismatch')

    def blob(item):
        digest = item['digest']
        if not re.fullmatch(r'sha256:[0-9a-f]{64}', digest):
            raise UnsafeImage('unsupported OCI digest')
        stream = image.extractfile('blobs/sha256/' + digest[7:])
        hashed = hashlib.sha256()
        size = 0
        while block := stream.read(CHUNK):
            hashed.update(block)
            size += len(block)
        if 'sha256:' + hashed.hexdigest() != digest or size != item['size']:
            raise UnsafeImage('OCI blob digest/size mismatch')
        return image.extractfile('blobs/sha256/' + digest[7:])

    manifest = json.load(blob(descriptor))
    if manifest['config']['digest'] != config_digest or blob(manifest['config']).read() != config_bytes:
        raise UnsafeImage('OCI manifest/config mismatch')
    if len(manifest['layers']) != len(entry['Layers']):
        raise UnsafeImage('OCI manifest/layer count mismatch')
    for item, name in zip(manifest['layers'], entry['Layers']):
        if name != 'blobs/sha256/' + item['digest'][7:]:
            raise UnsafeImage('OCI manifest/layer path mismatch')
        blob(item)
    return config_digest

def audit(archive, expected, source_hashes, expected_source, *, public_source_build=False):
    """Bind every layer and check application content/state; vendor scan is optional.

    public_source_build is for a fresh, reviewed git-archive build without
    private build inputs. It is not an assertion about an arbitrary local image.
    """
    if not re.fullmatch(r'[0-9a-f]{40}', expected_source):
        raise UnsafeImage('full expected source revision required')
    copied = {name: value for name, value in source_hashes.items() if name == 'package.yaml' or name.startswith('src/')}
    copied.update({'/usr/local/bin/start-easy-apply': source_hashes['deployment/start.sh'],
                   '/usr/local/bin/private-mcp-unix': source_hashes['deployment/private_mcp_unix.py']})
    expected_paths = {('opt/application/' + n if not n.startswith('/') else n.lstrip('/')): value for n, value in copied.items()}
    found = {}
    count = 0
    with tarfile.open(archive, 'r:') as image:
        manifest = json.load(image.extractfile('manifest.json'))
        if len(manifest) != 1:
            raise UnsafeImage('single image archive required')
        entry = manifest[0]
        config_bytes = image.extractfile(entry['Config']).read()
        config = json.loads(config_bytes)
        config_digest = verify_identity(image, entry, expected, config_bytes)
        if config.get('architecture') != 'arm64' or config.get('os') != 'linux':
            raise UnsafeImage('native Linux ARM64 required')
        labels = config.get('config', {}).get('Labels', {})
        if labels.get('org.opencontainers.image.revision') != expected_source or labels.get('org.opencontainers.image.source') != 'https://github.com/joshyorko/linkedin-easy-apply':
            raise UnsafeImage('source labels mismatch')
        scan(io.BytesIO(config_bytes), 'image config/history')
        diff_ids = config.get('rootfs', {}).get('diff_ids', [])
        if len(diff_ids) != len(entry['Layers']):
            raise UnsafeImage('layer count/config mismatch')
        for metadata in image.getmembers():
            if metadata.isfile() and metadata.name not in entry['Layers'] and metadata.name != entry['Config']:
                check_path(metadata.name)
                data = image.extractfile(metadata).read()
                scan(io.BytesIO(data), metadata.name)
                try:
                    json.loads(data)
                except (ValueError, UnicodeDecodeError):
                    raise UnsafeImage('unknown nonlayer metadata: ' + metadata.name) from None
        for variable in config.get('config', {}).get('Env', []):
            key, _, value = variable.partition('=')
            if re.search(r'(TOKEN|PASSWORD|SECRET|API_KEY)$', key, re.I) and value:
                raise UnsafeImage('credential environment variable: ' + key)
        for layer_name, diff_id in zip(entry['Layers'], diff_ids):
            raw_layer = LayerBytes(image.extractfile(layer_name))
            with tarfile.open(fileobj=raw_layer, mode='r|') as layer:
                for member in layer:
                    name = member.name.removeprefix('./')
                    path = PurePosixPath(name)
                    if path.is_absolute() or '..' in path.parts:
                        raise UnsafeImage('unsafe layer path')
                    if path.name.startswith('.wh.'):
                        if path.name == '.wh..wh..opq':
                            prefix = '' if path.parent == PurePosixPath('.') else str(path.parent) + '/'
                            found = {p: h for p, h in found.items() if not p.startswith(prefix)}
                        else:
                            target = str(path.parent / path.name[4:])
                            found = {p: h for p, h in found.items() if p != target and not p.startswith(target + '/')}
                    vendor_content = (public_source_build and name not in expected_paths
                                      and dependency_path(name))
                    if not member.isfile():
                        # These empty directories are declared by the exact public Dockerfile.
                        if not (member.isdir() and name.rstrip('/') in {
                            'var/lib/easy-apply/browser_context', 'var/lib/easy-apply/uploaded_files'}):
                            check_path(name, vendor_content=vendor_content)
                        if name in expected_paths:
                            raise UnsafeImage('nonregular packaged source: ' + name)
                        # Links have no hidden file bytes, but may point at credential paths.
                        if member.issym() or member.islnk():
                            target = member.linkname
                            if set(PurePosixPath(target).parts) & SENSITIVE_PARTS or PurePosixPath(target).name in SENSITIVE_NAMES:
                                raise UnsafeImage('sensitive link: ' + name)
                        continue
                    count += 1
                    stream = layer.extractfile(member)
                    if name in expected_paths:
                        digest = scan(stream, name)
                        if digest != expected_paths[name]:
                            raise UnsafeImage('packaged public source mismatch: ' + name)
                        found[name] = digest
                    else:
                        check_path(name, vendor_content=vendor_content)
                        if not vendor_content:
                            scan(stream, name)
            while raw_layer.read(CHUNK):
                pass
            if 'sha256:' + raw_layer.digest.hexdigest() != diff_id:
                raise UnsafeImage('layer bytes/config digest mismatch')
        if found != expected_paths:
            raise UnsafeImage('missing packaged public source or entrypoint')
    return {'source_revision': expected_source, 'image_id': expected['Id'], 'config_digest': config_digest,
            'platform': 'linux/arm64', 'scanned_layers': len(entry['Layers']), 'scanned_files': count,
            'packaged_sha256': found, 'checkout_source_sha256': source_hashes,
            'vendor_content_scan': not public_source_build, 'verdict': 'passed'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--inspect', type=Path, required=True)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--receipt', type=Path, required=True)
    parser.add_argument('--expected-source', required=True)
    parser.add_argument('--public-source-build', action='store_true',
                        help='Fresh reviewed public git-archive build only: no vendor content heuristics')
    args = parser.parse_args()
    source = public_files(args.source, args.expected_source)
    inspected = json.loads(args.inspect.read_text())
    if not isinstance(inspected, list) or len(inspected) != 1:
        raise UnsafeImage('single image inspection required')
    receipt = audit(args.archive, inspected[0], source, args.expected_source,
                    public_source_build=args.public_source_build)
    receipt.update(checkout_source_sha256=source, verdict='passed')
    args.receipt.write_text(json.dumps(receipt, indent=2) + '\n')
    print(json.dumps({key: receipt[key] for key in ('source_revision', 'image_id', 'platform', 'scanned_layers', 'scanned_files', 'verdict')}))


if __name__ == '__main__':
    try:
        main()
    except (UnsafeImage, ValueError, KeyError, OSError, tarfile.TarError) as error:
        raise SystemExit('Public image audit refused: ' + str(error))
