import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
import uuid
import zipfile
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]

from deploy.pi_deploy import (
    DeploymentError,
    DeploymentManager,
    TargetLock,
    _validate_cli_archive,
    is_excluded_path,
    validate_backup_id,
    validate_relative_path,
    validate_staged_archive_path,
)


class FakeService:
    def __init__(self, fail_starts=0):
        self.active = True
        self.fail_starts = fail_starts
        self.calls = []

    def stop(self, service_name):
        self.calls.append(("stop", service_name))
        self.active = False

    def start(self, service_name):
        self.calls.append(("start", service_name))
        if self.fail_starts:
            self.fail_starts -= 1
            self.active = False
            raise RuntimeError("simulated start failure")
        self.active = True

    def is_active(self, service_name):
        return self.active


def _package(config, target, files, destination, archive_paths=None):
    config_bytes = json.dumps(config, sort_keys=True, separators=(",", ":")).encode("utf-8")
    file_entries = []
    for path in (archive_paths if archive_paths is not None else config["targets"][target]["files"]):
        content = files.get(path, b"contents for " + path.encode("utf-8"))
        file_entries.append({"path": path, "sha256": hashlib.sha256(content).hexdigest()})

    manifest = {
        "version": 1,
        "target": target,
        "fileListSha256": hashlib.sha256(config_bytes).hexdigest(),
        "files": file_entries,
    }
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("deployment/file-lists.json", config_bytes)
        archive.writestr("manifest.json", json.dumps(manifest).encode("utf-8"))
        for item in file_entries:
            path = item["path"]
            archive.writestr(path, files.get(path, b"contents for " + path.encode("utf-8")))


class DeploymentManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.active = self.root / "active"
        self.active.mkdir()
        self.backups = self.root / "backups"
        self.locks = self.root / "locks"
        self.service = FakeService()
        self.config = {
            "version": 1,
            "exclude": [
                "**/__pycache__/**",
                "**/*.pyc",
                "**/.env*",
                "**/*.key",
                "**/*secret*",
                "**/pipe",
                "**/rpi-rgb-matrix/**",
                "**/scripts/git/**",
                "**/.git/**",
            ],
            "targets": {
                "matrix": {
                    "sourceRoot": "matrix-display/scripts",
                    "remoteRoot": "/home/pi/scripts",
                    "files": ["clock/app.py", "clock/new.py"],
                }
            },
        }
        self.manager = DeploymentManager(
            self.config,
            "matrix",
            target_root=self.active,
            backup_root=self.backups,
            lock_root=self.locks,
            service=self.service,
            preflight=lambda: None,
        )

    def tearDown(self):
        self.temp.cleanup()

    def make_archive(self, files=None, destination=None, archive_paths=None):
        archive_path = destination or self.root / "update.zip"
        _package(self.config, "matrix", files or {}, archive_path, archive_paths)
        return archive_path

    def test_successful_update_and_named_rollback_restore_metadata(self):
        app = self.active / "clock" / "app.py"
        app.parent.mkdir()
        app.write_bytes(b"old version")
        os.chmod(app, 0o640)
        old_mtime = 1_700_000_000
        os.utime(app, (old_mtime, old_mtime))
        original_stat = app.stat()
        unrelated = self.active / "keep.txt"
        unrelated.write_bytes(b"leave me alone")
        unrelated_mtime = unrelated.stat().st_mtime_ns
        archive = self.make_archive({"clock/app.py": b"new version", "clock/new.py": b"new file"})

        backup_id = self.manager.deploy(archive)

        self.assertRegex(backup_id, r"^matrix-\d{8}T\d{6}Z$")
        backup_dir = self.backups / backup_id
        self.assertEqual(stat.S_IMODE(backup_dir.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((backup_dir / "files.tar.gz").stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((backup_dir / "metadata.json").stat().st_mode), 0o600)
        self.assertEqual(app.read_bytes(), b"new version")
        self.assertEqual(stat.S_IMODE(app.stat().st_mode), stat.S_IMODE(original_stat.st_mode))
        self.assertEqual((self.active / "clock" / "new.py").read_bytes(), b"new file")
        self.assertEqual(unrelated.read_bytes(), b"leave me alone")
        self.assertEqual(unrelated.stat().st_mtime_ns, unrelated_mtime)
        self.assertTrue(self.service.active)
        self.assertEqual(self.manager.list_backups(), [backup_id])

        self.manager.rollback(backup_id)

        self.assertEqual(app.read_bytes(), b"old version")
        self.assertEqual(stat.S_IMODE(app.stat().st_mode), stat.S_IMODE(original_stat.st_mode))
        self.assertEqual(app.stat().st_mtime_ns, original_stat.st_mtime_ns)
        self.assertFalse((self.active / "clock" / "new.py").exists())
        self.assertEqual(unrelated.read_bytes(), b"leave me alone")
        self.assertTrue(self.service.active)

    def test_partial_copy_failure_restores_files_and_removes_new_files(self):
        app = self.active / "clock" / "app.py"
        app.parent.mkdir()
        app.write_bytes(b"old version")
        archive = self.make_archive({"clock/app.py": b"new version", "clock/new.py": b"new file"})
        write_file = self.manager._write_update_file

        def fail_after_new_file(path, content, metadata):
            write_file(path, content, metadata)
            if path.name == "new.py":
                raise OSError("simulated partial copy failure")

        self.manager._write_update_file = fail_after_new_file
        with self.assertRaisesRegex(DeploymentError, "previous files restored"):
            self.manager.deploy(archive)

        self.assertEqual(app.read_bytes(), b"old version")
        self.assertFalse((self.active / "clock" / "new.py").exists())
        self.assertTrue(self.service.active)

    def test_start_failure_restores_old_files_and_restarts_service(self):
        app = self.active / "clock" / "app.py"
        app.parent.mkdir()
        app.write_bytes(b"old version")
        archive = self.make_archive({"clock/app.py": b"new version", "clock/new.py": b"new file"})
        self.service.fail_starts = 1

        with self.assertRaisesRegex(DeploymentError, "previous files restored"):
            self.manager.deploy(archive)

        self.assertEqual(app.read_bytes(), b"old version")
        self.assertFalse((self.active / "clock" / "new.py").exists())
        self.assertTrue(self.service.active)

    def test_reports_original_and_rollback_failures(self):
        app = self.active / "clock" / "app.py"
        app.parent.mkdir()
        app.write_bytes(b"old version")
        archive = self.make_archive({"clock/app.py": b"new version", "clock/new.py": b"new file"})
        self.service.fail_starts = 2

        with self.assertRaises(DeploymentError) as raised:
            self.manager.deploy(archive)

        self.assertIn("simulated start failure", str(raised.exception))
        self.assertIn("rollback failed", str(raised.exception))
        self.assertEqual(app.read_bytes(), b"old version")
        self.assertFalse((self.active / "clock" / "new.py").exists())
        self.assertFalse(self.service.active)

    def test_unlisted_archive_path_is_rejected_before_service_stop(self):
        archive = self.make_archive(
            {"../outside.py": b"unsafe"},
            archive_paths=["../outside.py"],
        )

        with self.assertRaises(DeploymentError):
            self.manager.validate_archive(archive)

        self.assertEqual(self.service.calls, [])

    def test_archive_rejects_an_embedded_youtube_api_key(self):
        embedded_key = b"AIza" + b"A" * 35
        archive = self.make_archive({"clock/app.py": b"API_KEY = '" + embedded_key + b"'"})

        with self.assertRaisesRegex(DeploymentError, "embedded API key"):
            self.manager.validate_archive(archive)

        self.assertEqual(self.service.calls, [])

    def test_backup_id_validation_prevents_path_traversal(self):
        for backup_id in ("../wall-other", "matrix-../bad", "wall-20261201T120000Z", "matrix-"):
            with self.subTest(backup_id=backup_id):
                with self.assertRaises(DeploymentError):
                    validate_backup_id("matrix", backup_id)

        with self.assertRaises(DeploymentError):
            self.manager.rollback("../outside")
        self.assertEqual(self.service.calls, [])

    def test_overlapping_update_is_rejected_before_service_stop(self):
        archive = self.make_archive()
        with TargetLock(self.manager.lock_path):
            with self.assertRaisesRegex(DeploymentError, "already in progress"):
                self.manager.deploy(archive)
        self.assertEqual(self.service.calls, [])

    def test_insufficient_disk_space_is_rejected_before_service_stop(self):
        self.manager.preflight = None
        self.manager._check_dependencies = lambda: None
        with patch("deploy.pi_deploy.shutil.disk_usage") as disk_usage:
            disk_usage.return_value.free = 0
            with self.assertRaisesRegex(DeploymentError, "insufficient disk space"):
                self.manager._preflight(package_size=1)
        self.assertEqual(self.service.calls, [])

    def test_staged_archive_path_must_be_directly_under_tmp_and_match_target(self):
        with self.assertRaises(DeploymentError):
            validate_staged_archive_path("/var/tmp/pis-display-matrix-" + "a" * 32 + ".zip", "matrix")
        with self.assertRaises(DeploymentError):
            validate_staged_archive_path("/tmp/pis-display-wall-" + "a" * 32 + ".zip", "matrix")

        archive_path = Path("/tmp") / ("pis-display-matrix-" + uuid.uuid4().hex + ".zip")
        try:
            archive_path.write_bytes(b"package")
            self.assertEqual(validate_staged_archive_path(archive_path, "matrix"), archive_path)
        finally:
            if archive_path.exists():
                archive_path.unlink()

    def test_cli_archive_open_rejects_a_fifo_after_path_validation(self):
        if not hasattr(os, "mkfifo"):
            self.skipTest("FIFO creation is unavailable on this platform")
        archive_path = Path("/tmp") / ("pis-display-matrix-" + uuid.uuid4().hex + ".zip")
        try:
            os.mkfifo(archive_path)
            with patch("deploy.pi_deploy.validate_staged_archive_path", return_value=archive_path):
                with self.assertRaisesRegex(DeploymentError, "not a regular file"):
                    _validate_cli_archive(archive_path, "matrix")
        finally:
            if archive_path.exists():
                archive_path.unlink()


class DeploymentManifestTests(unittest.TestCase):
    def test_allowlists_exist_and_exclusions_are_not_listed(self):
        manifest_path = PROJECT_ROOT / "deploy" / "file-lists.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(set(manifest["targets"]), {"wall", "matrix"})

        for target, target_config in manifest["targets"].items():
            with self.subTest(target=target):
                self.assertGreater(len(target_config["files"]), 0)
                self.assertEqual(len(target_config["files"]), len(set(target_config["files"])))
                for relative_path in target_config["files"]:
                    validate_relative_path(relative_path)
                    self.assertFalse(is_excluded_path(relative_path, manifest["exclude"]))
                    source = PROJECT_ROOT / target_config["sourceRoot"] / Path(relative_path)
                    self.assertTrue(source.is_file(), relative_path)
                    self.assertFalse(source.is_symlink(), relative_path)
                    self.assertTrue(stat.S_ISREG(source.stat().st_mode), relative_path)

    def test_exclusion_rules_cover_secrets_caches_fifos_and_driver_trees(self):
        manifest = json.loads((PROJECT_ROOT / "deploy" / "file-lists.json").read_text(encoding="utf-8"))
        excluded_paths = (
            "clock/__pycache__/module.pyc",
            "clock/module.pyc",
            ".env",
            "config/.env.local",
            "config/api.key",
            "config/client-secret.txt",
            "clock/pipe",
            "rpi-rgb-matrix/bindings/python/setup.py",
            "scripts/git/flaschen-taschen/README.md",
            ".git/config",
        )
        for path in excluded_paths:
            with self.subTest(path=path):
                self.assertTrue(is_excluded_path(path, manifest["exclude"]))

    def test_relative_paths_reject_absolute_and_parent_segments(self):
        for path in ("/etc/rc.local", "../outside.py", "clock/../../etc/passwd", "C:/Windows/win.ini", "clock\\..\\outside.py"):
            with self.subTest(path=path):
                with self.assertRaises(DeploymentError):
                    validate_relative_path(path)


if __name__ == "__main__":
    unittest.main()