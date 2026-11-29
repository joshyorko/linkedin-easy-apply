"""Fail-closed boundaries; no browser, account, network, or service is used."""

import importlib.util
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    "manual_session", Path(__file__).parents[1] / "scripts/manual_browser_session.py"
)
session = importlib.util.module_from_spec(spec)
spec.loader.exec_module(session)


def image_result(**overrides):
    image = {
        "Id": session.IMAGE,
        "Architecture": "arm64",
        "Revision": session.SOURCE,
        "RepoDigests": [f"fixture.invalid/easy-apply@{session.OCI_DIGEST}"],
        **overrides,
    }
    return subprocess.CompletedProcess([], 0, json.dumps(image))


class SessionBoundaryTests(unittest.TestCase):
    def test_either_named_consumer_prevents_ui_even_without_volume_match(self):
        image = image_result()
        for consumer in ("easy-apply-pi5-02-managed", "easy-apply-private-app-1"):
            with self.subTest(consumer=consumer):
                def result(*args, **kwargs):
                    if args[:3] == ("docker", "image", "inspect"):
                        return image
                    busy = f"name=^/{consumer}$" in args
                    return subprocess.CompletedProcess([], 0, "running\n" if busy else "")

                with (
                    patch.object(session.socket, "gethostname", return_value="pi5-02"),
                    patch.object(session, "run", side_effect=result),
                    patch.object(session.tempfile, "TemporaryDirectory", side_effect=AssertionError("UI startup reached despite running consumer")),
                    patch.object(session.subprocess, "run"),
                    patch.object(session.subprocess, "Popen") as start,
                ):
                    with self.assertRaisesRegex(RuntimeError, "reserved by a running service"):
                        session.remote(False)
                    start.assert_not_called()

    def test_wrong_remote_host_starts_nothing(self):
        with patch.object(session.socket, "gethostname", return_value="other-host"), patch.object(session, "run") as run:
            with self.assertRaisesRegex(RuntimeError, "approved pi5-02"):
                session.remote(True)
            run.assert_not_called()

    def test_wrong_image_starts_no_ui(self):
        result = image_result(Architecture="amd64")
        with patch.object(session.socket, "gethostname", return_value="pi5-02"), patch.object(session, "run", return_value=result), patch.object(session.subprocess, "Popen") as start:
            with self.assertRaisesRegex(RuntimeError, "pin does not match"):
                session.remote(True)
            start.assert_not_called()

    def test_running_service_prevents_profile_and_ui_access(self):
        image = image_result()
        idle = subprocess.CompletedProcess([], 0, "")
        busy = subprocess.CompletedProcess([], 0, "synthetic-running-container\n")
        with patch.object(session.socket, "gethostname", return_value="pi5-02"), patch.object(session, "run", side_effect=[image, idle, idle, busy]) as run, patch.object(session.subprocess, "Popen") as start:
            with self.assertRaisesRegex(RuntimeError, "reserved by a running service"):
                session.remote(False)
            self.assertEqual(run.call_count, 4)
            start.assert_not_called()

    def test_wrong_immutable_identity_stops_before_consumer_or_ui_access(self):
        for invalid in (
            {"Id": "sha256:" + "0" * 64},
            {"Revision": "0" * 40},
            {"RepoDigests": []},
            {"RepoDigests": None},
            {"RepoDigests": ["fixture.invalid/easy-apply@" + session.IMAGE]},
        ):
            with self.subTest(invalid=invalid), patch.object(session.socket, "gethostname", return_value="pi5-02"), patch.object(session, "run", return_value=image_result(**invalid)) as run, patch.object(session.subprocess, "Popen") as start:
                with self.assertRaisesRegex(RuntimeError, "pin does not match"):
                    session.remote(False)
                self.assertEqual(run.call_count, 1)
                start.assert_not_called()

    def test_missing_pinned_image_stops_without_pull_or_fallback(self):
        failure = subprocess.CalledProcessError(1, ["docker", "image", "inspect", session.IMAGE])
        with patch.object(session.socket, "gethostname", return_value="pi5-02"), patch.object(session, "run", side_effect=failure) as run, patch.object(session.subprocess, "Popen") as start:
            with self.assertRaises(subprocess.CalledProcessError):
                session.remote(True)
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.args[:4], ("docker", "image", "inspect", session.IMAGE))
            start.assert_not_called()

    def test_missing_approved_route_does_not_upload_or_start(self):
        unresolved = subprocess.CompletedProcess([], 0, "hostname pi5-02\n")
        with patch.object(session, "run", return_value=unresolved) as run, patch.object(session.subprocess, "Popen") as start:
            with self.assertRaisesRegex(RuntimeError, "One-time setup"):
                session.local(False)
            self.assertEqual(run.call_count, 1)
            start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
