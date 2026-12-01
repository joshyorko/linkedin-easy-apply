"""Qualify already-obtained official archives on an authorized local dev host.

Run with CPython 3.12 and playwright==1.65.2, robocorp-browser==2.3.5.
No upstream downloads, external pages, application imports, or persistent cache.
"""

import functools
import hashlib
import http.server
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import threading
import zipfile


def main():
    assert sys.version_info[:2] == (3, 12)
    assert platform.system() == "Linux" and platform.machine() == "x86_64"
    assert importlib.metadata.version("playwright") == "1.65.2"
    assert importlib.metadata.version("robocorp-browser") == "2.3.5"
    archives = Path(sys.argv[1]).resolve()
    manifest = json.loads(Path(__file__).with_name("manifest.json").read_text())
    requested = []

    class Handler(http.server.SimpleHTTPRequestHandler):
        def do_GET(self):
            requested.append(self.path)
            super().do_GET()

    with tempfile.TemporaryDirectory(prefix="pw-artifact-check-") as temporary:
        root = Path(temporary)
        repository = root / "repository"
        for artifact in manifest["artifacts"]:
            archive = archives / artifact["filename"]
            assert archive.stat().st_size == artifact["size_bytes"]
            with archive.open("rb") as stream:
                assert hashlib.file_digest(stream, "sha256").hexdigest() == artifact["sha256"]
            with zipfile.ZipFile(archive) as zipped:
                assert zipped.testzip() is None
            destination = repository / artifact["repository_path"]
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.symlink_to(archive)

        os.environ["HOME"] = str(root / "home")
        from robocorp.browser._engines import browsers_path

        cache = browsers_path(isolated=False)
        assert cache == root / "home/.robocorp/playwright"
        os.environ["RCC_HOLOTREE_SPACE_ROOT"] = str(root / "holotree")
        assert browsers_path(isolated=True) == root / "holotree/robocorp/playwright"
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(cache)
        # The repository is loopback-only. Keep external proxy policy unchanged.
        for key in ("NO_PROXY", "no_proxy"):
            os.environ[key] = ",".join(filter(None, [os.environ.get(key), "127.0.0.1"]))
        for key in ("PLAYWRIGHT_CHROMIUM_DOWNLOAD_HOST", "PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD",
                    "PLAYWRIGHT_SKIP_VALIDATE_HOST_REQUIREMENTS"):
            os.environ.pop(key, None)
        handler = functools.partial(Handler, directory=str(repository))
        with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            os.environ["PLAYWRIGHT_DOWNLOAD_HOST"] = f"http://127.0.0.1:{server.server_port}"
            try:
                subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=True)
            finally:
                server.shutdown()
                thread.join()
        assert set(requested) == {"/" + a["repository_path"] for a in manifest["artifacts"]}
        print(json.dumps({"install": "passed", "requests": requested,
                          "cache_directories": sorted(p.name for p in cache.iterdir()),
                          "robocorp_cache_contract": "passed"}), flush=True)
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            for channel in (None, "chromium"):
                # Require the sandbox. Do not weaken host security for a smoke test.
                browser = playwright.chromium.launch(headless=True, channel=channel, chromium_sandbox=True)
                page = browser.new_page()
                page.route("**/*", lambda route: route.abort())
                page.set_content('<label>Name<input aria-label="Name"></label><p id="result"></p>')
                page.get_by_label("Name").fill("synthetic-only")
                assert page.get_by_label("Name").input_value() == "synthetic-only"
                page.locator("#result").evaluate("node => node.textContent = 'passed'")
                assert page.locator("#result").inner_text() == "passed"
                print(json.dumps({"synthetic_html": "passed", "channel": channel,
                                  "browser_version": browser.version, "sandbox": True}), flush=True)
                browser.close()


if __name__ == "__main__":
    main()
