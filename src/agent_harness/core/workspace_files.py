"""Bounded, provider-neutral byte access to an explicitly owned workspace.

The policy controls path access only. It is not a semantic test-quality policy or a universal
secret detector. Projects must classify additional credentials and protected configuration.
"""

from __future__ import annotations

import errno
import fcntl
import hashlib
import os
import secrets
import stat
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import wraps
from pathlib import Path
from typing import Final, ParamSpec, TypeVar

_MAX_PATH_BYTES: Final = 4096
_MAX_PATH_DEPTH: Final = 64
_MAX_READ_BYTES: Final = 1_048_576
_MAX_WRITE_BYTES: Final = 1_048_576
_MAX_LIST_ENTRIES: Final = 1024
_MAX_MKDIR_DEPTH: Final = 8
_CHUNK_SIZE: Final = 65536
_P = ParamSpec("_P")
_R = TypeVar("_R")


class WorkspaceFileError(Exception):
    """Base for sanitized workspace file access failures."""


class WorkspaceFileDenied(WorkspaceFileError):
    """The requested path or operation is outside the explicit policy."""


class WorkspaceFileConflict(WorkspaceFileError):
    """The expected file digest does not match the current file."""


class WorkspaceFileLimit(WorkspaceFileError):
    """A configured or fixed resource bound was exceeded."""


class WorkspaceFileClosed(WorkspaceFileError):
    """The service is closed or its root identity changed."""


class WorkspaceFileIOError(WorkspaceFileError):
    """A filesystem operation failed; the underlying error details are suppressed."""


def _sanitize_os_errors(message: str) -> Callable[[Callable[_P, _R]], Callable[_P, _R]]:
    def decorate(function: Callable[_P, _R]) -> Callable[_P, _R]:
        @wraps(function)
        def wrapped(*args: _P.args, **kwargs: _P.kwargs) -> _R:
            try:
                return function(*args, **kwargs)
            except WorkspaceFileError:
                raise
            except OSError:
                raise WorkspaceFileIOError(message) from None

        return wrapped

    return decorate


@dataclass(frozen=True, slots=True)
class WorkspaceFilePolicy:
    """Explicit canonical relative path prefixes. Empty allowlists deny all access."""

    read_prefixes: tuple[str, ...] = ()
    write_prefixes: tuple[str, ...] = ()
    denied_read_paths: tuple[str, ...] = ()
    protected_write_paths: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for name in (
            "read_prefixes",
            "write_prefixes",
            "denied_read_paths",
            "protected_write_paths",
        ):
            value = getattr(self, name)
            if not isinstance(value, tuple):
                raise TypeError(f"{name} must be a tuple")
            for path in value:
                _validate_relative_path(path, allow_root=True)


class WorkspaceFiles:
    """Open-directory-FD based byte access with bounded paths and atomic CAS writes."""

    def __init__(self, root: Path, policy: WorkspaceFilePolicy) -> None:
        if not isinstance(root, Path) or not root.is_absolute():
            raise WorkspaceFileDenied("workspace root must be an absolute path")
        root_text = str(root)
        if "\x00" in root_text or os.path.realpath(root_text) != root_text:
            raise WorkspaceFileDenied("workspace root must be canonical and contain no symlink")
        if not isinstance(policy, WorkspaceFilePolicy):
            raise TypeError("policy must be a WorkspaceFilePolicy")
        try:
            root_stat = os.lstat(root_text)
            if not stat.S_ISDIR(root_stat.st_mode) or root_stat.st_uid != os.geteuid():
                raise WorkspaceFileDenied("workspace root is not an owned directory")
            if root_stat.st_mode & 0o022:
                raise WorkspaceFileDenied("workspace root has unsafe write permissions")
            self._fd = os.open(
                root_text, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW
            )
        except WorkspaceFileError:
            raise
        except OSError:
            raise WorkspaceFileDenied("workspace root cannot be opened safely") from None
        self._root = root_text
        self._identity = (root_stat.st_dev, root_stat.st_ino)
        self._policy = policy
        self._closed = False
        self._operation_lock = threading.RLock()

    def __enter__(self) -> WorkspaceFiles:
        self._ensure_open()
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

    @_sanitize_os_errors("workspace service could not be closed safely")
    def close(self) -> None:
        with self._operation_lock:
            if not self._closed:
                self._closed = True
                os.close(self._fd)

    def check_read_path(self, path: str) -> None:
        """Check the read allowlist without touching the filesystem."""
        _validate_relative_path(path, allow_root=False)
        self._require_read(path)

    def check_list_path(self, path: str = ".") -> None:
        """Check the list allowlist without touching the filesystem."""
        _validate_relative_path(path, allow_root=True)
        self._require_list(path)

    def check_write_path(self, path: str) -> None:
        """Check the write allowlist without touching the filesystem."""
        _validate_relative_path(path, allow_root=False)
        self._require_write(path)

    def check_mkdir_path(self, path: str) -> None:
        """Check the directory-creation allowlist without touching the filesystem."""
        _validate_relative_path(path, allow_root=False)
        self._require_write(path)

    @_sanitize_os_errors("workspace read could not be completed safely")
    def read_bytes(self, path: str, *, max_bytes: int = _MAX_READ_BYTES) -> bytes:
        parts = _validate_relative_path(path, allow_root=False)
        _validate_bound(max_bytes, _MAX_READ_BYTES, "max_bytes")
        self._require_read(path)
        with self._locked(False):
            parent_fd = self._open_parent(parts[:-1])
            try:
                fd = self._open_regular(parent_fd, parts[-1])
                try:
                    data = _read_limited(fd, max_bytes)
                finally:
                    os.close(fd)
            finally:
                os.close(parent_fd)
            return data

    @_sanitize_os_errors("workspace listing could not be completed safely")
    def list_dir(self, path: str = ".", *, max_entries: int = _MAX_LIST_ENTRIES) -> tuple[str, ...]:
        parts = _validate_relative_path(path, allow_root=True)
        _validate_bound(max_entries, _MAX_LIST_ENTRIES, "max_entries")
        self._require_list(path)
        with self._locked(False):
            directory_fd = self._open_directory(parts)
            try:
                try:
                    iterator = os.scandir(directory_fd)
                    names: list[str] = []
                    scanned = 0
                    with iterator:
                        for entry in iterator:
                            scanned += 1
                            if scanned > _MAX_LIST_ENTRIES:
                                raise WorkspaceFileLimit(
                                    "workspace directory exceeds its entry limit"
                                )
                            if self._visible_child(path, entry.name):
                                names.append(entry.name)
                except OSError:
                    raise WorkspaceFileDenied("workspace directory cannot be listed") from None
                visible = sorted(names)
                if len(visible) > max_entries:
                    raise WorkspaceFileLimit("workspace listing exceeds its entry limit")
                return tuple(visible)
            finally:
                os.close(directory_fd)

    @_sanitize_os_errors("workspace write could not be completed safely")
    def write_bytes(self, path: str, data: bytes, *, expected_sha256: str | None) -> str:
        parts = _validate_relative_path(path, allow_root=False)
        if not isinstance(data, bytes):
            raise TypeError("data must be bytes")
        if len(data) > _MAX_WRITE_BYTES:
            raise WorkspaceFileLimit("workspace write exceeds its byte limit")
        if expected_sha256 is not None and (
            not isinstance(expected_sha256, str)
            or len(expected_sha256) != 64
            or any(character not in "0123456789abcdef" for character in expected_sha256)
        ):
            raise WorkspaceFileDenied("expected_sha256 is invalid")
        self._require_write(path)
        digest = hashlib.sha256(data).hexdigest()
        with self._locked(True):
            parent_fd = self._open_parent(parts[:-1])
            temporary: str | None = None
            try:
                existing = self._existing_file_state(parent_fd, parts[-1])
                if expected_sha256 is None:
                    if existing is not None:
                        raise WorkspaceFileConflict("create-only write target already exists")
                    mode = 0o600
                else:
                    if existing is None:
                        raise WorkspaceFileConflict("write target does not match expected digest")
                    old_digest, mode = existing
                    if old_digest != expected_sha256:
                        raise WorkspaceFileConflict("write target does not match expected digest")
                temporary = f".harness-write-{secrets.token_hex(16)}"
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | os.O_NOFOLLOW
                temp_fd = os.open(temporary, flags, mode, dir_fd=parent_fd)
                try:
                    _write_all(temp_fd, data)
                    os.fchmod(temp_fd, mode)
                    os.fsync(temp_fd)
                finally:
                    os.close(temp_fd)
                self._check_root_identity()
                os.replace(temporary, parts[-1], src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
                temporary = None
                os.fsync(parent_fd)
            except WorkspaceFileError:
                raise
            except OSError:
                raise WorkspaceFileIOError(
                    "workspace write could not be completed safely"
                ) from None
            finally:
                if temporary is not None:
                    try:
                        os.unlink(temporary, dir_fd=parent_fd)
                    except OSError:
                        pass
                os.close(parent_fd)
        return digest

    @_sanitize_os_errors("workspace directory could not be created safely")
    def mkdir(self, path: str) -> None:
        """Create one to eight explicitly named directories; parents must already exist."""
        parts = _validate_relative_path(path, allow_root=False)
        if len(parts) > _MAX_MKDIR_DEPTH:
            raise WorkspaceFileLimit("directory path exceeds its depth limit")
        self._require_write(path)
        with self._locked(True):
            parent_fd = self._open_parent(parts[:-1])
            try:
                self._check_root_identity()
                try:
                    os.mkdir(parts[-1], 0o700, dir_fd=parent_fd)
                    os.fsync(parent_fd)
                except FileExistsError:
                    raise WorkspaceFileConflict("workspace directory already exists") from None
                except OSError:
                    raise WorkspaceFileIOError(
                        "workspace directory could not be created safely"
                    ) from None
            finally:
                os.close(parent_fd)

    def _require_read(self, path: str) -> None:
        if _mandatory_denial(path) or _matches(path, self._policy.denied_read_paths):
            raise WorkspaceFileDenied("workspace read is denied")
        if not _matches(path, self._policy.read_prefixes):
            raise WorkspaceFileDenied("workspace read is outside the allowlist")

    def _require_list(self, path: str) -> None:
        if path == ".":
            if _matches(path, self._policy.denied_read_paths):
                raise WorkspaceFileDenied("workspace listing is denied")
            if not self._policy.read_prefixes:
                raise WorkspaceFileDenied("workspace listing is outside the allowlist")
            return
        if _mandatory_denial(path) or _matches(path, self._policy.denied_read_paths):
            raise WorkspaceFileDenied("workspace listing is denied")
        if not _matches(path, self._policy.read_prefixes) and not any(
            _is_prefix(path, prefix) for prefix in self._policy.read_prefixes
        ):
            raise WorkspaceFileDenied("workspace listing is outside the allowlist")

    def _require_write(self, path: str) -> None:
        if _mandatory_denial(path) or _matches(path, self._policy.protected_write_paths):
            raise WorkspaceFileDenied("workspace write is denied")
        if not _matches(path, self._policy.write_prefixes):
            raise WorkspaceFileDenied("workspace write is outside the allowlist")

    def _visible_child(self, directory: str, name: str) -> bool:
        candidate = name if directory == "." else f"{directory}/{name}"
        if _mandatory_denial(candidate) or _matches(candidate, self._policy.denied_read_paths):
            return False
        return any(
            _is_prefix(candidate, prefix) or _is_prefix(prefix, candidate)
            for prefix in self._policy.read_prefixes
        )

    @contextmanager
    def _locked(self, exclusive: bool) -> Iterator[None]:
        with self._operation_lock:
            self._ensure_open()
            try:
                fcntl.flock(self._fd, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
                self._check_root_identity()
            except OSError:
                raise WorkspaceFileClosed("workspace root is unavailable") from None
            try:
                yield
            except BaseException:
                try:
                    self._unlock()
                except WorkspaceFileIOError:
                    pass
                raise
            else:
                self._unlock()

    def _unlock(self) -> None:
        if self._closed:
            return
        try:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
        except OSError:
            self._force_close()
            raise WorkspaceFileIOError("workspace lock could not be released safely") from None

    def _force_close(self) -> None:
        if not self._closed:
            self._closed = True
            try:
                os.close(self._fd)
            except OSError:
                pass

    def _ensure_open(self) -> None:
        if self._closed:
            raise WorkspaceFileClosed("workspace service is closed")
        self._check_root_identity()

    def _check_root_identity(self) -> None:
        if self._closed:
            raise WorkspaceFileClosed("workspace service is closed")
        try:
            descriptor_stat = os.fstat(self._fd)
            path_stat = os.lstat(self._root)
        except OSError:
            self.close()
            raise WorkspaceFileClosed("workspace root identity changed") from None
        if (
            not stat.S_ISDIR(path_stat.st_mode)
            or (descriptor_stat.st_dev, descriptor_stat.st_ino) != self._identity
            or (path_stat.st_dev, path_stat.st_ino) != self._identity
            or path_stat.st_uid != os.geteuid()
            or path_stat.st_mode & 0o022
        ):
            self.close()
            raise WorkspaceFileClosed("workspace root identity changed")

    def _open_parent(self, parts: tuple[str, ...]) -> int:
        return self._open_directory(parts)

    def _open_directory(self, parts: tuple[str, ...]) -> int:
        current = os.dup(self._fd)
        try:
            for part in parts:
                try:
                    next_fd = os.open(
                        part,
                        os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW,
                        dir_fd=current,
                    )
                except OSError:
                    raise WorkspaceFileDenied("workspace path is not a safe directory") from None
                try:
                    info = os.fstat(next_fd)
                except OSError:
                    os.close(next_fd)
                    raise WorkspaceFileDenied("workspace path is not a safe directory") from None
                if info.st_uid != os.geteuid() or info.st_mode & 0o022:
                    os.close(next_fd)
                    raise WorkspaceFileDenied("workspace path has unsafe directory ownership")
                os.close(current)
                current = next_fd
            return current
        except BaseException:
            os.close(current)
            raise

    def _open_regular(self, parent_fd: int, name: str) -> int:
        fd: int | None = None
        try:
            fd = os.open(
                name,
                os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=parent_fd,
            )
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise WorkspaceFileDenied("workspace file is not a safe regular file")
            return fd
        except WorkspaceFileError:
            if fd is not None:
                os.close(fd)
            raise
        except OSError:
            if fd is not None:
                os.close(fd)
            raise WorkspaceFileDenied("workspace file cannot be opened safely") from None

    def _existing_file_state(self, parent_fd: int, name: str) -> tuple[str, int] | None:
        try:
            before = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        except FileNotFoundError:
            return None
        except OSError:
            raise WorkspaceFileDenied("workspace target cannot be inspected safely") from None
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise WorkspaceFileDenied("workspace target is not a safe regular file")
        mode = stat.S_IMODE(before.st_mode)
        if mode & 0o6002:
            raise WorkspaceFileDenied("workspace target has unsafe permissions")
        fd = self._open_regular(parent_fd, name)
        try:
            after = os.fstat(fd)
            if (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino):
                raise WorkspaceFileDenied("workspace target changed during inspection")
            digest = hashlib.sha256(_read_limited(fd, _MAX_WRITE_BYTES)).hexdigest()
            return digest, mode
        finally:
            os.close(fd)


def _validate_relative_path(path: object, *, allow_root: bool) -> tuple[str, ...]:
    if not isinstance(path, str) or not path:
        raise WorkspaceFileDenied("workspace path is invalid")
    try:
        path_bytes = path.encode("utf-8")
    except UnicodeEncodeError:
        raise WorkspaceFileDenied("workspace path is invalid") from None
    if len(path_bytes) > _MAX_PATH_BYTES or any(ord(character) < 0x20 for character in path):
        raise WorkspaceFileDenied("workspace path is invalid")
    if "\x00" in path or "\\" in path or path.startswith("/"):
        raise WorkspaceFileDenied("workspace path is invalid")
    if path == "." and allow_root:
        return ()
    parts = tuple(path.split("/"))
    if len(parts) > _MAX_PATH_DEPTH or any(part in ("", ".", "..") for part in parts):
        raise WorkspaceFileDenied("workspace path is invalid")
    if any(part.startswith("~") for part in parts):
        raise WorkspaceFileDenied("workspace path is invalid")
    return parts


def _matches(path: str, prefixes: tuple[str, ...]) -> bool:
    return any(prefix == "." or _is_prefix(prefix, path) for prefix in prefixes)


def _is_prefix(prefix: str, path: str) -> bool:
    return prefix == "." or prefix == path or path.startswith(f"{prefix}/")


def _mandatory_denial(path: str) -> bool:
    parts = path.split("/")
    for part in parts:
        lower = part.lower()
        if lower == ".git" or lower in (".ssh", ".aws", ".gnupg"):
            return True
        if lower == ".env" or lower.startswith(".env.") or lower == "auth.json":
            return True
        if lower.endswith((".pem", ".key")):
            return True
    return False


def _validate_bound(value: int, maximum: int, label: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise WorkspaceFileLimit(f"{label} is outside its allowed range")


def _read_limited(fd: int, maximum: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while total <= maximum:
        chunk = os.read(fd, min(_CHUNK_SIZE, maximum + 1 - total))
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)
        total += len(chunk)
    raise WorkspaceFileLimit("workspace file exceeds its byte limit")


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        count = os.write(fd, view)
        if count <= 0:
            raise OSError(errno.EIO, "short write")
        view = view[count:]
