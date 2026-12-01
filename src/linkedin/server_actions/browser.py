from actions import action
from robocorp import browser, log

from ..utils.browser_config import configure_browser
from ..utils.responses import BrowserContextResponse
from ..utils.session_readiness import (
    SessionNotReady,
    SessionState,
    navigate,
    wait_for_session,
)


@action
def set_browser_context(headless_mode: bool = True) -> BrowserContextResponse:
    """Check the persistent session. Sign-in/MFA requires the private human UI.

    Args:
        headless_mode: Run ordinary session checks without a headed browser.

    No credentials are required for an existing authenticated session. This action
    does not enter credentials or wait for unattended human authentication.
    """
    with log.suppress():
        page = None
        try:
            configure_browser(headless_mode=headless_mode)
            page = browser.page()
            navigate(page, "https://www.linkedin.com/feed/")
            state = wait_for_session(page)
        except SessionNotReady as exc:
            state = exc.state
        except Exception:  # noqa: BLE001 - never log authentication diagnostics
            state = SessionState.BROWSER_ERROR
        finally:
            if page is not None:
                try:
                    page.close()
                except Exception:  # noqa: BLE001 - redact close diagnostics
                    state = SessionState.BROWSER_ERROR
        authenticated = state is SessionState.AUTHENTICATED
        return BrowserContextResponse(
            result="LinkedIn login successful."
            if authenticated
            else f"Browser session: {state.value}.",
            success=authenticated,
            status="success" if authenticated else state.value,
            recommendation=None
            if authenticated
            else "Use the approved private human sign-in workflow; close it cleanly before checking again.",
        )
