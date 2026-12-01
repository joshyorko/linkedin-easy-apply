"""Synthetic session boundaries; no accounts or network."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from actions import ActionError
from playwright.sync_api import TimeoutError as BrowserTimeout

from linkedin.utils import apply_tools, browser_config, tools
from linkedin.utils import session_readiness as readiness


class ExistingBoundaryTests(unittest.TestCase):
    def test_helpers_reject_checkpoint_without_job_work(self):
        for module in (tools, apply_tools):
            page = Mock()
            page.url = "https://www.linkedin.com/checkpoint/challenge"
            with self.subTest(module=module.__name__):
                with self.assertRaises(ActionError):
                    module._ensure_logged_in(page)
                page.goto.assert_not_called()


def synthetic_page(url="https://www.linkedin.com/feed/", **signals):
    page = Mock()
    page.url = url
    page.evaluate.return_value = {
        "trusted_origin": True,
        "verification": False,
        "signed_out": False,
        "authenticated": False,
        "loading": False,
    } | signals
    return page


class ReadinessTests(unittest.TestCase):
    def test_signed_in_requires_origin_and_visible_session_indicator(self):
        for url in (
            "https://www.linkedin.com/feed/",
            "https://www.linkedin.com/jobs/search/",
        ):
            self.assertEqual(
                readiness.wait_for_session(synthetic_page(url, authenticated=True), 0),
                readiness.SessionState.AUTHENTICATED,
            )
        for url in (
            "https://evil.invalid/feed/",
            "https://www.linkedin.com.evil.invalid/feed/",
            "http://www.linkedin.com/feed/",
            "https://user:secret@www.linkedin.com/feed/",
        ):
            self.assertEqual(
                readiness.wait_for_session(synthetic_page(url, authenticated=True), 0),
                readiness.SessionState.UNCERTAIN,
            )

    def test_navigation_race_cannot_accept_another_origin_or_checkpoint(self):
        for signals, expected in [
            ({"trusted_origin": False}, readiness.SessionState.UNCERTAIN),
            ({"blocked_path": True}, readiness.SessionState.VERIFICATION_REQUIRED),
        ]:
            page = synthetic_page(authenticated=True, **signals)
            self.assertEqual(readiness.wait_for_session(page, 0), expected)

    def test_feed_url_alone_is_not_authentication(self):
        self.assertEqual(
            readiness.wait_for_session(synthetic_page(), 0),
            readiness.SessionState.UNCERTAIN,
        )

    def test_terminal_states_override_authenticated_indicator(self):
        cases = [
            ("/login", {}, readiness.SessionState.SIGN_IN_REQUIRED),
            ("/feed/", {"signed_out": True}, readiness.SessionState.SIGN_IN_REQUIRED),
            ("/checkpoint/challenge", {}, readiness.SessionState.VERIFICATION_REQUIRED),
            (
                "/feed/",
                {"verification": True},
                readiness.SessionState.VERIFICATION_REQUIRED,
            ),
        ]
        for path, signals, expected in cases:
            with self.subTest(path=path, signals=signals):
                page = synthetic_page(
                    "https://www.linkedin.com" + path, authenticated=True, **signals
                )
                self.assertEqual(readiness.wait_for_session(page, 0), expected)

    def test_delayed_readiness_and_loading_deadline(self):
        page = synthetic_page()
        page.evaluate.side_effect = [
            {
                "trusted_origin": True,
                "verification": False,
                "signed_out": False,
                "authenticated": False,
                "loading": True,
            },
            {
                "trusted_origin": True,
                "verification": False,
                "signed_out": False,
                "authenticated": True,
                "loading": False,
            },
        ]
        self.assertEqual(
            readiness.wait_for_session(page, 1000), readiness.SessionState.AUTHENTICATED
        )
        self.assertEqual(
            readiness.wait_for_session(synthetic_page(loading=True), 0),
            readiness.SessionState.TIMEOUT,
        )

    def test_browser_exceptions_are_typed_and_redacted(self):
        for error, state in [
            (BrowserTimeout("secret URL"), readiness.SessionState.TIMEOUT),
            (RuntimeError("secret cookie"), readiness.SessionState.BROWSER_ERROR),
        ]:
            page = synthetic_page()
            page.evaluate.side_effect = error
            self.assertEqual(readiness.wait_for_session(page, 0), state)
            page.goto.side_effect = error
            with self.assertRaises(readiness.SessionNotReady) as exc:
                readiness.navigate(page, "https://www.linkedin.com/feed/")
            self.assertNotIn("secret", str(exc.exception))

    def test_http_denial_stops_before_session_or_job_operations(self):
        page = synthetic_page(authenticated=True)
        page.goto.return_value.status = 403
        with self.assertRaises(readiness.SessionNotReady) as exc:
            readiness.navigate(page, "https://www.linkedin.com/feed/")
        self.assertEqual(
            exc.exception.state, readiness.SessionState.VERIFICATION_REQUIRED
        )
        page.evaluate.assert_not_called()

    def test_action_accepts_existing_session_without_credentials(self):
        from linkedin.server_actions import browser as action_module

        page = synthetic_page(authenticated=True)
        with (
            patch.object(action_module, "configure_browser"),
            patch.object(action_module.browser, "page", return_value=page),
            patch.object(action_module, "navigate"),
        ):
            result = action_module.set_browser_context()
        self.assertTrue(result.success)
        self.assertEqual(result.status, "success")
        page.close.assert_called_once()

    def test_search_stops_before_job_collection_and_screenshots(self):
        from linkedin.search_actions import search

        page = synthetic_page("https://www.linkedin.com/checkpoint/challenge")
        with (
            patch.object(search, "configure_browser"),
            patch.object(search.browser, "page", return_value=page),
            patch.object(search, "navigate"),
            patch.object(search, "setup_logging"),
            patch.object(search, "cleanup_logging"),
            patch.object(search, "log_section_start"),
            patch.object(search, "log_error") as log_error,
            patch.object(search, "_collect_job_ids_with_pagination") as collect,
            self.assertRaises(readiness.SessionNotReady),
        ):
            search.search_linkedin_easy_apply("synthetic", skip_ai_enrichment=True)
        collect.assert_not_called()
        log_error.assert_not_called()

    def test_job_detail_and_apply_core_stop_on_challenge(self):
        from linkedin.utils.apply_core import _apply_to_job_core

        page = synthetic_page("https://www.linkedin.com/checkpoint/challenge")
        with (
            patch.object(tools, "navigate"),
            self.assertRaises(readiness.SessionNotReady),
        ):
            tools._extract_from_job_page(page, "synthetic", "synthetic")
        with (
            patch("linkedin.utils.apply_core.navigate"),
            self.assertRaises(readiness.SessionNotReady),
        ):
            _apply_to_job_core(page, "synthetic", "synthetic", "", "", {}, {}, False)
        page.get_by_role.assert_not_called()

    def test_parallel_fails_before_any_browser_launch(self):
        from linkedin.search_actions.parallel_search import (
            parallel_search_linkedin_easy_apply,
        )

        with patch("linkedin.search_actions.parallel_search.sync_playwright") as start:
            with self.assertRaises(ActionError):
                parallel_search_linkedin_easy_apply("synthetic")
            start.assert_not_called()


class ConfigurationTests(unittest.TestCase):
    def test_launch_is_sandboxed_tls_verified_and_no_download_when_requested(self):
        with tempfile.TemporaryDirectory() as directory:
            context = Mock()
            callbacks = []
            context.on.side_effect = lambda event, callback: callbacks.append(callback)
            with (
                patch.dict(
                    "os.environ",
                    {
                        "EASY_APPLY_STATE_DIR": directory,
                        "EASY_APPLY_BROWSER_PREINSTALLED": "1",
                    },
                    clear=True,
                ),
                patch.object(browser_config.browser, "configure") as configure,
                patch.object(
                    browser_config.browser, "configure_context"
                ) as configure_context,
                patch.object(
                    browser_config.browser, "context", return_value=context
                ) as launch,
            ):
                browser_config.configure_browser(True)
                self.assertEqual(configure.call_args.kwargs["install"], False)
                self.assertEqual(configure.call_args.kwargs["screenshot"], "off")
                launch.assert_called_once_with(chromium_sandbox=True)
                configure_context.assert_called_once_with(ignore_https_errors=False)
                # A competing configuration cannot take the manual workflow's lease.
                with self.assertRaises(readiness.SessionNotReady):
                    browser_config.configure_browser(True)
                self.assertEqual(launch.call_count, 1)
                callbacks[0](context)
                browser_config.configure_browser(True)
                callbacks[1](context)

    def test_launch_failure_does_not_retry_or_disable_sandbox(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(
                "os.environ",
                {
                    "EASY_APPLY_STATE_DIR": directory,
                    "EASY_APPLY_BROWSER_PREINSTALLED": "1",
                },
                clear=True,
            ),
            patch.object(browser_config.browser, "configure"),
            patch.object(browser_config.browser, "configure_context"),
            patch.object(
                browser_config.browser,
                "context",
                side_effect=RuntimeError("secret diagnostic"),
            ) as launch,
        ):
            with self.assertRaises(readiness.SessionNotReady) as exc:
                browser_config.configure_browser(True)
            self.assertNotIn("secret", str(exc.exception))
            launch.assert_called_once_with(chromium_sandbox=True)
            # The failed launch released the lease.
            with (Path(directory) / "browser_context/.manual-session.lock").open(
                "a"
            ) as lease:
                import fcntl

                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_invalid_preinstalled_configuration_starts_nothing(self):
        for options in (
            {"EASY_APPLY_BROWSER_PREINSTALLED": "maybe"},
            {"EASY_APPLY_BROWSER_EXECUTABLE": "relative/browser"},
        ):
            with (
                tempfile.TemporaryDirectory() as directory,
                patch.dict(
                    "os.environ",
                    {"EASY_APPLY_STATE_DIR": directory, **options},
                    clear=True,
                ),
                patch.object(browser_config.browser, "context") as launch,
            ):
                with self.assertRaises(readiness.SessionNotReady):
                    browser_config.configure_browser(True)
                launch.assert_not_called()


class ActionOutcomeTests(unittest.TestCase):
    def test_verification_outcome_is_redacted_and_never_enters_credentials(self):
        from linkedin.server_actions import browser as action_module

        page = synthetic_page(
            "https://www.linkedin.com/checkpoint/challenge?token=secret"
        )
        with (
            patch.object(action_module, "configure_browser"),
            patch.object(action_module.browser, "page", return_value=page),
            patch.object(action_module, "navigate"),
        ):
            result = action_module.set_browser_context(False)
        self.assertFalse(result.success)
        self.assertEqual(result.status, "verification_required")
        self.assertIsNone(result.current_url)
        self.assertNotIn("secret", result.model_dump_json())
        page.get_by_role.assert_not_called()
        page.screenshot.assert_not_called()


class BootstrapTests(unittest.TestCase):
    def test_default_bootstrap_and_explicit_executable_remain_supported(self):
        for explicit in (False, True):
            with tempfile.TemporaryDirectory() as directory:
                executable = Path(directory) / "synthetic-browser"
                executable.touch()
                environment = {"EASY_APPLY_STATE_DIR": directory}
                if explicit:
                    environment["EASY_APPLY_BROWSER_EXECUTABLE"] = str(executable)
                context = Mock()
                context.on.side_effect = lambda event, callback, ctx=context: callback(
                    ctx
                )
                with (
                    patch.dict("os.environ", environment, clear=True),
                    patch.object(browser_config.browser, "configure") as configure,
                    patch.object(browser_config.browser, "configure_context"),
                    patch.object(
                        browser_config.browser, "context", return_value=context
                    ) as launch,
                ):
                    browser_config.configure_browser()
                self.assertEqual(
                    configure.call_args.kwargs["install"], False if explicit else None
                )
                self.assertEqual(
                    configure.call_args.kwargs["browser_engine"], "chromium"
                )
                self.assertEqual(configure.call_args.kwargs["headless"], False)
                options = {"chromium_sandbox": True}
                if explicit:
                    options["executable_path"] = str(executable)
                launch.assert_called_once_with(**options)
