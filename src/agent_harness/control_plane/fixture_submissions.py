"""Validated synchronous facade for explicitly supplied fixture submissions."""

from __future__ import annotations

import json
import os
import stat
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts.common import OpaqueId
from agent_harness.contracts.configuration import ConfigurationSnapshot, ProjectDefinition
from agent_harness.contracts.submission import FixtureSubmissionRequest
from agent_harness.core import FixtureTaskSpec
from agent_harness.state.interfaces import (
    ConfigurationStore,
    StorageError,
)
from agent_harness.state.sqlite_submissions import SQLiteFixtureSubmissionStore
from agent_harness.state.submissions import (
    FixtureSubmissionCursor,
    FixtureSubmissionPage,
    StoredFixtureSubmission,
    SubmissionConflict,
)

_ID = TypeAdapter(OpaqueId)
_CATALOG_NAME = "submissions.sqlite"
_CATALOG_TIMEOUT = 0.05


class FixtureSubmissionServiceError(Exception):
    """Base class for validated fixture submission facade failures."""


class FixtureSubmissionServiceInvalidInput(FixtureSubmissionServiceError):
    """An explicit request or inspection argument is invalid."""


class FixtureSubmissionServicePathError(FixtureSubmissionServiceError):
    """The explicit state root or catalog path is unsafe or changed."""


class FixtureSubmissionServiceConfigurationError(FixtureSubmissionServiceError):
    """The selected immutable Project revision or snapshot is unavailable."""


class FixtureSubmissionService:
    """Validate fixture requests against one explicit shared configuration source."""

    def __init__(
        self, state_root: Path, runtime_id: str, configuration: ConfigurationStore
    ) -> None:
        if not isinstance(state_root, Path):
            raise FixtureSubmissionServiceInvalidInput("state_root must be a pathlib.Path")
        self._runtime_id = _validate_id(runtime_id, "runtime_id is invalid")
        _validate_root(state_root)
        self._root = state_root
        self._root_identity = _stat_identity(state_root)
        self._configuration = configuration
        self._store: SQLiteFixtureSubmissionStore | None = None
        self._catalog_identity: tuple[int, int] | None = None

    def submit(self, request: FixtureSubmissionRequest) -> StoredFixtureSubmission:
        valid_request, spec = _validate_full_request(request, self._runtime_id)
        self._ensure_root()

        existing_path = self._catalog_file_identity(allow_absent=True)
        if existing_path is not None:
            store = self._ensure_catalog(provision=False)
            existing = store.get_submission(valid_request.submission_id)
            if existing is not None:
                if existing.request != valid_request:
                    raise SubmissionConflict("submission identity already contains different data")
                return existing

        observed_at = _utc_now()
        if _future_timestamps(valid_request, spec, observed_at):
            raise FixtureSubmissionServiceInvalidInput(
                "submission timestamps must not be in the future"
            )

        _validate_source(self._configuration, spec)
        self._ensure_root()
        if existing_path is not None:
            current = self._catalog_file_identity(allow_absent=False)
            if current != existing_path:
                raise FixtureSubmissionServicePathError("submission catalog identity changed")
        store = self._ensure_catalog(provision=True)
        return store.register(valid_request)

    def get_submission(self, submission_id: str) -> StoredFixtureSubmission | None:
        identifier = _validate_id(submission_id, "submission_id is invalid")
        self._ensure_root()
        store = self._ensure_catalog(provision=True)
        return store.get_submission(identifier)

    def list_submissions(
        self, *, limit: int = 64, cursor: FixtureSubmissionCursor | None = None
    ) -> FixtureSubmissionPage:
        if type(limit) is not int or not 1 <= limit <= 64:
            raise FixtureSubmissionServiceInvalidInput("limit must be an integer from 1 through 64")
        valid_cursor = _validate_cursor(cursor, self._runtime_id)
        self._ensure_root()
        store = self._ensure_catalog(provision=True)
        return store.list_submissions(limit=limit, cursor=valid_cursor)

    def _ensure_root(self) -> None:
        _validate_root(self._root)
        if _stat_identity(self._root) != self._root_identity:
            raise FixtureSubmissionServicePathError("state_root identity changed")

    def _catalog_file_identity(self, *, allow_absent: bool) -> tuple[int, int] | None:
        self._ensure_root()
        path = self._root / _CATALOG_NAME
        try:
            info = path.lstat()
        except FileNotFoundError as error:
            if self._catalog_identity is not None or not allow_absent:
                raise FixtureSubmissionServicePathError(
                    "submission catalog is unavailable"
                ) from error
            return None
        except OSError as error:
            raise FixtureSubmissionServicePathError("submission catalog is unavailable") from error
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            raise FixtureSubmissionServicePathError("submission catalog must be a regular file")
        if info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise FixtureSubmissionServicePathError(
                "submission catalog ownership or mode is unsafe"
            )
        identity = (info.st_dev, info.st_ino)
        if self._catalog_identity is not None and identity != self._catalog_identity:
            raise FixtureSubmissionServicePathError("submission catalog identity changed")
        return identity

    def _ensure_catalog(self, *, provision: bool) -> SQLiteFixtureSubmissionStore:
        self._ensure_root()
        identity = self._catalog_file_identity(allow_absent=True)
        if identity is None:
            if not provision:
                raise FixtureSubmissionServicePathError("submission catalog is unavailable")
            _create_catalog_file(self._root / _CATALOG_NAME)
            identity = self._catalog_file_identity(allow_absent=False)
            assert identity is not None
        if self._store is not None:
            return self._store

        path = self._root / _CATALOG_NAME
        try:
            store = SQLiteFixtureSubmissionStore(path, self._runtime_id, timeout=_CATALOG_TIMEOUT)
        except StorageError:
            raise
        except OSError as error:
            raise FixtureSubmissionServicePathError("submission catalog is unavailable") from error
        self._ensure_root()
        after_open = self._catalog_file_identity(allow_absent=False)
        if after_open != identity:
            raise FixtureSubmissionServicePathError("submission catalog identity changed")
        self._catalog_identity = identity
        self._store = store
        return store


def _validate_root(root: Path) -> None:
    try:
        if not root.is_absolute() or root.resolve(strict=True) != root:
            raise FixtureSubmissionServicePathError(
                "state_root must be an existing canonical absolute path"
            )
        info = root.lstat()
    except FixtureSubmissionServicePathError:
        raise
    except (OSError, RuntimeError) as error:
        raise FixtureSubmissionServicePathError("state_root is unavailable or unsafe") from error
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise FixtureSubmissionServicePathError("state_root must be a non-symlink directory")
    if info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise FixtureSubmissionServicePathError("state_root ownership or permissions are unsafe")


def _stat_identity(path: Path) -> tuple[int, int]:
    try:
        info = path.stat()
    except OSError as error:
        raise FixtureSubmissionServicePathError("state path is unavailable") from error
    return info.st_dev, info.st_ino


def _validate_id(value: object, message: str) -> str:
    try:
        return _ID.validate_python(value, strict=True)
    except (ValidationError, TypeError) as error:
        raise FixtureSubmissionServiceInvalidInput(message) from error


def _validate_cursor(
    cursor: FixtureSubmissionCursor | None, runtime_id: str
) -> FixtureSubmissionCursor | None:
    if cursor is None:
        return None
    if not isinstance(cursor, FixtureSubmissionCursor):
        raise FixtureSubmissionServiceInvalidInput("cursor is invalid")
    try:
        valid = FixtureSubmissionCursor.model_validate_json(cursor.model_dump_json(warnings=False))
    except (ValidationError, TypeError, ValueError) as error:
        raise FixtureSubmissionServiceInvalidInput("cursor is invalid") from error
    if valid.runtime_id != runtime_id:
        raise FixtureSubmissionServiceInvalidInput("cursor Runtime does not match this service")
    return valid


def _validate_full_request(
    value: FixtureSubmissionRequest, runtime_id: str
) -> tuple[FixtureSubmissionRequest, FixtureTaskSpec]:
    if not isinstance(value, FixtureSubmissionRequest):
        raise FixtureSubmissionServiceInvalidInput("submission request is invalid")
    try:
        request = FixtureSubmissionRequest.model_validate_json(
            value.model_dump_json(warnings=False)
        )
    except (ValidationError, TypeError, ValueError) as error:
        raise FixtureSubmissionServiceInvalidInput("submission request is invalid") from error
    if request.runtime_id != runtime_id:
        raise FixtureSubmissionServiceInvalidInput("submission Runtime does not match this service")
    try:
        spec = FixtureTaskSpec.model_validate_json(request.spec_json)
        canonical = json.dumps(
            spec.model_dump(mode="json", warnings=False),
            ensure_ascii=True,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        )
    except (ValidationError, TypeError, ValueError, UnicodeError) as error:
        raise FixtureSubmissionServiceInvalidInput("fixture specification is invalid") from error
    if (
        spec.test_only is not True
        or canonical != request.spec_json
        or spec.scope != request.scope
        or spec.digest != request.spec_sha256
    ):
        raise FixtureSubmissionServiceInvalidInput(
            "fixture specification identity does not match the submission"
        )
    return request, spec


def _future_timestamps(
    request: FixtureSubmissionRequest, spec: FixtureTaskSpec, observed_at: datetime
) -> bool:
    timestamps = (
        request.requested_at,
        spec.attached_at,
        spec.evaluated_at,
        spec.report_created_at,
        *(output.record.created_at for output in spec.outputs),
    )
    return any(timestamp > observed_at for timestamp in timestamps)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _validate_source(configuration: ConfigurationStore, spec: FixtureTaskSpec) -> None:
    project = _read_source_model(
        getattr(configuration, "get_project_revision", None),
        (spec.project.project_id, spec.project.config_revision),
        ProjectDefinition,
        "selected Project revision",
    )
    snapshot = _read_source_model(
        getattr(configuration, "get_snapshot", None),
        (spec.project.project_id, spec.snapshot.snapshot_id),
        ConfigurationSnapshot,
        "selected configuration snapshot",
    )
    if project != spec.project or snapshot != spec.snapshot:
        raise FixtureSubmissionServiceConfigurationError(
            "selected configuration does not match the fixture specification"
        )


def _read_source_model[SourceModel: (ProjectDefinition, ConfigurationSnapshot)](
    method: Callable[..., object] | None,
    arguments: tuple[object, ...],
    model_type: type[SourceModel],
    label: str,
) -> SourceModel:
    if not callable(method):
        raise FixtureSubmissionServiceConfigurationError(
            "configuration source does not implement required exact reads"
        )
    try:
        value = method(*arguments)
    except StorageError:
        raise
    except Exception as error:
        raise FixtureSubmissionServiceConfigurationError(
            f"{label} could not be read from configuration"
        ) from error
    if not isinstance(value, model_type):
        raise FixtureSubmissionServiceConfigurationError(f"{label} is missing or malformed")
    try:
        return model_type.model_validate(value.model_dump(mode="python", warnings=False))
    except (ValidationError, TypeError, ValueError) as error:
        raise FixtureSubmissionServiceConfigurationError(f"{label} is malformed") from error


def _create_catalog_file(path: Path) -> None:
    required_flags = ("O_CREAT", "O_EXCL", "O_RDWR", "O_CLOEXEC", "O_NOFOLLOW")
    if any(not hasattr(os, name) for name in required_flags):
        raise FixtureSubmissionServicePathError("safe catalog creation is unsupported")
    flags = os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW
    descriptor: int | None = None
    try:
        try:
            descriptor = os.open(path, flags, 0o600)
        except FileExistsError:
            return
    except OSError as error:
        raise FixtureSubmissionServicePathError(
            "submission catalog could not be provisioned"
        ) from error
    finally:
        if descriptor is not None:
            try:
                os.close(descriptor)
            except OSError as error:
                raise FixtureSubmissionServicePathError(
                    "submission catalog could not be closed"
                ) from error


__all__ = [
    "FixtureSubmissionService",
    "FixtureSubmissionServiceConfigurationError",
    "FixtureSubmissionServiceError",
    "FixtureSubmissionServiceInvalidInput",
    "FixtureSubmissionServicePathError",
]
