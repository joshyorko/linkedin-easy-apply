"""Bounded, redacted authentication boundary. Human sign-in is separate."""

from enum import Enum
from time import monotonic
from urllib.parse import urlsplit

from actions import ActionError
from playwright.sync_api import TimeoutError as BrowserTimeout
from robocorp import log


class SessionState(str, Enum):
    AUTHENTICATED = "authenticated"
    SIGN_IN_REQUIRED = "sign_in_required"
    VERIFICATION_REQUIRED = "verification_required"
    TIMEOUT = "timeout"
    BROWSER_ERROR = "browser_error"
    UNCERTAIN = "uncertain"


class SessionNotReady(ActionError):
    def __init__(self, state: SessionState):
        self.state = state
        super().__init__(
            f"Browser session: {state.value}. Use the approved private human sign-in workflow if required."
        )


# Return booleans only: never copy DOM contents, URLs or authentication material.
_SIGNALS = r"""() => {
    const visible = selector => Array.from(document.querySelectorAll(selector)).some(
        e => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden');
    return {
        trusted_origin: location.origin === 'https://www.linkedin.com',
        blocked_path: /checkpoint|challenge|captcha|\/uas\/|access-denied/i.test(location.pathname),
        login_path: /^\/(login|authwall|signup)/i.test(location.pathname),
        verification: visible('input[name="pin"], input[autocomplete="one-time-code"], iframe[src*="captcha"], #captcha-internal'),
        signed_out: visible('input[name="session_key"], input[name="session_password"], #username, #password'),
        authenticated: visible('.global-nav__me, .global-nav a[href^="/in/"], .global-nav a[href^="https://www.linkedin.com/in/"]'),
        loading: document.readyState !== 'complete'
    };
}"""


@log.suppress
def wait_for_session(page, timeout_ms: int = 10000) -> SessionState:
    deadline = monotonic() + max(0, timeout_ms) / 1000
    loading = False
    try:
        while True:
            url = urlsplit(page.url)
            if url.scheme == "https" and url.netloc == "www.linkedin.com":
                path = url.path.lower()
                if any(
                    part in path
                    for part in (
                        "checkpoint",
                        "challenge",
                        "captcha",
                        "/uas/",
                        "access-denied",
                    )
                ):
                    return SessionState.VERIFICATION_REQUIRED
                signals = page.evaluate(_SIGNALS)
                if signals.get("trusted_origin") is not True:
                    return SessionState.UNCERTAIN
                if (
                    signals.get("blocked_path") is True
                    or signals["verification"] is True
                ):
                    return SessionState.VERIFICATION_REQUIRED
                if (
                    signals.get("login_path") is True
                    or path.startswith(("/login", "/authwall", "/signup"))
                    or signals["signed_out"] is True
                ):
                    return SessionState.SIGN_IN_REQUIRED
                if signals["authenticated"] is True:
                    return SessionState.AUTHENTICATED
                loading = signals["loading"] is True
            elif page.url != "about:blank":
                return SessionState.UNCERTAIN
            else:
                loading = True
            remaining = deadline - monotonic()
            if remaining <= 0:
                return SessionState.TIMEOUT if loading else SessionState.UNCERTAIN
            page.wait_for_timeout(min(100, remaining * 1000))
    except BrowserTimeout:
        return SessionState.TIMEOUT
    except Exception:  # noqa: BLE001 - redact browser diagnostics at this boundary
        return SessionState.BROWSER_ERROR


@log.suppress
def require_session(page) -> None:
    state = wait_for_session(page)
    if state is not SessionState.AUTHENTICATED:
        raise SessionNotReady(state)


@log.suppress
def navigate(page, url: str) -> None:
    """Discard potentially credential-bearing browser exception diagnostics."""
    try:
        response = page.goto(url, timeout=10000, wait_until="domcontentloaded")
        if response is not None and response.status >= 400:
            state = (
                SessionState.VERIFICATION_REQUIRED
                if response.status in (401, 403, 429)
                else SessionState.BROWSER_ERROR
            )
            raise SessionNotReady(state)
    except SessionNotReady:
        raise
    except BrowserTimeout:
        raise SessionNotReady(SessionState.TIMEOUT) from None
    except Exception:  # noqa: BLE001 - redact browser diagnostics at this boundary
        raise SessionNotReady(SessionState.BROWSER_ERROR) from None
