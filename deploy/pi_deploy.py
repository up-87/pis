#!/usr/bin/env python3
# PIS_DISPLAY_DEPLOY_HELPER
import argparse
import datetime
import fnmatch
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile


CONFIG_PATH = Path("/usr/local/share/pis-display-deploy/file-lists.json")
BACKUP_ROOT = Path("/var/backups/pis-display-deploy")
LOCK_ROOT = Path("/run/lock")
MAX_ARCHIVE_SIZE = 100 * 1024 * 1024
MAX_CONTENT_SIZE = 250 * 1024 * 1024
MIN_FREE_SPACE = 10 * 1024 * 1024
SERVICE_NAMES = {
    "wall": "display-wall.service",
    "matrix": "display-matrix.service",
}
IMPORT_CHECKS = {
    "wall": ("PIL", "rgbmatrix"),
    "matrix": ("PIL", "luma.led_matrix", "luma.core"),
}
BACKUP_ID_PATTERN = re.compile(r"^(wall|matrix)-\d{8}T\d{6}Z$")
ARCHIVE_NAME_PATTERN = re.compile(r"^pis-display-(wall|matrix)-[0-9a-f]{32}\.zip$")
EMBEDDED_YOUTUBE_KEY_PATTERN = re.compile(rb"AIza[0-9A-Za-z_-]{20,}")


class DeploymentError(RuntimeError):
    pass


def canonical_json_bytes(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


def load_config(path):
    raw = Path(path).read_bytes()
    try:
        config = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise DeploymentError("invalid deployment file list: {}".format(error))
    if not isinstance(config, dict) or config.get("version") != 1:
        raise DeploymentError("unsupported deployment file-list version")
    if not isinstance(config.get("targets"), dict) or not isinstance(config.get("exclude"), list):
        raise DeploymentError("deployment file list is missing targets or exclusions")
    return config, raw


def validate_relative_path(value):
    if not isinstance(value, str) or not value or "\x00" in value:
        raise DeploymentError("archive path must be a non-empty relative path")
    if "\\" in value or value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        raise DeploymentError("unsafe archive path: {}".format(value))
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in ("", ".", "..") for part in value.split("/")):
        raise DeploymentError("unsafe archive path: {}".format(value))
    if ":" in value:
        raise DeploymentError("unsafe archive path: {}".format(value))
    return value


def is_excluded_path(value, patterns):
    path = validate_relative_path(value).lower()
    for pattern in patterns:
        normalized = str(pattern).replace("\\", "/").lower()
        candidates = [normalized]
        if normalized.startswith("**/"):
            candidates.append(normalized[3:])
        if any(fnmatch.fnmatchcase(path, candidate) for candidate in candidates):
            return True
    return False


def validate_backup_id(target, backup_id):
    if target not in SERVICE_NAMES:
        raise DeploymentError("unknown deployment target")
    if not isinstance(backup_id, str) or not BACKUP_ID_PATTERN.fullmatch(backup_id):
        raise DeploymentError("invalid backup ID")
    if not backup_id.startswith(target + "-"):
        raise DeploymentError("backup ID does not belong to target {}".format(target))
    return backup_id


def validate_staged_archive_path(path, target):
    candidate = Path(path)
    if not candidate.is_absolute() or candidate.parent != Path("/tmp"):
        raise DeploymentError("archive must be staged directly in /tmp")
    if not ARCHIVE_NAME_PATTERN.fullmatch(candidate.name):
        raise DeploymentError("invalid staged archive name")
    if candidate.name.split("-")[2] != target:
        raise DeploymentError("staged archive target does not match request")
    try:
        info = candidate.lstat()
    except OSError as error:
        raise DeploymentError("cannot inspect staged archive: {}".format(error))
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_ARCHIVE_SIZE:
        raise DeploymentError("staged archive is not a regular file or is too large")
    return candidate


class TargetLock:
    def __init__(self, path):
        self.path = Path(path)
        self.handle = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = open(self.path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt

                self.handle.seek(0)
                if not self.handle.read(1):
                    self.handle.write(b"0")
                    self.handle.flush()
                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (ImportError, OSError, BlockingIOError) as error:
            self.handle.close()
            self.handle = None
            raise DeploymentError("another update is already in progress") from error
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        if self.handle is not None:
            try:
                if os.name == "nt":
                    import msvcrt

                    self.handle.seek(0)
                    msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
            finally:
                self.handle.close()


class SystemdService:
    def _run(self, *arguments):
        result = subprocess.run(
            ["systemctl"] + list(arguments),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
        )
        if result.returncode:
            detail = (result.stderr or result.stdout).strip()
            raise DeploymentError("systemctl {} failed: {}".format(" ".join(arguments), detail))
        return result.stdout.strip()

    def stop(self, service_name):
        self._run("stop", service_name)

    def start(self, service_name):
        self._run("start", service_name)

    def is_active(self, service_name):
        result = subprocess.run(
            ["systemctl", "is-active", "--quiet", service_name],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        return result.returncode == 0


class DeploymentManager:
    def __init__(
        self,
        config,
        target,
        target_root=None,
        backup_root=BACKUP_ROOT,
        lock_root=LOCK_ROOT,
        service=None,
        preflight=None,
        config_bytes=None,
    ):
        if target not in SERVICE_NAMES:
            raise DeploymentError("unknown deployment target")
        targets = config.get("targets", {})
        if target not in targets:
            raise DeploymentError("target is missing from deployment file list")
        self.config = config
        self.target = target
        self.target_config = targets[target]
        self.remote_root = Path(self.target_config.get("remoteRoot", ""))
        if not self.remote_root.is_absolute():
            raise DeploymentError("remote application root must be absolute")
        self.target_root = Path(target_root) if target_root is not None else self.remote_root
        self.backup_root = Path(backup_root)
        self.lock_path = Path(lock_root) / "pis-display-deploy-{}.lock".format(target)
        self.service = service or SystemdService()
        self.preflight = preflight
        self.config_bytes = config_bytes if config_bytes is not None else canonical_json_bytes(config)
        self.service_name = SERVICE_NAMES[target]
        self.allowed_files = self._validate_target_config()

    def _validate_target_config(self):
        files = self.target_config.get("files")
        if not isinstance(files, list) or not files:
            raise DeploymentError("target allowlist must contain files")
        seen = set()
        for value in files:
            relative = validate_relative_path(value)
            if relative in seen:
                raise DeploymentError("duplicate file in target allowlist: {}".format(relative))
            if is_excluded_path(relative, self.config.get("exclude", [])):
                raise DeploymentError("excluded file appears in target allowlist: {}".format(relative))
            seen.add(relative)
        return tuple(files)

    def _safe_destination(self, relative_path):
        relative = validate_relative_path(relative_path)
        root = self.target_root
        if root.is_symlink() or not root.is_dir():
            raise DeploymentError("application root must be an existing real directory")
        current = root
        parts = PurePosixPath(relative).parts
        for part in parts[:-1]:
            current = current / part
            if current.is_symlink():
                raise DeploymentError("application path contains a symlink: {}".format(relative))
            if current.exists() and not current.is_dir():
                raise DeploymentError("application parent is not a directory: {}".format(relative))
        destination = current / parts[-1]
        if destination.is_symlink():
            raise DeploymentError("refusing to overwrite a symlink: {}".format(relative))
        if destination.exists() and not destination.is_file():
            raise DeploymentError("refusing to overwrite a non-regular file: {}".format(relative))
        return destination

    def validate_archive(self, archive_path):
        archive_path = Path(archive_path)
        try:
            archive_stat = archive_path.lstat()
        except OSError as error:
            raise DeploymentError("cannot inspect update archive: {}".format(error))
        if not stat.S_ISREG(archive_stat.st_mode) or archive_stat.st_size > MAX_ARCHIVE_SIZE:
            raise DeploymentError("update archive must be a regular file smaller than 100 MiB")

        try:
            with zipfile.ZipFile(archive_path, "r") as archive:
                infos = archive.infolist()
                names = [item.filename for item in infos]
                if len(names) != len(set(names)):
                    raise DeploymentError("update archive contains duplicate paths")
                if any(item.is_dir() for item in infos):
                    raise DeploymentError("update archive must not contain directory entries")
                if sum(item.file_size for item in infos) > MAX_CONTENT_SIZE:
                    raise DeploymentError("update archive expands beyond the allowed size")
                entries = {item.filename: item for item in infos}
                required = {"manifest.json", "deployment/file-lists.json"}
                if not required.issubset(entries):
                    raise DeploymentError("update archive is missing its deployment manifest")

                for name, info in entries.items():
                    if name in required:
                        continue
                    relative = validate_relative_path(name)
                    if relative not in self.allowed_files:
                        raise DeploymentError("archive contains a file outside the allowlist: {}".format(relative))
                    mode = (info.external_attr >> 16) & 0xFFFF
                    file_type = stat.S_IFMT(mode)
                    if file_type not in (0, stat.S_IFREG):
                        raise DeploymentError("archive contains a non-regular file: {}".format(relative))
                    if is_excluded_path(relative, self.config.get("exclude", [])):
                        raise DeploymentError("archive contains an excluded path: {}".format(relative))

                try:
                    file_list_bytes = archive.read("deployment/file-lists.json")
                    package_config = json.loads(file_list_bytes.decode("utf-8"))
                    manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
                except (KeyError, UnicodeDecodeError, json.JSONDecodeError, RuntimeError) as error:
                    raise DeploymentError("invalid package metadata: {}".format(error))

                expected_hash = hashlib.sha256(self.config_bytes).hexdigest()
                if hashlib.sha256(file_list_bytes).hexdigest() != expected_hash:
                    raise DeploymentError("package file list does not match the installed allowlist")
                if package_config != self.config:
                    raise DeploymentError("package configuration differs from the installed allowlist")
                if manifest.get("version") != 1 or manifest.get("target") != self.target:
                    raise DeploymentError("package target or version is invalid")
                if manifest.get("fileListSha256") != expected_hash:
                    raise DeploymentError("package file-list checksum is invalid")

                records = manifest.get("files")
                if not isinstance(records, list):
                    raise DeploymentError("package file manifest is invalid")
                record_paths = []
                file_contents = {}
                for record in records:
                    if not isinstance(record, dict):
                        raise DeploymentError("package file record is invalid")
                    relative = validate_relative_path(record.get("path"))
                    record_paths.append(relative)
                if record_paths != list(self.allowed_files):
                    raise DeploymentError("package files do not exactly match the target allowlist")
                if set(entries) != required.union(self.allowed_files):
                    raise DeploymentError("archive file entries do not match its manifest")

                for record in records:
                    relative = record["path"]
                    content = archive.read(relative)
                    if EMBEDDED_YOUTUBE_KEY_PATTERN.search(content):
                        raise DeploymentError("archive contains an embedded API key: {}".format(relative))
                    if hashlib.sha256(content).hexdigest() != record.get("sha256"):
                        raise DeploymentError("file checksum mismatch: {}".format(relative))
                    file_contents[relative] = content
                return file_contents
        except (OSError, zipfile.BadZipFile, RuntimeError) as error:
            if isinstance(error, DeploymentError):
                raise
            raise DeploymentError("cannot read update archive: {}".format(error))

    def _check_dependencies(self):
        modules = IMPORT_CHECKS[self.target]
        code = "import " + ", ".join(modules)
        result = subprocess.run(
            ["/usr/bin/python3", "-c", code],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
        )
        if result.returncode:
            raise DeploymentError("service Python dependency check failed: {}".format(result.stderr.strip()))

    def _preflight(self, package_size=0, require_active=True):
        if self.preflight is not None:
            self.preflight()
        else:
            if not self.target_root.is_dir() or self.target_root.is_symlink():
                raise DeploymentError("application root is missing or unsafe")
            if require_active and not self.service.is_active(self.service_name):
                raise DeploymentError("display service is not active; refusing to stop or replace files")
            self._check_dependencies()
            for relative in self.allowed_files:
                self._safe_destination(relative)
            backup_parent = self.backup_root.parent
            if not backup_parent.exists():
                raise DeploymentError("backup filesystem is unavailable")
            existing_bytes = 0
            for relative in self.allowed_files:
                destination = self._safe_destination(relative)
                if destination.exists():
                    existing_bytes += destination.stat().st_size
            required = package_size + existing_bytes + MIN_FREE_SPACE
            available = min(
                shutil.disk_usage(self.target_root).free,
                shutil.disk_usage(backup_parent).free,
            )
            if available < required:
                raise DeploymentError("insufficient disk space for staging and a full backup")

    def _new_backup_id(self):
        created = datetime.datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
        backup_id = "{}-{}".format(self.target, created)
        validate_backup_id(self.target, backup_id)
        if (self.backup_root / backup_id).exists():
            raise DeploymentError("backup ID already exists: {}".format(backup_id))
        return backup_id

    @staticmethod
    def _write_private_file(path, content):
        path.write_bytes(content)
        os.chmod(path, 0o600)

    def _create_backup(self):
        self.backup_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.backup_root, 0o700)
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self._set_owner(self.backup_root, 0, 0)
        existing_files = []
        new_files = []
        new_dirs = set()
        for relative in self.allowed_files:
            destination = self._safe_destination(relative)
            if destination.exists():
                existing_files.append(relative)
            else:
                new_files.append(relative)
            parent = destination.parent
            while parent != self.target_root and not parent.exists():
                new_dirs.add(parent.relative_to(self.target_root).as_posix())
                parent = parent.parent

        backup_id = self._new_backup_id()
        backup_dir = self.backup_root / backup_id
        backup_dir.mkdir(parents=True, mode=0o700)
        os.chmod(backup_dir, 0o700)
        archive_path = backup_dir / "files.tar.gz"
        try:
            with tarfile.open(archive_path, "w:gz") as archive:
                for relative in existing_files:
                    archive.add(self._safe_destination(relative), arcname=relative, recursive=False)
            os.chmod(archive_path, 0o600)
            metadata = {
                "version": 1,
                "target": self.target,
                "backupId": backup_id,
                "service": self.service_name,
                "files": list(self.allowed_files),
                "existingFiles": existing_files,
                "newFiles": new_files,
                "newDirs": sorted(new_dirs, key=lambda value: value.count("/"), reverse=True),
            }
            self._write_private_file(
                backup_dir / "metadata.json",
                json.dumps(metadata, sort_keys=True, indent=2).encode("utf-8"),
            )
            return backup_id
        except Exception:
            shutil.rmtree(backup_dir, ignore_errors=True)
            raise

    @staticmethod
    def _set_owner(path, uid, gid):
        if os.name != "nt" and hasattr(os, "chown"):
            os.chown(path, uid, gid)

    def _write_update_file(self, path, content, metadata):
        path.parent.mkdir(parents=True, exist_ok=True)
        file_descriptor, temporary_path = tempfile.mkstemp(prefix=".pis-display-", dir=str(path.parent))
        try:
            with os.fdopen(file_descriptor, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            if metadata is None:
                mode = 0o755 if path.suffix == ".sh" else 0o644
                parent_stat = path.parent.stat()
                uid, gid = parent_stat.st_uid, parent_stat.st_gid
            else:
                mode = metadata["mode"]
                uid, gid = metadata["uid"], metadata["gid"]
            os.chmod(temporary_path, mode)
            self._set_owner(temporary_path, uid, gid)
            os.replace(temporary_path, path)
        except Exception:
            try:
                os.unlink(temporary_path)
            except OSError:
                pass
            raise

    def _copy_update_files(self, file_contents):
        for relative in self.allowed_files:
            destination = self._safe_destination(relative)
            metadata = None
            if destination.exists():
                current = destination.stat()
                metadata = {
                    "mode": stat.S_IMODE(current.st_mode),
                    "uid": current.st_uid,
                    "gid": current.st_gid,
                }
            self._write_update_file(destination, file_contents[relative], metadata)

    def _read_backup_metadata(self, backup_id):
        validate_backup_id(self.target, backup_id)
        backup_dir = self.backup_root / backup_id
        if backup_dir.is_symlink() or not backup_dir.is_dir():
            raise DeploymentError("backup does not exist: {}".format(backup_id))
        metadata_path = backup_dir / "metadata.json"
        if metadata_path.is_symlink() or not metadata_path.is_file():
            raise DeploymentError("backup metadata is missing: {}".format(backup_id))
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise DeploymentError("backup metadata is invalid: {}".format(error))
        if metadata.get("target") != self.target or metadata.get("backupId") != backup_id:
            raise DeploymentError("backup metadata does not match requested target and ID")
        if metadata.get("service") != self.service_name:
            raise DeploymentError("backup service does not match the requested target")
        if metadata.get("files") != list(self.allowed_files):
            raise DeploymentError("backup was created with a different target allowlist")
        return backup_dir, metadata

    def _restore_backup_files(self, backup_id):
        backup_dir, metadata = self._read_backup_metadata(backup_id)
        archive_path = backup_dir / "files.tar.gz"
        if archive_path.is_symlink() or not archive_path.is_file():
            raise DeploymentError("backup archive is missing")
        existing_files = metadata.get("existingFiles")
        new_files = metadata.get("newFiles")
        new_dirs = metadata.get("newDirs")
        if not all(isinstance(value, list) for value in (existing_files, new_files, new_dirs)):
            raise DeploymentError("backup file records are invalid")
        if set(existing_files).intersection(new_files) or set(existing_files).union(new_files) != set(self.allowed_files):
            raise DeploymentError("backup file records do not match the allowlist")
        valid_new_dirs = set()
        for relative in new_files:
            parts = PurePosixPath(validate_relative_path(relative)).parts[:-1]
            for index in range(1, len(parts) + 1):
                valid_new_dirs.add(PurePosixPath(*parts[:index]).as_posix())
        if any(validate_relative_path(value) not in valid_new_dirs for value in new_dirs):
            raise DeploymentError("backup directory records do not match newly introduced files")

        try:
            with tarfile.open(archive_path, "r:gz") as archive:
                members = archive.getmembers()
                if {member.name for member in members} != set(existing_files):
                    raise DeploymentError("backup archive contents do not match its metadata")
                for member in members:
                    relative = validate_relative_path(member.name)
                    if relative not in existing_files or not member.isfile():
                        raise DeploymentError("backup contains an unsafe file entry")
                    source = archive.extractfile(member)
                    if source is None:
                        raise DeploymentError("backup file data is missing: {}".format(relative))
                    with source:
                        content = source.read()
                    destination = self._safe_destination(relative)
                    self._write_update_file(
                        destination,
                        content,
                        {"mode": member.mode, "uid": member.uid, "gid": member.gid},
                    )
                    os.utime(destination, (member.mtime, member.mtime))
        except (OSError, tarfile.TarError) as error:
            if isinstance(error, DeploymentError):
                raise
            raise DeploymentError("cannot restore backup files: {}".format(error))

        for relative in new_files:
            destination = self._safe_destination(relative)
            if destination.exists():
                destination.unlink()
        for relative in new_dirs:
            directory = self._safe_destination(relative + "/.remove-empty-dir").parent
            if directory.exists() and directory.is_dir() and not directory.is_symlink():
                try:
                    directory.rmdir()
                except OSError:
                    pass

    def _wait_until_active(self):
        deadline = time.time() + 30
        while time.time() < deadline:
            if self.service.is_active(self.service_name):
                return
            time.sleep(1)
        raise DeploymentError("service did not become active within 30 seconds")

    def _stop_safely(self):
        try:
            self.service.stop(self.service_name)
        except Exception:
            if self.service.is_active(self.service_name):
                raise

    def _recover_after_failure(self, backup_id, original_error):
        try:
            self._stop_safely()
            self._restore_backup_files(backup_id)
            self.service.start(self.service_name)
            self._wait_until_active()
        except Exception as rollback_error:
            raise DeploymentError(
                "deployment failed: {}; rollback failed: {}".format(original_error, rollback_error)
            ) from rollback_error
        raise DeploymentError(
            "deployment failed: {}; previous files restored and service restarted (backup {})".format(
                original_error, backup_id
            )
        ) from original_error

    def deploy(self, archive_path):
        with TargetLock(self.lock_path):
            file_contents = self.validate_archive(archive_path)
            self._preflight(Path(archive_path).stat().st_size, require_active=True)
            backup_id = self._create_backup()
            try:
                self._stop_safely()
                self._copy_update_files(file_contents)
                self.service.start(self.service_name)
                self._wait_until_active()
            except Exception as error:
                self._recover_after_failure(backup_id, error)
            return backup_id

    def rollback(self, backup_id):
        validate_backup_id(self.target, backup_id)
        with TargetLock(self.lock_path):
            self._preflight(require_active=False)
            self._read_backup_metadata(backup_id)
            try:
                self._stop_safely()
                self._restore_backup_files(backup_id)
                self.service.start(self.service_name)
                self._wait_until_active()
            except Exception as error:
                raise DeploymentError("rollback {} failed: {}".format(backup_id, error)) from error
            return backup_id

    def list_backups(self):
        if not self.backup_root.exists():
            return []
        values = []
        for item in self.backup_root.iterdir():
            if item.is_dir() and not item.is_symlink() and BACKUP_ID_PATTERN.fullmatch(item.name):
                if item.name.startswith(self.target + "-") and (item / "metadata.json").is_file():
                    values.append(item.name)
        return sorted(values)


def require_root():
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        raise DeploymentError("Pi helper must run through non-interactive sudo")


def _validate_cli_archive(path, target):
    candidate = validate_staged_archive_path(path, target)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(candidate, flags)
    staged_descriptor = None
    staged_copy = None
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_ARCHIVE_SIZE:
            raise DeploymentError("staged archive is not a regular file or is too large")
        staged_descriptor, staged_name = tempfile.mkstemp(
            prefix="pis-display-", suffix=".zip.root", dir="/var/tmp"
        )
        with os.fdopen(descriptor, "rb") as source, os.fdopen(staged_descriptor, "wb") as destination:
            descriptor = None
            staged_descriptor = None
            copied = 0
            while True:
                content = source.read(1024 * 1024)
                if not content:
                    break
                copied += len(content)
                if copied > MAX_ARCHIVE_SIZE:
                    raise DeploymentError("staged archive is too large")
                destination.write(content)
            destination.flush()
            os.fsync(destination.fileno())
        staged_copy = Path(staged_name)
        os.chmod(staged_copy, 0o600)
    except Exception:
        for open_descriptor in (descriptor, staged_descriptor):
            if open_descriptor is not None:
                try:
                    os.close(open_descriptor)
                except OSError:
                    pass
        if staged_copy is None and "staged_name" in locals():
            staged_copy = Path(staged_name)
        if staged_copy is not None:
            try:
                staged_copy.unlink()
            except OSError:
                pass
        raise
    return staged_copy


def build_parser():
    parser = argparse.ArgumentParser(description="Safe in-place display deployment helper")
    parser.add_argument("action", choices=("preflight", "validate", "deploy", "rollback", "list"))
    parser.add_argument("--target", required=True, choices=tuple(SERVICE_NAMES))
    parser.add_argument("--archive")
    parser.add_argument("--backup-id")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        require_root()
        config, config_bytes = load_config(CONFIG_PATH)
        manager = DeploymentManager(config, args.target, config_bytes=config_bytes)
        if args.action == "preflight":
            manager._preflight()
            print("preflight ok for {}".format(args.target))
        elif args.action == "list":
            for backup_id in manager.list_backups():
                print(backup_id)
        elif args.action in ("validate", "deploy"):
            if not args.archive:
                raise DeploymentError("--archive is required")
            staged_path = _validate_cli_archive(args.archive, args.target)
            try:
                if args.action == "validate":
                    files = manager.validate_archive(staged_path)
                    print("package ok for {} ({} files)".format(args.target, len(files)))
                else:
                    print(manager.deploy(staged_path))
            finally:
                try:
                    staged_path.unlink()
                except OSError:
                    pass
                try:
                    Path(args.archive).unlink()
                except OSError:
                    pass
        elif args.action == "rollback":
            if not args.backup_id:
                raise DeploymentError("--backup-id is required")
            print(manager.rollback(args.backup_id))
        return 0
    except DeploymentError as error:
        print("deployment error: {}".format(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())