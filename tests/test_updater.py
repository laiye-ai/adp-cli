import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit
from types import SimpleNamespace

from adp_cli import updater
from adp_cli.client import ApiError


PACKAGE_NAME = "@laiye-adp/agentic-doc-parse-and-extract-cli"


class Registry:
    """A local registry response stub; never contacts npm or a business service."""

    def __init__(self, **tags):
        self.tags = tags
        self.urls = []

    def __call__(self, url, timeout=None):
        self.urls.append(url)
        suffix = unquote(urlsplit(url).path).rstrip("/").rsplit("/", 1)[-1]
        if suffix in {"latest", "beta"}:
            value = self.tags.get(suffix)
            if isinstance(value, Exception):
                raise value
            if value is None:
                raise HTTPError(url, 404, "Tag not found", {}, None)
            result = {"name": PACKAGE_NAME, "version": value}
        elif suffix == "dist-tags":
            result = {tag: value for tag, value in self.tags.items() if isinstance(value, str)}
        else:
            result = {"name": PACKAGE_NAME, "dist-tags": {
                tag: value for tag, value in self.tags.items() if isinstance(value, str)
            }}
        return io.BytesIO(json.dumps(result).encode("utf-8"))


class VersionOrderingTest(unittest.TestCase):
    def test_semver_precedence_for_release_promotion_and_numbered_betas(self):
        ordered = [
            "2.0.0-alpha", "2.0.0-alpha.1", "2.0.0-alpha.beta",
            "2.0.0-beta", "2.0.0-beta.2", "2.0.0-beta.10",
            "2.0.0-rc.1", "2.0.0", "2.0.1", "2.1.0", "3.0.0",
        ]
        for older, newer in zip(ordered, ordered[1:]):
            with self.subTest(older=older, newer=newer):
                self.assertLess(updater.version_key(older), updater.version_key(newer))
        self.assertEqual(updater.version_key("2.0.0+build.1"), updater.version_key("2.0.0+build.2"))

    def test_invalid_numeric_prerelease_and_incomplete_versions_are_rejected(self):
        for value in ("2.0", "v2.0.0", "2.0.0-beta.01", "2.0.0-beta..1", "2.0.0+"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    updater.version_key(value)


class ReleaseSelectionTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch.dict(updater.PACKAGE, name=PACKAGE_NAME, version="2.0.0-beta.1").start()

    def check(self, version, **tags):
        updater.PACKAGE["version"] = version
        registry = Registry(**tags)
        with patch.object(updater, "urlopen", side_effect=registry):
            result = updater.check_update()
        return result, registry

    def test_unpublished_local_beta_does_not_offer_older_npm_versions(self):
        result, _ = self.check("2.0.0-beta.1", latest="1.11.0", beta="1.11.0-beta.9")
        self.assertFalse(result["update_available"])

    def test_beta_discovers_its_formal_release_even_when_beta_tag_stays_old(self):
        result, _ = self.check("2.0.0-beta.1", latest="2.0.0", beta="2.0.0-beta.1")
        self.assertTrue(result["update_available"])
        self.assertEqual(result["latest_version"], "2.0.0")

    def test_beta_uses_latest_when_beta_tag_has_not_been_published(self):
        result, _ = self.check("2.0.0-beta.1", latest="2.0.0")
        self.assertTrue(result["update_available"])
        self.assertEqual(result["latest_version"], "2.0.0")

    def test_beta_can_continue_to_a_newer_numbered_beta(self):
        result, _ = self.check("2.0.0-beta.9", latest="1.11.0", beta="2.0.0-beta.10")
        self.assertTrue(result["update_available"])
        self.assertEqual(result["latest_version"], "2.0.0-beta.10")

    def test_stable_install_does_not_join_a_beta_release(self):
        result, _ = self.check("2.0.0", latest="2.0.1", beta="3.0.0-beta.1")
        self.assertTrue(result["update_available"])
        self.assertEqual(result["latest_version"], "2.0.1")

    def test_stable_equal_or_older_latest_is_not_an_update(self):
        for published in ("2.0.0", "1.11.0", "2.0.0+new-build"):
            with self.subTest(published=published):
                result, _ = self.check("2.0.0", latest=published, beta="3.0.0-beta.1")
                self.assertFalse(result["update_available"])

    def test_latest_tag_pointing_at_prerelease_is_not_a_stable_update(self):
        updater.PACKAGE["version"] = "2.0.0"
        with patch.object(updater, "urlopen", side_effect=Registry(latest="3.0.0-beta.1")):
            with self.assertRaises(ApiError) as captured:
                updater.check_update()
        self.assertEqual(captured.exception.code, "UPDATE_CHECK_FAILED")

    def test_a_failed_channel_is_not_misreported_as_no_update(self):
        with patch.object(updater, "urlopen", side_effect=Registry(
            latest="2.0.0", beta=URLError("beta endpoint unavailable")
        )):
            with self.assertRaises(ApiError) as captured:
                updater.check_update()
        self.assertEqual(captured.exception.code, "UPDATE_CHECK_FAILED")

    def test_registry_failure_is_an_explicit_retryable_check_error(self):
        with patch.object(updater, "urlopen", side_effect=URLError("offline")):
            with self.assertRaises(ApiError) as captured:
                updater.check_update()
        self.assertEqual(captured.exception.code, "UPDATE_CHECK_FAILED")
        self.assertTrue(captured.exception.retryable)


class UpdateEnvironmentTest(unittest.TestCase):
    def test_npm_process_never_inherits_adp_keys_or_decrypted_profile_fields(self):
        environment = {
            "PATH": "test-path", "ADP_API_KEY": "test-key",
            "ADP_CLI_PROFILE_API_KEY": "decrypted-profile-key",
            "ADP_CLI_PROFILE_BASE_URL": "https://example.test",
            "ADP_CLI_NODE": "node", "HOME": "test-home",
        }
        with patch.dict(os.environ, environment, clear=True):
            sanitized = updater.updater_env()
        self.assertNotIn("ADP_API_KEY", sanitized)
        self.assertFalse(any(name.startswith("ADP_CLI_PROFILE_") for name in sanitized))
        self.assertEqual(sanitized["PATH"], "test-path")
        self.assertEqual(sanitized["HOME"], "test-home")


class InstallationUpdateTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name).resolve()
        self.global_root = self.base / "global-node-modules"
        self.expected = self.global_root / PACKAGE_NAME
        self.source = self.base / "source-checkout"
        self.source.mkdir()
        self.write_package(self.source, "2.0.0-beta.1")
        self.calls = []
        self.install_mode = "normal"
        self.root_output = None
        self.addCleanup(patch.stopall)
        patch.dict(updater.PACKAGE, name=PACKAGE_NAME, version="2.0.0-beta.1").start()
        patch.dict(os.environ, {
            "HOME": str(self.base), "USERPROFILE": str(self.base),
            "ADP_API_KEY": "unit-only-key", "ADP_CLI_PROFILE_API_KEY": "unit-only-profile-key",
        }).start()
        patch.object(updater, "npm_command", return_value=["isolated-npm"]).start()
        patch.object(updater.subprocess, "run", side_effect=self.run_npm).start()
        self.release = {
            "version": "2.0.0-beta.1", "package": PACKAGE_NAME, "channel": "beta",
            "latest_version": "2.0.0", "update_available": True,
            "target_channel": "latest", "checked_channels": ["latest", "beta"],
        }
        patch.object(updater, "check_update", side_effect=lambda: self.release.copy()).start()

    @staticmethod
    def write_package(directory, version, name=PACKAGE_NAME):
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "package.json").write_text(
            json.dumps({"name": name, "version": version}), encoding="utf-8"
        )

    @staticmethod
    def is_leaf_link(path):
        return path.resolve() != path.parent.resolve() / path.name

    def use_regular_install(self):
        self.write_package(self.expected, updater.PACKAGE["version"])
        patch.object(updater, "PACKAGE_DIR", self.expected.resolve()).start()

    def use_linked_install(self):
        self.expected.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.expected.symlink_to(self.source, target_is_directory=True)
        except OSError as error:
            if os.name != "nt":
                self.skipTest(f"Directory symlinks unavailable: {error}")
            self.create_junction(self.expected, self.source)
        patch.object(updater, "PACKAGE_DIR", self.source).start()

    def create_junction(self, link, target):
        if os.name != "nt":
            self.skipTest("Windows junction behavior")
        powershell = shutil.which("powershell.exe") or shutil.which("pwsh.exe")
        if not powershell:
            self.skipTest("PowerShell is required to create a temporary junction")
        # Patching subprocess.run also affects the shared subprocess module; call the
        # saved implementation only for creating this isolated, known target.
        result = REAL_SUBPROCESS_RUN([
            powershell, "-NoProfile", "-NonInteractive", "-Command",
            "New-Item -ItemType Junction -Path $env:ADP_TEST_LINK -Target $env:ADP_TEST_TARGET -ErrorAction Stop | Out-Null",
        ], env={**os.environ, "ADP_TEST_LINK": str(link), "ADP_TEST_TARGET": str(target)},
            capture_output=True, text=True, timeout=15)
        if result.returncode:
            self.skipTest(f"Cannot create a temporary junction: {result.stderr}")

    def run_npm(self, args, **kwargs):
        self.calls.append((list(args), kwargs))
        if "root" in args:
            return subprocess.CompletedProcess(args, 0, stdout=(
                self.root_output if self.root_output is not None else str(self.global_root)
            ))
        if "install" not in args:
            raise AssertionError(f"Unexpected npm call: {args}")
        if self.install_mode == "failed":
            raise subprocess.CalledProcessError(1, args, stderr="simulated install failure")
        requested = next(value[len(PACKAGE_NAME) + 1:] for value in args if value.startswith(PACKAGE_NAME + "@"))
        if self.install_mode == "unchanged":
            return subprocess.CompletedProcess(args, 0, stdout="")
        if self.install_mode == "leave_link":
            self.write_package(self.source, requested)
            return subprocess.CompletedProcess(args, 0, stdout="")
        if self.expected.is_symlink():
            self.expected.unlink()
        elif self.is_leaf_link(self.expected):
            # The only other directory links created by these tests are Windows
            # junctions; rmdir removes that leaf without following its target.
            self.assertTrue(self.expected.resolve().is_relative_to(self.base))
            self.assertTrue(self.expected.parent.resolve().is_relative_to(self.base))
            self.expected.rmdir()
        if self.install_mode in {"invalid_array", "invalid_null"}:
            self.expected.mkdir(parents=True, exist_ok=True)
            manifest = [] if self.install_mode == "invalid_array" else None
            (self.expected / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
            return subprocess.CompletedProcess(args, 0, stdout="")
        self.write_package(
            self.expected, "2.0.0-beta.1" if self.install_mode == "wrong_version" else requested,
            name="wrong-package" if self.install_mode == "wrong_name" else PACKAGE_NAME,
        )
        return subprocess.CompletedProcess(args, 0, stdout="")

    def install_calls(self):
        return [(args, kwargs) for args, kwargs in self.calls if "install" in args]

    def assert_update_error(self, expected_code, target=None):
        with self.assertRaises(ApiError) as captured:
            updater.perform_update(target)
        self.assertEqual(captured.exception.code, expected_code)

    def test_updates_a_regular_global_package_without_leaking_credentials(self):
        self.use_regular_install()
        result = updater.perform_update(None)
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["version"], "2.0.0")
        calls = self.install_calls()
        self.assertEqual(len(calls), 1)
        self.assertIn(PACKAGE_NAME + "@2.0.0", calls[0][0])
        for _, kwargs in self.calls:
            self.assertNotIn("ADP_API_KEY", kwargs["env"])
            self.assertFalse(any(key.startswith("ADP_CLI_PROFILE_") for key in kwargs["env"]))

    def test_globally_linked_source_migrates_without_editing_checkout(self):
        self.use_linked_install()
        before = (self.source / "package.json").read_bytes()
        result = updater.perform_update(None)
        self.assertEqual(result["version"], "2.0.0")
        self.assertFalse(self.expected.is_symlink())
        self.assertEqual((self.source / "package.json").read_bytes(), before)
        self.assertNotEqual(self.expected.resolve(), self.source)
        install_cwd = Path(self.install_calls()[0][1]["cwd"]).resolve()
        self.assertFalse(install_cwd.is_relative_to(self.source))

    def test_windows_junction_source_migrates_like_a_symlink(self):
        self.expected.parent.mkdir(parents=True, exist_ok=True)
        self.create_junction(self.expected, self.source)
        patch.object(updater, "PACKAGE_DIR", self.source).start()
        before = (self.source / "package.json").read_bytes()
        result = updater.perform_update(None)
        self.assertEqual(result["version"], "2.0.0")
        self.assertFalse(self.is_leaf_link(self.expected))
        self.assertEqual((self.source / "package.json").read_bytes(), before)

    def test_parent_junction_does_not_make_regular_package_look_source_linked(self):
        if os.name != "nt":
            self.skipTest("Windows junction behavior")
        self.global_root.mkdir(parents=True)
        alias = self.base / "nvm-alias"
        self.create_junction(alias, self.global_root)
        self.global_root = alias
        self.expected = self.global_root / PACKAGE_NAME
        self.use_regular_install()
        result = updater.perform_update(None)
        self.assertEqual(result["version"], "2.0.0")
        self.assertFalse(self.is_leaf_link(self.expected))

    def test_unrelated_global_package_does_not_authorize_source_update(self):
        self.write_package(self.expected, "2.0.0-beta.1")
        patch.object(updater, "PACKAGE_DIR", self.source).start()
        self.assert_update_error("UPDATE_NOT_NPM_GLOBAL")
        self.assertFalse(self.install_calls())

    def test_changed_disk_version_does_not_authorize_update_from_running_old_code(self):
        self.use_regular_install()
        self.write_package(self.expected, "2.0.0")
        self.assert_update_error("UPDATE_NOT_NPM_GLOBAL")
        self.assertFalse(self.install_calls())

    def test_bare_source_without_global_install_is_not_updated(self):
        patch.object(updater, "PACKAGE_DIR", self.source).start()
        self.assert_update_error("UPDATE_NOT_NPM_GLOBAL")
        self.assertFalse(self.install_calls())

    def test_empty_or_relative_npm_root_is_rejected(self):
        self.use_regular_install()
        for value in ("", "relative/node_modules"):
            with self.subTest(root=value):
                self.root_output = value
                self.assert_update_error("UPDATE_NOT_NPM_GLOBAL")
        self.assertFalse(self.install_calls())

    def test_explicit_downgrade_is_blocked_before_npm_runs(self):
        self.use_regular_install()
        self.assert_update_error("UPDATE_DOWNGRADE_BLOCKED", "1.11.0")
        self.assertEqual(self.calls, [])

    def test_no_available_upgrade_does_not_reinstall_or_downgrade(self):
        self.use_regular_install()
        self.release.update(latest_version="1.11.0", update_available=False)
        result = updater.perform_update(None)
        self.assertEqual(result["status"], "succeeded")
        self.assertFalse(result["update_available"])
        self.assertFalse(self.install_calls())

    def test_npm_failure_is_reported_as_update_failed(self):
        self.use_regular_install()
        self.install_mode = "failed"
        self.assert_update_error("UPDATE_FAILED")

    def test_success_exit_is_not_enough_when_installed_package_is_wrong(self):
        for mode in ("unchanged", "wrong_version", "wrong_name"):
            with self.subTest(mode=mode):
                self.use_regular_install()
                self.install_mode = mode
                self.assert_update_error("UPDATE_FAILED")

    def test_success_exit_with_non_object_package_manifest_is_update_failed(self):
        for mode in ("invalid_array", "invalid_null"):
            with self.subTest(mode=mode):
                self.use_regular_install()
                self.install_mode = mode
                self.assert_update_error("UPDATE_FAILED")

    def test_success_exit_is_not_enough_when_package_still_links_to_source(self):
        self.use_linked_install()
        self.install_mode = "leave_link"
        self.assert_update_error("UPDATE_FAILED")


class UpdateNotificationTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.source = self.base / "downloaded-repository"
        self.source.mkdir()
        self.cache = self.base / "cache.json"
        self.addCleanup(patch.stopall)
        patch.object(updater, "PACKAGE_DIR", self.source).start()
        patch.dict(updater.PACKAGE, name=PACKAGE_NAME, version="2.0.0-beta.1").start()
        patch.object(updater, "cache_file", return_value=self.cache).start()
        patch.object(updater.sys, "stdout", SimpleNamespace(isatty=lambda: True)).start()
        self.background = patch.object(updater.subprocess, "Popen").start()

    def record(self, **overrides):
        data = {
            "version": "2.0.0-beta.1", "package_dir": str(self.source),
            "policy_version": 1, "last_attempt_at": time.time(),
            "can_update": True, "update_available": True, "latest_version": "2.0.0",
        }
        data.update(overrides)
        self.cache.write_text(json.dumps(data), encoding="utf-8")

    def test_globally_linked_checkout_receives_valid_cached_update_notice(self):
        self.record()
        self.assertEqual(updater.maybe_check_update(), "2.0.0")
        self.background.assert_not_called()

    def test_cached_result_for_another_install_does_not_hide_current_update_check(self):
        for overrides in ({"package_dir": str(self.base / "other-copy")}, {"policy_version": 0}):
            with self.subTest(overrides=overrides):
                self.background.reset_mock()
                self.record(**overrides)
                self.assertIsNone(updater.maybe_check_update())
                self.background.assert_called_once()

    def test_non_updateable_source_is_not_advertised_as_updateable(self):
        self.record(can_update=False)
        self.assertIsNone(updater.maybe_check_update())
        self.background.assert_not_called()

    def test_json_or_piped_output_does_not_spawn_update_worker(self):
        with patch.object(updater.sys, "stdout", SimpleNamespace(isatty=lambda: False)):
            self.assertIsNone(updater.maybe_check_update())
        self.background.assert_not_called()

    def test_bare_source_worker_does_not_query_registry_or_claim_an_update(self):
        with patch.object(updater, "npm_command", return_value=["isolated-npm"]), patch.object(
            updater, "global_installation", side_effect=ApiError("UPDATE_NOT_NPM_GLOBAL", "Not installed")
        ), patch.object(updater, "check_update") as check:
            self.assertEqual(updater.run_background_check(), 0)
        check.assert_not_called()
        record = json.loads(self.cache.read_text(encoding="utf-8"))
        self.assertFalse(record.get("can_update", False))
        self.assertFalse(record.get("update_available", False))
        self.assertFalse(self.cache.with_suffix(".lock").exists())


REAL_SUBPROCESS_RUN = subprocess.run


if __name__ == "__main__":
    unittest.main()
