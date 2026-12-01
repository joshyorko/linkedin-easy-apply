"""Run two offline Robocorp task processes with one disposable profile; no downloads."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executable", required=True, type=Path)
    args = parser.parse_args()
    executable = args.executable.resolve(strict=True)
    root = Path(__file__).resolve().parents[1]
    from importlib.metadata import version

    assert version("robocorp-browser") == "2.3.5"
    print(
        "Python:",
        sys.version.split()[0],
        "Robocorp:",
        version("robocorp-browser"),
        "Playwright:",
        version("playwright"),
        flush=True,
    )
    print("Executable:", executable, flush=True)
    import playwright

    manifest = Path(playwright.__file__).parent / "driver/package/browsers.json"
    expected = next(
        item["browserVersion"]
        for item in json.loads(manifest.read_text())["browsers"]
        if item["name"] == "chromium-headless-shell"
    )
    selected = subprocess.check_output(
        [str(executable), "--version"], text=True
    ).strip()
    print("Selected:", selected, "Expected Chromium:", expected, flush=True)
    compatible = expected in selected
    with tempfile.TemporaryDirectory(
        prefix="codex-headless-session-", dir=os.environ.get("TMPDIR", "/tmp")
    ) as scratch:
        for phase in ("write", "read"):
            environment = {
                "PATH": os.defpath,
                "HOME": scratch,
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHON_DOTENV_DISABLED": "1",
                "EASY_APPLY_STATE_DIR": scratch,
                "EASY_APPLY_BROWSER_PREINSTALLED": "1",
                "EASY_APPLY_BROWSER_EXECUTABLE": str(executable),
                "SYNTHETIC_PHASE": phase,
            }
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "robocorp.tasks",
                    "run",
                    str(root / "qualification/headless_session.py"),
                    "--output-dir",
                    str(Path(scratch) / phase),
                ],
                cwd=scratch,
                env=environment,
                check=True,
                timeout=60,
            )
    if not compatible:
        print(
            "BLOCKED: selected browser differs from installed Playwright manifest; fixture success is not matched-version qualification."
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
