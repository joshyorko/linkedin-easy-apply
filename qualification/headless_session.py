"""Offline browser proof. Run only via scripts/qualify_headless_session.py."""

import os
import subprocess
import sys
from pathlib import Path

from playwright.sync_api import Error as BrowserError
from robocorp.tasks import task

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from linkedin.utils.browser_config import configure_browser
from linkedin.utils.session_readiness import SessionState, wait_for_session


@task
def synthetic_persistent_session():
    assert os.environ["EASY_APPLY_BROWSER_PREINSTALLED"] == "1"
    context = configure_browser(headless_mode=True)
    contender = subprocess.run(
        [
            sys.executable,
            "-c",
            "import fcntl,sys; f=open(sys.argv[1], 'a'); fcntl.flock(f, fcntl.LOCK_EX|fcntl.LOCK_NB)",
            str(
                Path(os.environ["EASY_APPLY_STATE_DIR"])
                / "browser_context/.manual-session.lock"
            ),
        ],
        capture_output=True,
        check=False,
    )
    assert contender.returncode != 0, "Concurrent profile lease was accepted"
    page = context.new_page()
    signed_in = '<nav class="global-nav"><button class="global-nav__me">Synthetic Me</button></nav>'
    fixtures = {
        "/feed/": signed_in,
        "/login": '<input name="session_key"><input name="session_password">',
        "/checkpoint/challenge": signed_in,
        "/unexpected": "<h1>Unexpected synthetic page</h1>",
        "/delayed": '<script>setTimeout(() => {history.replaceState(null,"","/feed/");document.body.innerHTML=\'<nav class="global-nav"><button class="global-nav__me">Synthetic Me</button></nav>\'}, 200)</script>',
    }
    from urllib.parse import urlsplit

    def route_request(route):
        url = urlsplit(route.request.url)
        # Fulfill locally; no request is ever continued to a network endpoint.
        if url.hostname in ("www.linkedin.com", "wrong-origin.invalid"):
            route.fulfill(
                content_type="text/html", body=fixtures.get(url.path, signed_in)
            )
        else:
            route.abort()

    context.route("**/*", route_request)
    assert not context.cookies()
    page.goto("https://www.linkedin.com/feed/")
    if os.environ["SYNTHETIC_PHASE"] == "write":
        page.evaluate('localStorage.setItem("synthetic", "persisted")')
    else:
        assert page.evaluate('localStorage.getItem("synthetic")') == "persisted"
    for path, expected in [
        ("/feed/", SessionState.AUTHENTICATED),
        ("/login", SessionState.SIGN_IN_REQUIRED),
        ("/checkpoint/challenge", SessionState.VERIFICATION_REQUIRED),
        ("/delayed", SessionState.AUTHENTICATED),
        ("/unexpected", SessionState.UNCERTAIN),
    ]:
        page.goto("https://www.linkedin.com" + path)
        assert wait_for_session(page, 1000) is expected, path
    page.goto("https://wrong-origin.invalid/feed/")
    assert wait_for_session(page, 0) is SessionState.UNCERTAIN
    print("Browser version:", context.browser.version)
    print("Sandbox requested: chromium_sandbox=True; no sandbox-disabling flag")
    # The shell may not implement chrome://sandbox. Report, never infer, its status.
    try:
        page.goto("chrome://sandbox", timeout=2000)
        sandbox = page.locator("body").inner_text(timeout=2000)
        print("Sandbox self-report:", "adequately sandboxed" in sandbox)
    except BrowserError:
        print("Sandbox self-report: unavailable in selected executable")
    assert not context.cookies()
    context.close()
    print(
        "PASS:",
        os.environ["SYNTHETIC_PHASE"],
        "local fixtures, synthetic persistence, absent cookies, clean closure",
    )
