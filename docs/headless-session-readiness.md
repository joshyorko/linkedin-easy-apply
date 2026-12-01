# Headless session readiness

Ordinary actions keep their existing Chromium/headless defaults and persistent
`EASY_APPLY_STATE_DIR/browser_context` location. Both configuration helpers now
use the same implementation. It requests Chromium sandboxing and TLS verification,
disables automatic browser screenshots, and holds the manual workflow's
`.manual-session.lock` until context closure. A busy lease or failed launch stops
execution; no lock is removed and no insecure fallback is attempted.

`set_browser_context(headless_mode=True)` checks the existing session without
requiring or entering credentials. Authentication requires the exact HTTPS
`www.linkedin.com` origin and a visible account navigation indicator. Login walls,
checkpoint/CAPTCHA/MFA, access denial, unexpected origins/pages and failures stop
protected operations. Readiness polls for at most ten seconds, rather than treating
elapsed time or a URL containing `feed` as proof of authentication.

The existing `success` status and response fields remain compatible. Additive
failure statuses are `sign_in_required`, `verification_required`, `timeout`,
`browser_error` (including network failures), and `uncertain`. Diagnostics contain
only states: no current URL, credentials, cookies, DOM dumps or authentication
screenshots. Robocorp logging is suppressed inside the readiness boundary.

Human sign-in/MFA must use the existing owner-approved private UI and exclusive
maintenance window described in [manual-browser-session.md](../deployment/manual-browser-session.md).
Close that UI cleanly, then invoke the readiness action again. Headed mode on the
readiness action does not authorize credential entry, CAPTCHA solving or a timed
human-login wait. A failed readiness check never performs automatic login retries.

The legacy parallel action is fail-closed: its raw Playwright workers copy the
profile and explicitly disable sandboxing. Use `search_linkedin_easy_apply` for
the qualified configuration path. Reworking parallel search is outside this issue.

## Provisioned browsers

Normal bootstrap retains Robocorp's supported `install=None` behavior. Operators
who have already provisioned a compatible browser can explicitly set
`EASY_APPLY_BROWSER_PREINSTALLED=1` to use `browser.configure(install=False)`.
An optional absolute `EASY_APPLY_BROWSER_EXECUTABLE` selects the preinstalled
binary through supported persistent `browser.context(executable_path=...)` and
also disables installation. Invalid settings fail closed. No PATH search,
monkey patch, fallback binary, certificate override or dependency change is used.
The operator must provide a browser matching the installed Playwright manifest.
A shell passing a stateless render is not sufficient qualification.

Run the account-free proof inside the existing pinned package environment:

```sh
python scripts/qualify_headless_session.py --executable /absolute/path/to/preinstalled/browser
```

The runner clears inherited environment variables, disables dotenv, allocates a
disposable runtime/profile directory, and runs two separate Robocorp task processes.
All fixture requests are fulfilled in memory or aborted; none are sent to LinkedIn.
It tests signed-in, signed-out, delayed redirect, checkpoint, unexpected page and
wrong-origin states, rejects a competing profile lease, verifies absent cookies,
and preserves only synthetic localStorage across clean closure and reopen.
Unit fixtures additionally cover timeout, browser/network exceptions, denial,
redaction and rejection before downstream job work. Temporary state is removed.
The runner exits 2 if the selected browser differs from Playwright's manifest,
even when the fixtures pass. It never downloads a browser.

## Qualification receipt — 2026-12-01

Source base/current main: `b6c890dfae0f951fc83cacc359197da195f0b8d5`.
PR #15 head `9bea45c090df1321c48cc948e5f8d1d62be7412c` only adds a
truststore pin; this change does not touch its manifest or any dependency pins.

Before edits, both `_ensure_logged_in` helpers returned `None` without error for
a synthetic checkpoint page. The regression test failed for both helpers before
the shared guard was implemented.

Local identities: Linux x86_64; Python 3.12.11; Actions Runtime executable reports
1.1.2; Actions Core 1.1.0; robocorp-browser 2.3.5; robocorp-log 3.0.1;
Playwright 1.65.2. All direct application PyPI pins match `package.yaml`.
Test-only pytest 9.2.0/ruff 0.17.6 were loaded offline into a disposable environment
(the pinned ruff 0.11.12 was unavailable offline); no
existing runtime environment was changed.

Full installed Chrome 158.0.8127.88, selected at `/opt/google/chrome/chrome`,
failed Robocorp's persistent launch with `chromium_sandbox=True`:

```text
FATAL:chrome/browser/process_singleton_posix.cc:297
Check failed: . socket() failed: Operation not permitted (1)
```

The provisioned `chromium_headless_shell-1248` executable
`chrome-headless-shell-linux64/chrome-headless-shell` reports 156.0.8078.4.
It passed the actual Robocorp persistent-context fixture in two processes,
including clean closure/reopen, synthetic storage, absent cookies and exclusive
lease rejection. Sandboxing was explicitly requested; `chrome://sandbox` was
unavailable, so its internal sandbox self-report is **unverified**. No sandbox-
disabling flag, added capability, TLS bypass or VM workaround was used.
Installed Playwright expects Chromium 159.0.8154.6/revision 1255, so this is partial
fixture evidence, **not matched-version browser qualification or live login proof**.
No compatible shell was found in the inspected provisioned browser locations.

The initial full suite exposed VM socket restrictions and an older cached Actions
Core environment. A path-only unit test also reached the eager launcher and its
normal download path; that download failed, and the test now mocks the context
boundary. Subsequent checks use preinstalled/no-download mode. No browser was
downloaded. The corrected offline suite uses the pinned Actions Core and exercises
the actual Runtime 1.1.2 fresh-worker loader; the Unix-socket test file remains
blocked by `socket(AF_UNIX) -> PermissionError: [Errno 1] Operation not permitted`.
Authenticated loopback HTTP/MCP acceptance and normal server socket startup are
therefore unverified in this VM. No attempt was made to bypass this restriction.

No real profile, account, credentials, cookies, MFA/CAPTCHA automation, submission,
remote service or deployment was used. Matching-browser sandbox acceptance and
real authentication remain separate operator gates.

Final offline check: `pytest tests -q -p no:cacheprovider
--ignore=tests/test_private_mcp_unix.py` with a synthetic HOME/database/runtime root,
preinstalled mode and `EASY_APPLY_RUNTIME_PRELOAD` pointing at the installed 1.1.2
loader: **130 passed, 21 skipped, 33 subtests passed**. The two warnings concern an
existing JavaScript regex escape in `apply_core.py`. Focused Ruff checks pass for
the new modules, readiness action, fixtures and tests. Existing manifest bytes,
RCC, Runtime and manual launcher/security policy are unchanged.
