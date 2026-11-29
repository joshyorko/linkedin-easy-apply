"""Fresh worker collection must not rely on catalog-discovery import order."""
import ast
import importlib.metadata
import os
from pathlib import Path
import subprocess
import sys
import unittest
import tempfile

ROOT = Path(__file__).parents[1]
SOURCE = ROOT / 'src'
PACKAGES = ('search_actions', 'apply_actions', 'ai_actions', 'server_actions')
ACTION_FILES = sorted(path for package in PACKAGES for path in (SOURCE / 'linkedin' / package).glob('*.py')
                      if any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.decorator_list
                             for node in ast.parse(path.read_text()).body))
RUNTIME_CASES = (
    ('search_actions/search.py', 'search_linkedin_easy_apply', {'query': 'synthetic', 'max_jobs': 1}),
    ('apply_actions/apply.py', 'apply_to_single_job', {'job_id': 'synthetic'}),
    ('ai_actions/enrichment.py', 'get_job_fit_analysis', {'job_id': 'synthetic'}),
    ('server_actions/monitoring.py', 'list_runs', {}),
)

PROBE = '''
import importlib, importlib.util, json, socket, subprocess, sys
from pathlib import Path
from importlib.metadata import version
assert version('actions-core') == '1.1.0'
def denied(*args, **kwargs):
    raise AssertionError('No network, browser or child action processes permitted')
socket.create_connection = denied
socket.socket.connect = denied
socket.socket.connect_ex = denied
subprocess.Popen = denied
path = Path(sys.argv[1])
if len(sys.argv) > 2:
    runtime = Path(sys.argv[2])
    sys.path.insert(0, str(runtime.parent))
    spec = importlib.util.spec_from_file_location('pinned_runtime_preload', runtime)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    from actions._action import Action
    calls = []
    def synthetic_run(self, **kwargs):
        calls.append(self.name)
        return {'synthetic': True}
    Action.run = synthetic_run
    replies = []
    class Writer:
        def write(self, reply):
            replies.append(reply)
    handler = object.__new__(module.MessagesHandler)
    handler._jsonrpc_stream_writer = Writer()
    inputs = Path('input.json')
    inputs.write_text(sys.argv[4])
    handler._on_message({'command': 'run_action', 'action_name': sys.argv[3],
        'action_file': str(path), 'input_json': str(inputs.resolve()),
        'robot_artifacts': str(Path('artifacts').resolve()),
        'result_json': str(Path('result.json').resolve()),
        'headers': {}, 'cookies': {}, 'reuse_process': False, 'cwd': str(Path.cwd())})
    assert replies == [{'returncode': 0}], replies
    assert calls == [sys.argv[3]], calls
else:
    from actions._collect_actions import collect_actions
    from actions._customization._plugin_manager import PluginManager
    actions = list(collect_actions(PluginManager(), path))
    assert actions
package = importlib.import_module('linkedin.' + path.parent.name)
for name in package.__all__:
    exported = getattr(package, name)
    assert callable(exported)
    assert getattr(package, name) is exported
namespace = {}
exec('from ' + package.__name__ + ' import *', namespace)
assert all(namespace[name] is getattr(package, name) for name in package.__all__)
try:
    getattr(package, 'unknown_synthetic_export')
except AttributeError:
    pass
else:
    raise AssertionError('Unknown package export was accepted')
print('PASS: fresh import and compatibility exports')
'''


def runtime_preload():
    configured = os.environ.get('EASY_APPLY_RUNTIME_PRELOAD')
    if configured:
        return Path(configured)
    try:
        distribution = importlib.metadata.distribution('actions-runtime')
    except importlib.metadata.PackageNotFoundError:
        return None
    if distribution.version != '1.1.2':
        raise AssertionError('Runtime loader qualification requires 1.1.2')
    return distribution.locate_file('actions/server/_preload_actions/preload_actions_server_main.py')


class ActionPackageImportTests(unittest.TestCase):
    def probe(self, path, extra=()):
        with tempfile.TemporaryDirectory(prefix='fresh-action-import-') as directory:
            root = Path(directory)
            env = {'HOME': directory, 'PYTHONPATH': os.pathsep.join((str(SOURCE), os.environ.get('PYTHONPATH', ''))),
                   'PYTHON_DOTENV_DISABLED': '1', 'DATABASE_TYPE': 'sqlite',
                   'SQLITE_PATH': str(root / 'must-not-exist.sqlite')}
            result = subprocess.run([sys.executable, '-c', PROBE, str(path), *extra], cwd=root,
                                    env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertFalse(list(root.rglob('*.sqlite')))

    def test_each_action_file_in_a_fresh_worker(self):
        self.assertTrue(ACTION_FILES)
        for path in ACTION_FILES:
            with self.subTest(module=str(path.relative_to(SOURCE))):
                self.probe(path)

    def test_pinned_runtime_loader_with_synthetic_execution_boundary(self):
        import json
        runtime = runtime_preload()
        if runtime is None:
            self.skipTest('Pinned Runtime loader runs in native qualification or with EASY_APPLY_RUNTIME_PRELOAD')
        self.assertTrue(runtime.is_file())
        for relative, name, inputs in RUNTIME_CASES:
            with self.subTest(module=relative):
                self.probe(SOURCE / 'linkedin' / relative, (str(runtime), name, json.dumps(inputs)))


if __name__ == '__main__':
    unittest.main()
