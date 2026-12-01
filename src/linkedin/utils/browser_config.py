"""One persistent Chromium configuration, with no insecure launch fallback."""

import fcntl
import os
from pathlib import Path

from robocorp import browser, log

from .runtime_paths import runtime_path
from .session_readiness import SessionNotReady, SessionState


@log.suppress
def configure_browser(headless_mode: bool = False):
    profile = runtime_path("browser_context").resolve()
    profile.mkdir(parents=True, exist_ok=True)
    lease = (profile / ".manual-session.lock").open("a")
    try:
        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        preinstalled = os.getenv("EASY_APPLY_BROWSER_PREINSTALLED", "0")
        if preinstalled not in ("0", "1"):
            raise ValueError("Invalid preinstalled setting")
        executable = os.getenv("EASY_APPLY_BROWSER_EXECUTABLE")
        options = {"chromium_sandbox": True}
        if executable:
            path = Path(executable)
            if not path.is_absolute() or not path.is_file():
                raise ValueError("Invalid browser executable")
            options["executable_path"] = str(path)
        browser.configure(
            screenshot="off",
            headless=headless_mode,
            browser_engine="chromium",
            persistent_context_directory=str(profile),
            install=False if preinstalled == "1" or executable else None,
        )
        browser.configure_context(ignore_https_errors=False)
        context = browser.context(**options)
        context.on("close", lambda _: lease.close())
        return context
    except Exception:  # noqa: BLE001 - redact browser diagnostics at this boundary
        lease.close()
        raise SessionNotReady(SessionState.BROWSER_ERROR) from None
