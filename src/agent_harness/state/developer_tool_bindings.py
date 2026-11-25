"""Append-only per-Run pins for the effective Developer tool policy."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import secrets
import stat
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts import RunScope
from agent_harness.contracts.common import OpaqueId

_MAX_BINDING_BYTES: Final = 1_048_576
_MAX_JSON_DEPTH: Final = 64
_OPAQUE_ID = TypeAdapter(OpaqueId)
_FORMAT: Final = "agent-harness-developer-tool-binding-v1"
_AUTHORIZATION_FORMAT: Final = "agent-harness-developer-tool-authorization-v1"


class DeveloperToolBindingError(Exception):
    """A binding could not be safely read or written."""


class DeveloperToolBindingConflict(DeveloperToolBindingError):
    """The Run already has a different immutable policy binding."""


class DeveloperToolBindingCorrupt(DeveloperToolBindingError):
    """A retained binding failed integrity or format validation."""


@dataclass(frozen=True, slots=True)
class DeveloperToolBinding:
    scope: RunScope
    snapshot_id: str
    policy_json: str
    policy_sha256: str


@dataclass(frozen=True, slots=True)
class DeveloperToolAuthorization:
    """Immutable local authorization fact, distinct from a provider wire decision."""

    scope: RunScope
    snapshot_id: str
    action_id: str
    intent_fingerprint: str
    policy_sha256: str
    allowed: bool
    reason: str
    authorized_at: datetime


class DeveloperToolBindings:
    """Create-only policy bindings under an explicit private directory."""

    def __init__(
        self,
        root: Path,
        *,
        expected_identity: tuple[int, int, int, int] | None = None,
    ) -> None:
        if not isinstance(root, Path) or not root.is_absolute():
            raise DeveloperToolBindingError("binding root must be an absolute path")
        if expected_identity is not None and (
            not isinstance(expected_identity, tuple)
            or len(expected_identity) != 4
            or any(type(value) is not int or value < 0 for value in expected_identity)
            or expected_identity[3] > 0o7777
        ):
            raise DeveloperToolBindingError("binding root identity is invalid")
        root_text = str(root)
        if os.path.realpath(root_text) != root_text:
            raise DeveloperToolBindingError("binding root must be canonical and contain no symlink")
        try:
            info = os.lstat(root_text)
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
                raise DeveloperToolBindingError("binding root must be an owned directory")
            if info.st_mode & 0o022:
                raise DeveloperToolBindingError("binding root has unsafe write permissions")
            actual_identity = (
                info.st_dev,
                info.st_ino,
                info.st_uid,
                stat.S_IMODE(info.st_mode),
            )
            if expected_identity is not None and actual_identity != expected_identity:
                raise DeveloperToolBindingError("binding root identity does not match launch pin")
            self._fd = os.open(
                root_text, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW
            )
        except DeveloperToolBindingError:
            raise
        except OSError:
            raise DeveloperToolBindingError("binding root cannot be opened safely") from None
        self._root = root_text
        self._identity = (info.st_dev, info.st_ino)
        self._expected_identity = expected_identity
        self._closed = False
        self._lock = threading.RLock()
        self._ensure_open()

    def __enter__(self) -> DeveloperToolBindings:
        self._ensure_open()
        return self

    @property
    def root(self) -> Path:
        """Return the explicit Harness-owned directory selected at construction."""
        self._ensure_open()
        return Path(self._root)

    def validate_identity(self) -> None:
        """Recheck the opened directory against its path and optional launch pin."""
        self._ensure_open()

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._closed = True
                try:
                    os.close(self._fd)
                except OSError:
                    raise DeveloperToolBindingError(
                        "binding store could not be closed safely"
                    ) from None

    def pin(self, scope: RunScope, snapshot_id: str, policy_json: str) -> DeveloperToolBinding:
        if not isinstance(scope, RunScope):
            raise TypeError("scope must be a RunScope")
        try:
            _OPAQUE_ID.validate_python(snapshot_id)
        except (ValidationError, TypeError, ValueError):
            raise DeveloperToolBindingError("snapshot_id is invalid") from None
        decoded = _parse_object(policy_json)
        normalized_policy = _canonical_json(decoded)
        if normalized_policy != policy_json:
            raise DeveloperToolBindingError("policy JSON must be canonical")
        if len(policy_json.encode("utf-8")) > _MAX_BINDING_BYTES:
            raise DeveloperToolBindingError("policy exceeds the binding size limit")
        digest = hashlib.sha256(policy_json.encode("utf-8")).hexdigest()
        binding = DeveloperToolBinding(scope, snapshot_id, policy_json, digest)
        payload = _canonical_json(
            {
                "format": _FORMAT,
                "schema_version": 1,
                "scope": scope.model_dump(mode="json"),
                "snapshot_id": snapshot_id,
                "policy": decoded,
                "policy_sha256": digest,
            }
        ).encode("utf-8")
        if len(payload) > _MAX_BINDING_BYTES:
            raise DeveloperToolBindingError("binding exceeds the storage size limit")
        name = _binding_name(scope)
        with self._locked():
            current = self._read(name)
            if current is not None:
                if current == binding:
                    return current
                raise DeveloperToolBindingConflict("Run already has a different policy binding")
            self._create(name, payload)
            return binding

    def authorize(
        self,
        scope: RunScope,
        snapshot_id: str,
        action_id: str,
        intent_fingerprint: str,
        policy_sha256: str,
        allowed: bool,
        reason: str,
        authorized_at: datetime,
    ) -> tuple[DeveloperToolAuthorization, bool]:
        """Commit a create-only local decision bound to the existing Run policy pin."""
        if not isinstance(scope, RunScope):
            raise TypeError("scope must be a RunScope")
        try:
            _OPAQUE_ID.validate_python(snapshot_id)
            _OPAQUE_ID.validate_python(action_id)
        except (ValidationError, TypeError, ValueError):
            raise DeveloperToolBindingError("authorization identity is invalid") from None
        if not _is_sha256(intent_fingerprint) or not _is_sha256(policy_sha256):
            raise DeveloperToolBindingError("authorization digest is invalid")
        if type(allowed) is not bool:
            raise DeveloperToolBindingError("authorization outcome is invalid")
        if not isinstance(reason, str) or not 1 <= len(reason) <= 1024 or not reason.isascii():
            raise DeveloperToolBindingError("authorization reason is invalid")
        if (
            not isinstance(authorized_at, datetime)
            or authorized_at.tzinfo is None
            or authorized_at.utcoffset() is None
        ):
            raise DeveloperToolBindingError("authorization time is invalid")
        receipt = DeveloperToolAuthorization(
            scope,
            snapshot_id,
            action_id,
            intent_fingerprint,
            policy_sha256,
            allowed,
            reason,
            authorized_at,
        )
        body = _authorization_body(receipt)
        payload = dict(body)
        payload["receipt_sha256"] = hashlib.sha256(
            _canonical_json(body).encode("utf-8")
        ).hexdigest()
        encoded = _canonical_json(payload).encode("utf-8")
        if len(encoded) > _MAX_BINDING_BYTES:
            raise DeveloperToolBindingError("authorization receipt exceeds its size limit")
        name = _authorization_name(scope, action_id)
        with self._locked():
            binding = self._read(_binding_name(scope))
            if (
                binding is None
                or binding.snapshot_id != snapshot_id
                or binding.policy_sha256 != policy_sha256
            ):
                raise DeveloperToolBindingConflict(
                    "authorization does not match the pinned Run policy"
                )
            current = self._read_authorization(name)
            if current is not None:
                if current == receipt:
                    return current, False
                raise DeveloperToolBindingConflict("action already has a different authorization")
            self._create(name, encoded)
            return receipt, True

    def get_authorization(
        self, scope: RunScope, action_id: str
    ) -> DeveloperToolAuthorization | None:
        if not isinstance(scope, RunScope):
            raise TypeError("scope must be a RunScope")
        try:
            _OPAQUE_ID.validate_python(action_id)
        except (ValidationError, TypeError, ValueError):
            raise DeveloperToolBindingError("action_id is invalid") from None
        with self._locked(exclusive=False):
            receipt = self._read_authorization(_authorization_name(scope, action_id))
            if receipt is not None:
                binding = self._read(_binding_name(scope))
                if (
                    binding is None
                    or binding.snapshot_id != receipt.snapshot_id
                    or binding.policy_sha256 != receipt.policy_sha256
                ):
                    raise DeveloperToolBindingCorrupt(
                        "authorization does not match its retained policy pin"
                    )
            return receipt

    def _read_authorization(self, name: str) -> DeveloperToolAuthorization | None:
        try:
            fd = os.open(name, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW, dir_fd=self._fd)
        except FileNotFoundError:
            return None
        except OSError:
            raise DeveloperToolBindingCorrupt(
                "authorization record cannot be opened safely"
            ) from None
        try:
            try:
                info = os.fstat(fd)
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_nlink != 1
                    or info.st_uid != os.geteuid()
                    or stat.S_IMODE(info.st_mode) & 0o6002
                    or info.st_size > _MAX_BINDING_BYTES
                ):
                    raise DeveloperToolBindingCorrupt("authorization record is unsafe or oversized")
                raw = _read_bounded(fd)
            except DeveloperToolBindingError:
                raise
            except OSError:
                raise DeveloperToolBindingCorrupt(
                    "authorization record cannot be read safely"
                ) from None
        finally:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            record = _parse_object(raw.decode("utf-8"))
            expected = {
                "format",
                "schema_version",
                "scope",
                "snapshot_id",
                "action_id",
                "intent_fingerprint",
                "policy_sha256",
                "allowed",
                "reason",
                "authorized_at",
                "receipt_sha256",
            }
            if set(record) != expected:
                raise ValueError
            if record["format"] != _AUTHORIZATION_FORMAT or record["schema_version"] != 1:
                raise ValueError
            intent_fingerprint = record["intent_fingerprint"]
            policy_sha256 = record["policy_sha256"]
            allowed = record["allowed"]
            reason = record["reason"]
            authorized_at = record["authorized_at"]
            if (
                not isinstance(intent_fingerprint, str)
                or not isinstance(policy_sha256, str)
                or not isinstance(allowed, bool)
                or not isinstance(reason, str)
                or not isinstance(authorized_at, str)
            ):
                raise ValueError
            receipt = DeveloperToolAuthorization(
                scope=RunScope.model_validate(record["scope"]),
                snapshot_id=_OPAQUE_ID.validate_python(record["snapshot_id"]),
                action_id=_OPAQUE_ID.validate_python(record["action_id"]),
                intent_fingerprint=intent_fingerprint,
                policy_sha256=policy_sha256,
                allowed=allowed,
                reason=reason,
                authorized_at=datetime.fromisoformat(authorized_at),
            )
            body = _authorization_body(receipt)
            checksum = hashlib.sha256(_canonical_json(body).encode("utf-8")).hexdigest()
            if (
                checksum != record["receipt_sha256"]
                or _authorization_name(receipt.scope, receipt.action_id) != name
                or not _is_sha256(receipt.intent_fingerprint)
                or not _is_sha256(receipt.policy_sha256)
                or type(receipt.allowed) is not bool
                or not receipt.reason.isascii()
                or receipt.authorized_at.tzinfo is None
                or receipt.authorized_at.utcoffset() is None
            ):
                raise ValueError
            return receipt
        except (DeveloperToolBindingError, ValidationError, ValueError, TypeError, RecursionError):
            raise DeveloperToolBindingCorrupt(
                "authorization record is malformed or corrupt"
            ) from None

    def _read(self, name: str) -> DeveloperToolBinding | None:
        try:
            fd = os.open(name, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW, dir_fd=self._fd)
        except FileNotFoundError:
            return None
        except OSError:
            raise DeveloperToolBindingCorrupt("binding record cannot be opened safely") from None
        try:
            try:
                info = os.fstat(fd)
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_nlink != 1
                    or info.st_uid != os.geteuid()
                    or stat.S_IMODE(info.st_mode) & 0o6002
                    or info.st_size > _MAX_BINDING_BYTES
                ):
                    raise DeveloperToolBindingCorrupt("binding record is unsafe or oversized")
                raw = _read_bounded(fd)
            except DeveloperToolBindingError:
                raise
            except OSError:
                raise DeveloperToolBindingCorrupt("binding record cannot be read safely") from None
        finally:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            record = _parse_object(raw.decode("utf-8"))
            if set(record) != {
                "format",
                "schema_version",
                "scope",
                "snapshot_id",
                "policy",
                "policy_sha256",
            }:
                raise ValueError
            if record["format"] != _FORMAT or record["schema_version"] != 1:
                raise ValueError
            scope = RunScope.model_validate(record["scope"])
            snapshot_id = _OPAQUE_ID.validate_python(record["snapshot_id"])
            policy_obj = record["policy"]
            if not isinstance(policy_obj, dict):
                raise ValueError
            policy_json = _canonical_json(policy_obj)
            digest = hashlib.sha256(policy_json.encode("utf-8")).hexdigest()
            if digest != record["policy_sha256"] or _binding_name(scope) != name:
                raise ValueError
            return DeveloperToolBinding(scope, snapshot_id, policy_json, digest)
        except DeveloperToolBindingError:
            raise DeveloperToolBindingCorrupt("binding record is malformed or corrupt") from None
        except (UnicodeDecodeError, ValueError, TypeError, ValidationError, RecursionError):
            raise DeveloperToolBindingCorrupt("binding record is malformed or corrupt") from None

    def _create(self, name: str, payload: bytes) -> None:
        temporary = f".pending-{secrets.token_hex(16)}"
        fd: int | None = None
        try:
            fd = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | os.O_NOFOLLOW,
                0o600,
                dir_fd=self._fd,
            )
            _write_all(fd, payload)
            os.fsync(fd)
            os.close(fd)
            fd = None
            self._check_identity()
            os.link(
                temporary,
                name,
                src_dir_fd=self._fd,
                dst_dir_fd=self._fd,
                follow_symlinks=False,
            )
            os.unlink(temporary, dir_fd=self._fd)
            os.fsync(self._fd)
        except FileExistsError:
            raise DeveloperToolBindingConflict("Run already has a policy binding") from None
        except DeveloperToolBindingError:
            raise
        except OSError:
            raise DeveloperToolBindingError("binding could not be stored safely") from None
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            try:
                os.unlink(temporary, dir_fd=self._fd)
            except OSError:
                pass

    @contextmanager
    def _locked(self, *, exclusive: bool = True) -> Iterator[None]:
        with self._lock:
            self._ensure_open()
            try:
                operation = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
                fcntl.flock(self._fd, operation)
                self._check_identity()
            except OSError:
                raise DeveloperToolBindingError("binding store is unavailable") from None
            try:
                yield
            except BaseException:
                try:
                    fcntl.flock(self._fd, fcntl.LOCK_UN)
                except OSError:
                    self._force_close()
                raise
            else:
                try:
                    fcntl.flock(self._fd, fcntl.LOCK_UN)
                except OSError:
                    self._force_close()
                    raise DeveloperToolBindingError("binding lock could not be released") from None

    def _ensure_open(self) -> None:
        if self._closed:
            raise DeveloperToolBindingError("binding store is closed")
        self._check_identity()

    def _check_identity(self) -> None:
        if self._closed:
            raise DeveloperToolBindingError("binding store is closed")
        try:
            descriptor = os.fstat(self._fd)
            current = os.lstat(self._root)
        except OSError:
            self._force_close()
            raise DeveloperToolBindingError("binding root identity changed") from None
        if (
            not stat.S_ISDIR(current.st_mode)
            or (descriptor.st_dev, descriptor.st_ino) != self._identity
            or (current.st_dev, current.st_ino) != self._identity
            or current.st_uid != os.geteuid()
            or current.st_mode & 0o022
            or (
                self._expected_identity is not None
                and (
                    descriptor.st_dev,
                    descriptor.st_ino,
                    descriptor.st_uid,
                    stat.S_IMODE(descriptor.st_mode),
                )
                != self._expected_identity
            )
            or (
                self._expected_identity is not None
                and (
                    current.st_dev,
                    current.st_ino,
                    current.st_uid,
                    stat.S_IMODE(current.st_mode),
                )
                != self._expected_identity
            )
        ):
            self._force_close()
            raise DeveloperToolBindingError("binding root identity changed")

    def _force_close(self) -> None:
        if not self._closed:
            self._closed = True
            try:
                os.close(self._fd)
            except OSError:
                pass


def _binding_name(scope: RunScope) -> str:
    encoded = _canonical_json(scope.model_dump(mode="json")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest() + ".json"


def _authorization_name(scope: RunScope, action_id: str) -> str:
    encoded = _canonical_json(
        {"action_id": action_id, "scope": scope.model_dump(mode="json")}
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest() + ".authorization.json"


def _authorization_body(receipt: DeveloperToolAuthorization) -> dict[str, object]:
    return {
        "format": _AUTHORIZATION_FORMAT,
        "schema_version": 1,
        "scope": receipt.scope.model_dump(mode="json"),
        "snapshot_id": receipt.snapshot_id,
        "action_id": receipt.action_id,
        "intent_fingerprint": receipt.intent_fingerprint,
        "policy_sha256": receipt.policy_sha256,
        "allowed": receipt.allowed,
        "reason": receipt.reason,
        "authorized_at": receipt.authorized_at.isoformat(),
    }


def _is_sha256(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


def _parse_object(raw: str) -> dict[str, object]:
    if not isinstance(raw, str):
        raise DeveloperToolBindingError("binding input is invalid or oversized")
    try:
        if len(raw.encode("utf-8")) > _MAX_BINDING_BYTES:
            raise ValueError
        value = json.loads(
            raw,
            object_pairs_hook=_unique_pairs,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError()),
        )
        if not isinstance(value, dict) or _depth(value) > _MAX_JSON_DEPTH:
            raise ValueError
        return value
    except (UnicodeEncodeError, UnicodeDecodeError, ValueError, TypeError, RecursionError):
        raise DeveloperToolBindingError("binding JSON is malformed") from None


def _canonical_json(value: object) -> str:
    try:
        return json.dumps(
            value, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":")
        )
    except (TypeError, ValueError, RecursionError):
        raise DeveloperToolBindingError("binding data cannot be serialized") from None


def _unique_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _depth(value: object, level: int = 0) -> int:
    if level > _MAX_JSON_DEPTH:
        return level
    if isinstance(value, dict):
        return max((_depth(item, level + 1) for item in value.values()), default=level)
    if isinstance(value, list):
        return max((_depth(item, level + 1) for item in value), default=level)
    return level


def _read_bounded(fd: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while total <= _MAX_BINDING_BYTES:
        chunk = os.read(fd, min(65536, _MAX_BINDING_BYTES + 1 - total))
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)
        total += len(chunk)
    raise DeveloperToolBindingCorrupt("binding record is oversized")


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise OSError("short write")
        view = view[written:]


__all__ = [
    "DeveloperToolBinding",
    "DeveloperToolBindingConflict",
    "DeveloperToolBindingCorrupt",
    "DeveloperToolBindingError",
    "DeveloperToolAuthorization",
    "DeveloperToolBindings",
]
