"""Public publication must reject historical secrets and unclassified state before upload."""
import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path
import tarfile

import pytest

spec = importlib.util.spec_from_file_location('image_audit', Path(__file__).parents[1] / 'scripts/audit_public_image.py')
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)
TEST_SOURCE = 'a' * 40
PUBLIC = {'package.yaml': b'name: synthetic\n', 'src/example.py': b'print("public")\n',
          'deployment/start.sh': b'exec action-server\n', 'deployment/private_mcp_unix.py': b'# public frontend\n'}
HASHES = {name: hashlib.sha256(value).hexdigest() for name, value in PUBLIC.items()}
PACKAGED = {'opt/application/' + name: value for name, value in PUBLIC.items() if name == 'package.yaml' or name.startswith('src/')}
PACKAGED.update({'usr/local/bin/start-easy-apply': PUBLIC['deployment/start.sh'],
                 'usr/local/bin/private-mcp-unix': PUBLIC['deployment/private_mcp_unix.py']})


def tar_bytes(files):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode='w') as archive:
        for name, value in files.items():
            member = tarfile.TarInfo(name)
            member.size = len(value)
            archive.addfile(member, io.BytesIO(value))
    return output.getvalue()


def image(tmp_path, additions=None, metadata=None, tamper=None):
    config = {'architecture': 'arm64', 'os': 'linux', 'config': {'Env': ['HOME=/home/app'], 'Labels': {
        'org.opencontainers.image.revision': TEST_SOURCE,
        'org.opencontainers.image.source': 'https://github.com/joshyorko/linkedin-easy-apply'}}, 'history': []}
    if metadata:
        config.update(metadata)
    layers = [dict(PACKAGED)]
    if tamper:
        layers[0].update(tamper)
    layers.extend(additions or [])
    layer_bytes = [tar_bytes(layer) for layer in layers]
    config['rootfs'] = {'type': 'layers', 'diff_ids': ['sha256:' + hashlib.sha256(layer).hexdigest() for layer in layer_bytes]}
    data = json.dumps(config).encode()
    files = {'config.json': data, 'manifest.json': json.dumps([{'Config': 'config.json',
             'Layers': [f'{i}/layer.tar' for i in range(len(layers))]}]).encode()}
    files.update({f'{i}/layer.tar': layer for i, layer in enumerate(layer_bytes)})
    path = tmp_path / 'image.tar'
    path.write_bytes(tar_bytes(files))
    return path, {'Id': 'sha256:' + hashlib.sha256(data).hexdigest()}


def test_clean_all_layers_and_source_match(tmp_path):
    path, expected = image(tmp_path, [{'usr/share/doc/public.txt': b'public dependency bytes'}])
    receipt = audit.audit(path, expected, HASHES, TEST_SOURCE)
    assert receipt['verdict'] == 'passed' and receipt['scanned_layers'] == 2
    assert receipt['scanned_files'] == 5
    assert receipt['packaged_sha256'] == {n: hashlib.sha256(v).hexdigest() for n, v in PACKAGED.items()}


def test_secret_in_deleted_layer_is_rejected(tmp_path):
    secret = b'ghp_' + b'A' * 36
    path, expected = image(tmp_path, [{'tmp/old.txt': secret}, {'tmp/.wh.old.txt': b''}])
    with pytest.raises(audit.UnsafeImage, match='credential signature') as error:
        audit.audit(path, expected, HASHES, TEST_SOURCE)
    assert secret.decode() not in str(error.value)


@pytest.mark.parametrize('path,data', [('tmp/data.sqlite', b'unknown'),
    ('tmp/data.bin', b'SQLite format 3\x00' + b'x' * 20), ('home/app/browser_context/Cookies', b'unknown'),
    ('home/app/.docker/config.json', b'unknown'), ('run/secrets/runtime-api-key', b'unknown')])
def test_unknown_state_and_credentials_refuse_upload(tmp_path, path, data):
    archive, expected = image(tmp_path, [{path: data}])
    with pytest.raises(audit.UnsafeImage):
        audit.audit(archive, expected, HASHES, TEST_SOURCE)


def test_config_history_credentials_are_rejected(tmp_path):
    path, expected = image(tmp_path, metadata={'history': [{'created_by': 'RUN echo ghp_' + 'B' * 36}]})
    with pytest.raises(audit.UnsafeImage, match='credential signature'):
        audit.audit(path, expected, HASHES, TEST_SOURCE)


def test_arbitrary_credential_environment_is_rejected(tmp_path):
    config = {'Env': ['APP_TOKEN=opaque-value'], 'Labels': {
        'org.opencontainers.image.revision': TEST_SOURCE,
        'org.opencontainers.image.source': 'https://github.com/joshyorko/linkedin-easy-apply'}}
    path, expected = image(tmp_path, metadata={'config': config})
    with pytest.raises(audit.UnsafeImage, match='credential environment'):
        audit.audit(path, expected, HASHES, TEST_SOURCE)


def test_tampered_public_source_is_rejected(tmp_path):
    path, expected = image(tmp_path, tamper={'opt/application/src/example.py': b'changed'})
    with pytest.raises(audit.UnsafeImage, match='source mismatch'):
        audit.audit(path, expected, HASHES, TEST_SOURCE)


def test_whiteout_of_required_source_is_rejected(tmp_path):
    path, expected = image(tmp_path, [{'opt/application/src/.wh.example.py': b''}])
    with pytest.raises(audit.UnsafeImage, match='missing packaged'):
        audit.audit(path, expected, HASHES, TEST_SOURCE)


def test_cross_chunk_secret_is_rejected(monkeypatch):
    monkeypatch.setattr(audit, 'CHUNK', 16)
    with pytest.raises(audit.UnsafeImage, match='credential signature'):
        audit.scan(io.BytesIO(b' ' * 14 + b'ghp_' + b'C' * 36), 'synthetic')


def test_digest_mismatch_is_rejected(tmp_path):
    path, expected = image(tmp_path)
    expected['Id'] = 'sha256:' + '0' * 64
    with pytest.raises(audit.UnsafeImage, match='digest mismatch'):
        audit.audit(path, expected, HASHES, TEST_SOURCE)


def test_expected_public_source_is_still_scanned(tmp_path):
    value = b'ghp_' + b'D' * 36
    path, expected = image(tmp_path, tamper={'opt/application/src/example.py': value})
    hashes = dict(HASHES, **{'src/example.py': hashlib.sha256(value).hexdigest()})
    with pytest.raises(audit.UnsafeImage, match='credential signature'):
        audit.audit(path, expected, hashes, TEST_SOURCE)


def rewrite_image(path, transform):
    with tarfile.open(path) as source:
        files = {m.name: source.extractfile(m).read() for m in source if m.isfile()}
    transform(files)
    path.write_bytes(tar_bytes(files))


def test_layer_bytes_are_bound_to_config(tmp_path):
    path, expected = image(tmp_path)
    rewrite_image(path, lambda files: files.update({'0/layer.tar': tar_bytes(dict(PACKAGED, **{'tmp/extra.txt': b'new'}))}))
    with pytest.raises(audit.UnsafeImage, match='layer bytes/config digest mismatch'):
        audit.audit(path, expected, HASHES, TEST_SOURCE)


def test_missing_layer_identity_is_rejected(tmp_path):
    path, expected = image(tmp_path)
    def remove_layer(files):
        manifest = json.loads(files['manifest.json']); manifest[0]['Layers'] = []
        files['manifest.json'] = json.dumps(manifest).encode()
    rewrite_image(path, remove_layer)
    with pytest.raises(audit.UnsafeImage, match='layer count/config mismatch'):
        audit.audit(path, expected, HASHES, TEST_SOURCE)


def test_link_own_path_cannot_hide_sensitive_state(tmp_path):
    path, expected = image(tmp_path)
    def add_link(files):
        output = io.BytesIO()
        with tarfile.open(fileobj=output, mode='w') as layer:
            for name, data in PACKAGED.items():
                member = tarfile.TarInfo(name); member.size = len(data); layer.addfile(member, io.BytesIO(data))
            member = tarfile.TarInfo('home/app/.ssh/id_rsa'); member.type = tarfile.SYMTYPE; member.linkname = '/tmp/public'
            layer.addfile(member)
        files['0/layer.tar'] = output.getvalue()
    rewrite_image(path, add_link)
    with pytest.raises(audit.UnsafeImage, match='profile path'):
        audit.audit(path, expected, HASHES, TEST_SOURCE)


def test_opaque_directory_cannot_hide_required_source(tmp_path):
    path, expected = image(tmp_path, [{'opt/application/src/.wh..wh..opq': b''}])
    with pytest.raises(audit.UnsafeImage, match='missing packaged'):
        audit.audit(path, expected, HASHES, TEST_SOURCE)


@pytest.mark.parametrize('whiteout', ['opt/application/.wh.src', '.wh..wh..opq'])
def test_directory_and_root_whiteouts_remove_required_source(tmp_path, whiteout):
    path, expected = image(tmp_path, [{whiteout: b''}])
    with pytest.raises(audit.UnsafeImage, match='missing packaged'):
        audit.audit(path, expected, HASHES, TEST_SOURCE)


def test_unknown_metadata_payload_is_rejected(tmp_path):
    path, expected = image(tmp_path)
    rewrite_image(path, lambda files: files.update({'unused-blob': b'unknown binary payload'}))
    with pytest.raises(audit.UnsafeImage, match='unknown nonlayer metadata'):
        audit.audit(path, expected, HASHES, TEST_SOURCE)


@pytest.mark.parametrize('repository', [None, {}, {'full_name': 'other/old-source'},
                                      {'full_name': 'joshyorko/linkedin-easy-apply'}])
def test_public_package_metadata_does_not_gate_actions_write(tmp_path, repository):
    result = run_package_visibility_check(tmp_path, {'visibility': 'public', 'repository': repository})
    assert result.returncode == 0, result.stderr


def test_missing_repository_metadata_is_allowed(tmp_path):
    assert run_package_visibility_check(tmp_path, {'visibility': 'public'}).returncode == 0


def test_private_package_is_still_rejected(tmp_path):
    result = run_package_visibility_check(tmp_path, {'visibility': 'private'})
    assert result.returncode != 0
    assert 'Existing package is not public' in result.stderr


def run_package_visibility_check(tmp_path, package):
    workflow = (Path(__file__).parents[1] / '.github/workflows/publish-image.yml').read_text()
    step = workflow.split('      - name: Verify existing public package visibility before any writer\n', 1)[1]
    body = step.split("          python3 - <<'PY'\n", 1)[1].split('          PY\n', 1)[0]
    (tmp_path / 'package.json').write_text(json.dumps(package))
    return subprocess.run([sys.executable, '-c', textwrap.dedent(body)],
                          env={**os.environ, 'RUNNER_TEMP': str(tmp_path)},
                          capture_output=True, text=True, check=False)


def oci_identity_fixture(tmp_path):
    config = b'{"architecture":"arm64"}'
    layer = b'synthetic layer bytes'
    def descriptor(data):
        return {'digest': 'sha256:' + hashlib.sha256(data).hexdigest(), 'size': len(data)}
    config_ref, layer_ref = descriptor(config), descriptor(layer)
    manifest = json.dumps({'config': config_ref, 'layers': [layer_ref]}).encode()
    manifest_ref = descriptor(manifest)
    def path(ref):
        return 'blobs/sha256/' + ref['digest'][7:]
    files = {path(config_ref): config, path(layer_ref): layer, path(manifest_ref): manifest,
             'index.json': json.dumps({'manifests': [manifest_ref]}).encode()}
    archive = tmp_path / 'oci.tar'
    archive.write_bytes(tar_bytes(files))
    return archive, {'Layers': [path(layer_ref)]}, {'Id': manifest_ref['digest'], 'Descriptor': manifest_ref}, config, files


def test_docker29_manifest_id_is_bound_to_config_and_all_layers(tmp_path):
    archive, entry, expected, config, _ = oci_identity_fixture(tmp_path)
    with tarfile.open(archive) as image:
        assert audit.verify_identity(image, entry, expected, config) == 'sha256:' + hashlib.sha256(config).hexdigest()


@pytest.mark.parametrize('target', ['layer', 'manifest', 'config'])
def test_docker29_tampered_blob_rejected(tmp_path, target):
    archive, entry, expected, config, files = oci_identity_fixture(tmp_path)
    key = {'layer': entry['Layers'][0], 'manifest': 'blobs/sha256/' + expected['Id'][7:],
           'config': 'blobs/sha256/' + hashlib.sha256(config).hexdigest()}[target]
    files[key] += b'tampered'
    archive.write_bytes(tar_bytes(files))
    with tarfile.open(archive) as image, pytest.raises(audit.UnsafeImage, match='digest/size mismatch'):
        audit.verify_identity(image, entry, expected, config)


def test_arbitrary_manifest_id_without_descriptor_rejected(tmp_path):
    archive, entry, expected, config, _ = oci_identity_fixture(tmp_path)
    expected.pop('Descriptor')
    with tarfile.open(archive) as image, pytest.raises(audit.UnsafeImage, match='digest mismatch'):
        audit.verify_identity(image, entry, expected, config)


def test_docker29_wrong_index_rejected(tmp_path):
    archive, entry, expected, config, files = oci_identity_fixture(tmp_path)
    files['index.json'] = b'{"manifests": []}'
    archive.write_bytes(tar_bytes(files))
    with tarfile.open(archive) as image, pytest.raises(audit.UnsafeImage, match='index/inspection mismatch'):
        audit.verify_identity(image, entry, expected, config)

def test_public_source_build_does_not_gate_on_vendor_signature_or_sample_db(tmp_path):
    path, expected = image(tmp_path, [{'usr/lib/vendor/example.so': b'ghp_' + b'V' * 36,
                                     'usr/share/vendor/sample.db': b'SQLite format 3\x00'}])
    with pytest.raises(audit.UnsafeImage):
        audit.audit(path, expected, HASHES, TEST_SOURCE)
    receipt = audit.audit(path, expected, HASHES, TEST_SOURCE, public_source_build=True)
    assert receipt['verdict'] == 'passed' and receipt['vendor_content_scan'] is False


@pytest.mark.parametrize('path,data', [
    ('opt/application/src/extra.py', b'ghp_' + b'Z' * 36),
    ('tmp/old.txt', b'ghp_' + b'Z' * 36),
    ('var/lib/easy-apply/datadir/private.db', b'SQLite format 3\x00'),
    ('usr/lib/vendor/.ssh/id_rsa', b'private'),
    ('var/lib/easy-apply/home/.actions/runtime-api-key', b'private'),
    ('var/lib/easy-apply/home/.actions/Default/Cookies', b'private'),
])
def test_source_build_still_rejects_application_secrets_and_private_state(tmp_path, path, data):
    archive, expected = image(tmp_path, [{path: data}])
    with pytest.raises(audit.UnsafeImage):
        audit.audit(archive, expected, HASHES, TEST_SOURCE, public_source_build=True)
