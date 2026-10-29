"""Recoverable configuration-only preparation for retained fixture Tasks."""

from __future__ import annotations

import errno
import hashlib
import itertools
import json
import os
import stat
from contextlib import AbstractContextManager
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal, NoReturn

from pydantic import Field, StringConstraints, TypeAdapter, ValidationError, model_validator

from agent_harness.contracts.common import ContractModel, OpaqueId
from agent_harness.contracts.configuration import ConfigurationSnapshot, ProjectDefinition
from agent_harness.contracts.submission import FixtureSubmissionRequest
from agent_harness.control_plane.fixture_submissions import (
    FixtureSubmissionServiceInvalidInput,
    _future_timestamps,
    _read_source_model,
    _utc_now,
    _validate_full_request,
)
from agent_harness.core import FixtureTaskSpec
from agent_harness.core.fixture_task import _RUNNER_LOCK_NAME
from agent_harness.core.offline_run import (
    DriverBusyError,
    OfflineRunDriverError,
    _root_lock,
)
from agent_harness.runtime.local import (
    LocalOwnerLock,
    LocalOwnerLockContended,
    LocalOwnerPathError,
    LocalOwnerUnavailable,
)
from agent_harness.state.interfaces import (
    ConfigurationStore,
    StorageError,
    StorageUnavailable,
)
from agent_harness.state.sqlite_configuration import (
    _FORMAT_APPLICATION_ID,
    _FORMAT_VERSION,
    SQLiteConfigurationStore,
)
from agent_harness.state.sqlite_submissions import SQLiteFixtureSubmissionStore
from agent_harness.state.submissions import FixtureSubmissionReceipt, StoredFixtureSubmission

_ID = TypeAdapter(OpaqueId)
_DIGEST = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$")]
_REVISION = Annotated[int, Field(strict=True, ge=1, le=64)]
_RelativeRoot = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=128)]
_ROOT_PARENT = "fixture-tasks-v1"
_CATALOG_NAME = "submissions.sqlite"
_CONFIG_NAME = "configuration.sqlite"
_MANIFEST_NAME = "fixture-submission.json"
_PENDING_NAME = ".fixture-submission.pending"
_OWNER_LOCK_NAME = "runtime-owner.lock"
_OFFLINE_LOCK_NAME = ".agent-harness-offline-run.lock"
_BUSY_TIMEOUT = 0.05
_MAX_PROJECT_BYTES = 1_048_576
_MAX_HISTORY_BYTES = 16_777_216
_MAX_DIRECTORY_ENTRIES = 33
_MAX_MANIFEST_BYTES = 4096

_EXECUTION_DATABASES = (
    "execution.sqlite",
    "invocations.sqlite",
    "graph.sqlite",
    "tasks.sqlite",
    "artifacts.sqlite",
    "task_graph.sqlite",
)
_DATABASES = (_CONFIG_NAME, *_EXECUTION_DATABASES)
_LOCK_NAMES = (_OWNER_LOCK_NAME, _RUNNER_LOCK_NAME, _OFFLINE_LOCK_NAME)
_ALLOWED_NAMES = frozenset(
    (*_LOCK_NAMES, _MANIFEST_NAME, _PENDING_NAME)
    + tuple(
        f"{database}{suffix}"
        for database in _DATABASES
        for suffix in ("", "-journal", "-wal", "-shm")
    )
)


class FixturePreparationError(Exception):
    """Base error for configuration-only fixture Task preparation."""


class FixturePreparationInvalidInput(FixturePreparationError):
    """The selected submission or preparation argument is invalid."""


class FixturePreparationMissing(FixturePreparationError):
    """The required catalog or retained submission is absent."""


class FixturePreparationConflict(FixturePreparationError):
    """Retained input, mapping, binding or target facts conflict."""


class FixturePreparationPathError(FixturePreparationError):
    """A pinned local directory, file or identity is unsafe or changed."""


class FixturePreparationBusy(FixturePreparationError):
    """Another process holds a required local preparation lock."""


class FixturePreparationResult(ContractModel):
    """Fresh bounded evidence that the selected configuration was prepared."""

    receipt: FixtureSubmissionReceipt
    status: Literal["CONFIGURATION_PREPARED"]
    spec_sha256: _DIGEST
    history_sha256: _DIGEST
    prepared_project_revision: _REVISION
    snapshot_id: OpaqueId
    relative_task_root: _RelativeRoot

    @model_validator(mode="after")
    def validate_mapping(self) -> FixturePreparationResult:
        key = _mapping_key(
            self.receipt.runtime_id,
            self.receipt.scope.project_id,
            self.receipt.scope.task_id,
        )
        expected = f"{_ROOT_PARENT}/{key}"
        if self.relative_task_root != expected:
            raise ValueError("relative Task root does not match the receipt scope")
        return self


class PreparedFixtureTask:
    """Context-scoped handle retaining the per-Task resource lease."""

    def __init__(
        self,
        preparer: FixtureTaskPreparer,
        lease: LocalOwnerLock,
        result: FixturePreparationResult,
        spec: FixtureTaskSpec,
        directory: Path,
    ) -> None:
        self._result = result
        self._spec = spec
        self._state_directory = directory
        self._preparer = preparer
        self._lease = lease
        self._closed = False

    @property
    def result(self) -> FixturePreparationResult:
        return self._result

    @property
    def spec(self) -> FixtureTaskSpec:
        return self._spec

    @property
    def state_directory(self) -> Path:
        return self._state_directory

    def validate(self) -> None:
        if self._closed:
            raise FixturePreparationInvalidInput("preparation handle is closed")
        self._preparer._validate_handle(self._lease, self.state_directory)

    def _close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._lease.close()
        except LocalOwnerUnavailable as error:
            raise StorageUnavailable("Task owner lock release failed") from error


class _PreparationContext(AbstractContextManager[PreparedFixtureTask]):
    def __init__(self, preparer: FixtureTaskPreparer, submission_id: str) -> None:
        self._preparer = preparer
        self._submission_id = submission_id
        self._handle: PreparedFixtureTask | None = None

    def __enter__(self) -> PreparedFixtureTask:
        self._handle = self._preparer._prepare(self._submission_id)
        return self._handle

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        if self._handle is not None:
            self._handle._close()


class _ExistingPreparationContext(AbstractContextManager[PreparedFixtureTask]):
    def __init__(self, preparer: FixtureTaskPreparer, stored: StoredFixtureSubmission) -> None:
        self._preparer = preparer
        self._stored = stored
        self._handle: PreparedFixtureTask | None = None

    def __enter__(self) -> PreparedFixtureTask:
        self._handle = self._preparer._read_existing(self._stored)
        return self._handle

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        if self._handle is not None:
            self._handle._close()


class FixtureTaskPreparer:
    """Prepare only exact configuration history under one explicit Runtime root."""

    def __init__(
        self, state_root: Path, runtime_id: str, configuration: ConfigurationStore
    ) -> None:
        if not isinstance(state_root, Path):
            raise FixturePreparationInvalidInput("state_root must be a pathlib.Path")
        self._runtime_id = _validate_id(runtime_id)
        _validate_directory(state_root, root=True)
        self._root = state_root
        self._root_identity = _identity(state_root)
        self._configuration = configuration
        self._catalog_identity: tuple[int, int] | None = None
        self._parent_identity: tuple[int, int] | None = None
        self._task_identities: dict[str, tuple[int, int]] = {}
        self._manifest_identities: dict[str, tuple[int, int]] = {}
        self._configuration_identities: dict[str, tuple[int, int]] = {}
        self._lock_identities: dict[str, tuple[int, int]] = {}
        self._manifest_contents: dict[str, bytes] = {}
        self._store: SQLiteFixtureSubmissionStore | None = None

    def prepare(self, submission_id: str) -> _PreparationContext:
        identifier = _validate_id(submission_id)
        return _PreparationContext(self, identifier)

    def read_existing(self, stored: StoredFixtureSubmission) -> _ExistingPreparationContext:
        """Read a previously prepared Task without creating or repairing any resource."""
        if not isinstance(stored, StoredFixtureSubmission):
            raise FixturePreparationInvalidInput("retained submission is invalid")
        return _ExistingPreparationContext(self, stored)

    def _read_existing(self, stored: StoredFixtureSubmission) -> PreparedFixtureTask:
        """Open an exact prepared Task using existing paths and an existing owner lock only."""
        try:
            stored = StoredFixtureSubmission.model_validate_json(
                stored.model_dump_json(warnings=False)
            )
        except (ValidationError, TypeError, ValueError) as error:
            raise FixtureSubmissionServiceInvalidInput(
                "retained submission is malformed"
            ) from error
        request, spec = _validate_full_request(stored.request, self._runtime_id)
        if request != stored.request:
            raise FixtureSubmissionServiceInvalidInput(
                "retained submission changed during validation"
            )
        revision = spec.project.config_revision
        if revision > 64:
            raise FixturePreparationInvalidInput(
                "selected Project revision exceeds preparation bounds"
            )
        if _future_timestamps(request, spec, _utc_now()):
            raise FixturePreparationInvalidInput("submission timestamps are in the future")
        projects, snapshot, _, history_sha256 = self._read_source_history(spec)
        manifest = _manifest_bytes(stored, spec, history_sha256)
        mapping_key = _mapping_key(self._runtime_id, spec.project.project_id, spec.task.task_id)
        self._ensure_root()
        parent = self._root / _ROOT_PARENT
        parent_identity = _identity(parent)
        directory = parent / mapping_key
        directory_identity = _identity(directory)
        self._parent_identity = parent_identity
        self._task_identities[mapping_key] = directory_identity
        self._ensure_directory_chain(mapping_key, directory)

        lease = LocalOwnerLock(directory, existing_only=True)
        try:
            self._prevalidate_lock_files(directory, mapping_key)
            lease.acquire()
            self._validate_owner_lock(directory, lease, mapping_key)
            names = self._list_task_entries(directory)
            self._validate_entries(directory, mapping_key, names)
            if not {
                _MANIFEST_NAME,
                _CONFIG_NAME,
                _OWNER_LOCK_NAME,
                _RUNNER_LOCK_NAME,
            }.issubset(names):
                raise FixturePreparationPathError("prepared Task resources are incomplete")
            self._manifest_contents[mapping_key] = manifest
            self._validate_manifest(directory, mapping_key, manifest)
            config_path = directory / _CONFIG_NAME
            config_identity = self._configuration_identities.get(mapping_key)
            if config_identity is None or not _has_supported_configuration_header(
                config_path, config_identity
            ):
                raise FixturePreparationConflict("prepared configuration is unavailable")
            try:
                configuration = SQLiteConfigurationStore(config_path, timeout=_BUSY_TIMEOUT)
            except StorageError:
                raise
            except OSError as error:
                _raise_io(error, "configuration store is unavailable")
            complete, _, _ = self._preflight_target(
                configuration,
                directory,
                mapping_key,
                projects,
                snapshot,
                revision,
                lease,
                manifest,
            )
            if not complete:
                raise FixturePreparationConflict("prepared configuration is incomplete")
            self._verify_complete(
                configuration,
                directory,
                mapping_key,
                projects,
                snapshot,
                revision,
                lease,
                manifest,
            )
            result = FixturePreparationResult(
                receipt=stored.receipt,
                status="CONFIGURATION_PREPARED",
                spec_sha256=spec.digest,
                history_sha256=history_sha256,
                prepared_project_revision=revision,
                snapshot_id=spec.snapshot.snapshot_id,
                relative_task_root=f"{_ROOT_PARENT}/{mapping_key}",
            )
            return PreparedFixtureTask(self, lease, result, spec, directory)
        except BaseException:
            try:
                lease.close()
            except LocalOwnerUnavailable:
                pass
            raise

    def _prepare(self, submission_id: str) -> PreparedFixtureTask:
        stored = self._read_submission(submission_id)
        try:
            stored = StoredFixtureSubmission.model_validate_json(
                stored.model_dump_json(warnings=False)
            )
        except (ValidationError, TypeError, ValueError) as error:
            raise FixtureSubmissionServiceInvalidInput(
                "retained submission is malformed"
            ) from error
        request, spec = _validate_full_request(stored.request, self._runtime_id)
        if request != stored.request:
            raise FixtureSubmissionServiceInvalidInput(
                "retained submission changed during validation"
            )
        revision = spec.project.config_revision
        if revision > 64:
            raise FixturePreparationInvalidInput(
                "selected Project revision exceeds preparation bounds"
            )
        observed_at = _utc_now()
        if _future_timestamps(request, spec, observed_at):
            raise FixturePreparationInvalidInput("submission timestamps are in the future")
        projects, snapshot, history_json, history_sha256 = self._read_source_history(spec)
        manifest = _manifest_bytes(stored, spec, history_sha256)
        mapping_key = _mapping_key(self._runtime_id, spec.project.project_id, spec.task.task_id)
        relative = f"{_ROOT_PARENT}/{mapping_key}"
        directory = self._prepare_task_directory(mapping_key)

        lease = LocalOwnerLock(directory)
        runner_context: AbstractContextManager[None] | None = None
        runner_entered = False
        try:
            self._prevalidate_lock_files(directory, mapping_key)
            try:
                lease.acquire()
            except LocalOwnerLockContended as error:
                raise FixturePreparationBusy("Task preparation lock is held") from error
            except LocalOwnerPathError as error:
                raise FixturePreparationPathError("Task owner lock path is unsafe") from error
            except LocalOwnerUnavailable as error:
                raise StorageUnavailable("Task owner lock is unavailable") from error
            self._validate_owner_lock(directory, lease, mapping_key)
            runner_context = _root_lock(directory, _RUNNER_LOCK_NAME)
            try:
                runner_context.__enter__()
                runner_entered = True
            except DriverBusyError as error:
                raise FixturePreparationBusy("fixture Task runner lock is held") from error
            except OfflineRunDriverError as error:
                raise FixturePreparationPathError("fixture Task runner lock is unsafe") from error
            self._record_runner_lock(directory, mapping_key)
            self._validate_working_paths(directory, mapping_key, lease)
            names = self._list_task_entries(directory)
            self._validate_entries(directory, mapping_key, names)
            self._project_binding(directory, mapping_key, manifest, names)
            names = self._list_task_entries(directory)
            self._validate_entries(directory, mapping_key, names)
            execution_exists = _has_execution_files(names)
            configuration = self._open_configuration(directory, mapping_key, names, lease, manifest)
            complete, _, _ = self._preflight_target(
                configuration, directory, mapping_key, projects, snapshot, revision, lease, manifest
            )
            if execution_exists and not complete:
                raise FixturePreparationConflict(
                    "execution-bearing files require complete matching configuration"
                )
            if not execution_exists:
                self._write_configuration(
                    configuration,
                    directory,
                    mapping_key,
                    projects,
                    snapshot,
                    revision,
                    lease,
                    manifest,
                )
            self._verify_complete(
                configuration,
                directory,
                mapping_key,
                projects,
                snapshot,
                revision,
                lease,
                manifest,
            )
            if runner_context is not None and runner_entered:
                runner_context.__exit__(None, None, None)
                runner_entered = False
            result = FixturePreparationResult(
                receipt=stored.receipt,
                status="CONFIGURATION_PREPARED",
                spec_sha256=spec.digest,
                history_sha256=history_sha256,
                prepared_project_revision=revision,
                snapshot_id=spec.snapshot.snapshot_id,
                relative_task_root=relative,
            )
            handle = PreparedFixtureTask(self, lease, result, spec, directory)
            return handle
        except BaseException:
            if runner_context is not None and runner_entered:
                try:
                    runner_context.__exit__(None, None, None)
                except Exception:
                    pass
            try:
                lease.close()
            except LocalOwnerUnavailable:
                pass
            raise

    def _read_submission(self, submission_id: str) -> StoredFixtureSubmission:
        self._ensure_root()
        path = self._root / "submissions.sqlite"
        if _validate_optional_regular_file(path, links=1, label="submission catalog") is None:
            if self._catalog_identity is not None:
                raise FixturePreparationPathError("submission catalog identity changed")
            raise FixturePreparationMissing("submission catalog is missing")
        identity = _validate_regular_file(path, links=1, label="submission catalog")
        prior = self._catalog_identity
        if prior is not None and prior != identity:
            raise FixturePreparationPathError("submission catalog identity changed")
        if self._store is None:
            try:
                store = SQLiteFixtureSubmissionStore(path, self._runtime_id, timeout=_BUSY_TIMEOUT)
            except StorageError:
                raise
            except OSError as error:
                _raise_io(error, "submission catalog is unavailable")
            after = _validate_regular_file(path, links=1, label="submission catalog")
            if after != identity:
                raise FixturePreparationPathError("submission catalog identity changed")
            self._catalog_identity = identity
            self._store = store
        self._ensure_root()
        if _validate_regular_file(path, links=1, label="submission catalog") != identity:
            raise FixturePreparationPathError("submission catalog identity changed")
        try:
            stored = self._store.get_submission(submission_id)
        except StorageError:
            raise
        if stored is None:
            raise FixturePreparationMissing("retained submission is missing")
        return stored

    def _read_source_history(
        self, spec: FixtureTaskSpec
    ) -> tuple[tuple[ProjectDefinition, ...], ConfigurationSnapshot, tuple[str, ...], str]:
        projects: list[ProjectDefinition] = []
        canonical_projects: list[str] = []
        total_bytes = 0
        for revision in range(1, spec.project.config_revision + 1):
            project = _read_source_model(
                getattr(self._configuration, "get_project_revision", None),
                (spec.project.project_id, revision),
                ProjectDefinition,
                "selected Project history revision",
            )
            if project.project_id != spec.project.project_id or project.config_revision != revision:
                raise FixturePreparationConflict("Project history identity does not match its key")
            encoded = _canonical_model(project)
            size = len(encoded.encode("ascii"))
            if size > _MAX_PROJECT_BYTES:
                raise FixturePreparationInvalidInput("Project history revision exceeds byte bounds")
            total_bytes += size
            projects.append(project)
            canonical_projects.append(encoded)
        snapshot = _read_source_model(
            getattr(self._configuration, "get_snapshot", None),
            (spec.project.project_id, spec.snapshot.snapshot_id),
            ConfigurationSnapshot,
            "selected configuration snapshot",
        )
        if projects[-1] != spec.project or snapshot != spec.snapshot:
            raise FixturePreparationConflict(
                "selected configuration does not match the fixture spec"
            )
        snapshot_json = _canonical_model(snapshot)
        total_bytes += len(snapshot_json.encode("ascii"))
        if total_bytes > _MAX_HISTORY_BYTES:
            raise FixturePreparationInvalidInput("configuration history exceeds total byte bounds")
        history_json = _canonical_json([json.loads(item) for item in canonical_projects])
        history_sha256 = hashlib.sha256(history_json.encode("ascii")).hexdigest()
        return tuple(projects), snapshot, tuple(canonical_projects), history_sha256

    def _prepare_task_directory(self, mapping_key: str) -> Path:
        self._ensure_root()
        parent = self._root / _ROOT_PARENT
        self._parent_identity = _mkdir_or_validate(parent, self._parent_identity, root=False)
        directory = parent / mapping_key
        _mkdir_or_validate(directory, self._task_identities.get(mapping_key), root=False)
        self._task_identities.setdefault(mapping_key, _identity(directory))
        self._ensure_directory_chain(mapping_key, directory)
        return directory

    def _ensure_directory_chain(self, mapping_key: str, directory: Path) -> None:
        self._ensure_root()
        parent = self._root / _ROOT_PARENT
        parent_identity = _validate_directory(parent)
        task_identity = _validate_directory(directory)
        if self._parent_identity != parent_identity:
            raise FixturePreparationPathError("Task-root parent identity changed")
        if self._task_identities.get(mapping_key) != task_identity:
            raise FixturePreparationPathError("Task-root identity changed")

    def _ensure_root(self) -> None:
        identity = _validate_directory(self._root, root=True)
        if identity != self._root_identity:
            raise FixturePreparationPathError("state_root identity changed")

    def _list_task_entries(self, directory: Path) -> set[str]:
        try:
            with os.scandir(directory) as entries:
                selected = list(itertools.islice(entries, _MAX_DIRECTORY_ENTRIES + 1))
        except OSError as error:
            _raise_io(error, "Task-root entries cannot be inspected")
        if len(selected) > _MAX_DIRECTORY_ENTRIES:
            raise FixturePreparationConflict("Task root has too many entries")
        names = {entry.name for entry in selected}
        if len(names) != len(selected) or not names.issubset(_ALLOWED_NAMES):
            raise FixturePreparationConflict("Task root contains unexpected entries")
        return names

    def _validate_entries(self, directory: Path, mapping_key: str, names: set[str]) -> None:
        self._ensure_directory_chain(mapping_key, directory)
        final_path = directory / _MANIFEST_NAME
        pending_path = directory / _PENDING_NAME
        final_identity = _identity(final_path) if _exists(final_path) else None
        pending_identity = _identity(pending_path) if _exists(pending_path) else None
        for name in names:
            path = directory / name
            links = 1
            if name in (_MANIFEST_NAME, _PENDING_NAME):
                links = (
                    2 if final_identity is not None and final_identity == pending_identity else 1
                )
            identity = _validate_regular_file(path, links=links, label="Task-root entry")
            if name == _MANIFEST_NAME:
                prior = self._manifest_identities.get(mapping_key)
                if prior is not None and prior != identity:
                    raise FixturePreparationPathError("binding identity changed")
                self._manifest_identities.setdefault(mapping_key, identity)
            if name == _CONFIG_NAME:
                prior = self._configuration_identities.get(mapping_key)
                if prior is not None and prior != identity:
                    raise FixturePreparationPathError("configuration file identity changed")
                self._configuration_identities.setdefault(mapping_key, identity)
            if name in _LOCK_NAMES:
                prior = self._lock_identities.get(f"{mapping_key}:{name}")
                if prior is not None and prior != identity:
                    raise FixturePreparationPathError("lock file identity changed")
                self._lock_identities.setdefault(f"{mapping_key}:{name}", identity)
        if final_identity is not None and pending_identity is not None:
            if final_identity != pending_identity:
                raise FixturePreparationConflict(
                    "binding pending entry is unrelated to final binding"
                )

    def _prevalidate_lock_files(self, directory: Path, mapping_key: str) -> None:
        for name in (_OWNER_LOCK_NAME, _RUNNER_LOCK_NAME):
            path = directory / name
            identity = _validate_optional_regular_file(path, links=1, label="Task lock")
            prior = self._lock_identities.get(f"{mapping_key}:{name}")
            if prior is not None and identity is None:
                raise FixturePreparationPathError("pinned Task lock disappeared")
            if prior is not None and identity != prior:
                raise FixturePreparationPathError("pinned Task lock identity changed")

    def _validate_owner_lock(
        self, directory: Path, lease: LocalOwnerLock, mapping_key: str
    ) -> None:
        try:
            lease.validate()
            held = getattr(lease, "_lock_identity")
        except LocalOwnerLockContended as error:
            raise FixturePreparationBusy("Task preparation lock is no longer exclusive") from error
        except LocalOwnerPathError as error:
            raise FixturePreparationPathError("Task owner lock identity changed") from error
        except LocalOwnerUnavailable as error:
            raise StorageUnavailable("Task owner lock validation failed") from error
        named = _validate_regular_file(
            directory / _OWNER_LOCK_NAME, links=1, label="Task owner lock"
        )
        if named != held:
            raise FixturePreparationPathError("Task owner lock identity changed")
        prior = self._lock_identities.get(f"{mapping_key}:{_OWNER_LOCK_NAME}")
        if prior is not None and prior != named:
            raise FixturePreparationPathError("Task owner lock identity changed")
        self._lock_identities[f"{mapping_key}:{_OWNER_LOCK_NAME}"] = named

    def _record_runner_lock(self, directory: Path, mapping_key: str) -> None:
        identity = _validate_regular_file(
            directory / _RUNNER_LOCK_NAME, links=1, label="fixture Task runner lock"
        )
        prior = self._lock_identities.get(f"{mapping_key}:{_RUNNER_LOCK_NAME}")
        if prior is not None and prior != identity:
            raise FixturePreparationPathError("fixture Task runner lock identity changed")
        self._lock_identities[f"{mapping_key}:{_RUNNER_LOCK_NAME}"] = identity

    def _validate_working_paths(
        self,
        directory: Path,
        mapping_key: str,
        lease: LocalOwnerLock,
        manifest: bytes | None = None,
    ) -> None:
        self._ensure_directory_chain(mapping_key, directory)
        self._validate_owner_lock(directory, lease, mapping_key)
        runner = self._lock_identities.get(f"{mapping_key}:{_RUNNER_LOCK_NAME}")
        if (
            runner is not None
            and _validate_regular_file(
                directory / _RUNNER_LOCK_NAME, links=1, label="fixture Task runner lock"
            )
            != runner
        ):
            raise FixturePreparationPathError("fixture Task runner lock identity changed")
        self._validate_manifest(directory, mapping_key, manifest)
        config_identity = self._configuration_identities.get(mapping_key)
        config_path = directory / _CONFIG_NAME
        if config_identity is not None:
            if (
                _validate_regular_file(config_path, links=1, label="configuration file")
                != config_identity
            ):
                raise FixturePreparationPathError("configuration file identity changed")

    def _validate_manifest(self, directory: Path, mapping_key: str, expected: bytes | None) -> None:
        path = directory / _MANIFEST_NAME
        identity = self._manifest_identities.get(mapping_key)
        if expected is None and identity is None and not _exists(path):
            return
        pending = directory / _PENDING_NAME
        pending_identity = _identity(pending) if _exists(pending) else None
        expected_identity = identity or _identity(path)
        links = 2 if pending_identity == expected_identity else 1
        current = _validate_regular_file(path, links=links, label="preparation binding")
        if identity is not None and identity != current:
            raise FixturePreparationPathError("preparation binding identity changed")
        if (
            expected is not None
            and _read_bounded(path, _MAX_MANIFEST_BYTES, links=links) != expected
        ):
            raise FixturePreparationConflict("preparation binding content changed")

    def _project_binding(
        self, directory: Path, mapping_key: str, expected: bytes, names: set[str]
    ) -> None:
        final = directory / _MANIFEST_NAME
        pending = directory / _PENDING_NAME
        execution_or_config = _has_state_files(names)
        if _exists(final):
            final_identity = _identity(final)
            pending_identity = _identity(pending) if _exists(pending) else None
            links = 2 if pending_identity == final_identity else 1
            if _read_bounded(final, _MAX_MANIFEST_BYTES, links=links) != expected:
                raise FixturePreparationConflict(
                    "preparation binding does not match retained input"
                )
            self._manifest_identities[mapping_key] = final_identity
            self._manifest_contents[mapping_key] = expected
            if _exists(pending):
                if _identity(pending) != final_identity:
                    raise FixturePreparationConflict(
                        "leftover pending binding is not the final inode"
                    )
                self._unlink_owned(pending, final_identity)
                _fsync_directory(directory)
                self._manifest_identities[mapping_key] = _validate_regular_file(
                    final, links=1, label="preparation binding"
                )
            return
        if execution_or_config:
            raise FixturePreparationConflict(
                "state files exist without a final preparation binding"
            )
        self._publish_manifest(directory, mapping_key, expected)

    def _publish_manifest(self, directory: Path, mapping_key: str, expected: bytes) -> None:
        if len(expected) > _MAX_MANIFEST_BYTES:
            raise FixturePreparationInvalidInput("preparation binding exceeds byte bounds")
        pending = directory / _PENDING_NAME
        expected_identity = _validate_optional_regular_file(
            pending, links=1, label="pending preparation binding"
        )
        if expected_identity is None:
            _write_new_file(pending, expected, label="pending preparation binding")
            expected_identity = _identity(pending)
        else:
            current = _read_bounded(pending, len(expected))
            if len(current) > len(expected) or not expected.startswith(current):
                raise FixturePreparationConflict("pending binding is not an expected prefix")
            fd = _open_checked(pending, os.O_WRONLY | os.O_APPEND, expected_identity)
            try:
                _write_all(fd, expected[len(current) :])
                try:
                    os.fsync(fd)
                except OSError as error:
                    _raise_io(error, "pending binding synchronization failed")
            except BaseException:
                _close_fd(fd, "pending binding descriptor could not be closed", suppress=True)
                raise
            else:
                _close_fd(fd, "pending binding descriptor could not be closed")
        if _identity(pending) != expected_identity:
            raise FixturePreparationPathError("pending binding identity changed")
        if _read_bounded(pending, _MAX_MANIFEST_BYTES) != expected:
            raise FixturePreparationConflict("pending binding did not reach the expected bytes")
        final = directory / _MANIFEST_NAME
        try:
            os.link(pending, final, follow_symlinks=False)
        except FileExistsError:
            if _read_bounded(final, _MAX_MANIFEST_BYTES, links=2) != expected:
                raise FixturePreparationConflict("preparation binding already conflicts")
            if _identity(final) != expected_identity:
                raise FixturePreparationConflict("existing final binding is a different inode")
        except OSError as error:
            _raise_io(error, "preparation binding could not be published")
        _fsync_directory(directory)
        final_identity = _validate_regular_file(final, links=2, label="preparation binding")
        if (
            final_identity != expected_identity
            or _read_bounded(final, _MAX_MANIFEST_BYTES, links=2) != expected
        ):
            raise FixturePreparationPathError("published binding identity or bytes changed")
        self._manifest_identities[mapping_key] = final_identity
        self._manifest_contents[mapping_key] = expected
        self._unlink_owned(pending, final_identity)
        _fsync_directory(directory)
        self._manifest_identities[mapping_key] = _validate_regular_file(
            final, links=1, label="preparation binding"
        )

    def _unlink_owned(self, path: Path, identity: tuple[int, int]) -> None:
        if _validate_regular_file(path, links=2, label="pending preparation binding") != identity:
            raise FixturePreparationPathError("pending binding identity changed before unlink")
        try:
            path.unlink()
        except OSError as error:
            _raise_io(error, "owned pending binding could not be removed")

    def _open_configuration(
        self,
        directory: Path,
        mapping_key: str,
        names: set[str],
        lease: LocalOwnerLock,
        manifest: bytes,
    ) -> SQLiteConfigurationStore:
        path = directory / _CONFIG_NAME
        identity = _validate_optional_regular_file(path, links=1, label="configuration file")
        if identity is None:
            if mapping_key in self._configuration_identities:
                raise FixturePreparationPathError("pinned configuration file disappeared")
            if _has_execution_files(names):
                raise FixturePreparationConflict(
                    "execution-bearing files require an existing complete configuration"
                )
            _write_new_file(path, b"", label="configuration file")
            identity = _validate_regular_file(path, links=1, label="configuration file")
        elif _has_execution_files(names) and not _has_supported_configuration_header(
            path, identity
        ):
            raise FixturePreparationConflict(
                "execution-bearing files require an initialized configuration"
            )
        prior = self._configuration_identities.get(mapping_key)
        if prior is not None and prior != identity:
            raise FixturePreparationPathError("configuration file identity changed")
        self._configuration_identities[mapping_key] = identity
        self._ensure_prepared_file_boundaries(
            directory, mapping_key, path, identity, lease, manifest
        )
        try:
            store = SQLiteConfigurationStore(path, timeout=_BUSY_TIMEOUT)
        except StorageError:
            raise
        except OSError as error:
            _raise_io(error, "configuration store is unavailable")
        actual = _validate_regular_file(path, links=1, label="configuration file")
        if actual != identity:
            raise FixturePreparationPathError("configuration file identity changed")
        return store

    def _ensure_prepared_file_boundaries(
        self,
        directory: Path,
        mapping_key: str,
        config_path: Path,
        config_identity: tuple[int, int],
        lease: LocalOwnerLock | None = None,
        manifest: bytes | None = None,
    ) -> None:
        self._ensure_root()
        self._ensure_directory_chain(mapping_key, directory)
        if (
            _validate_regular_file(config_path, links=1, label="configuration file")
            != config_identity
        ):
            raise FixturePreparationPathError("configuration file identity changed")
        if lease is not None:
            self._validate_working_paths(directory, mapping_key, lease, manifest)

    def _preflight_target(
        self,
        configuration: SQLiteConfigurationStore,
        directory: Path,
        mapping_key: str,
        projects: tuple[ProjectDefinition, ...],
        snapshot: ConfigurationSnapshot,
        revision: int,
        lease: LocalOwnerLock,
        manifest: bytes,
    ) -> tuple[bool, tuple[ProjectDefinition, ...], bool]:
        path = directory / _CONFIG_NAME
        identity = self._configuration_identities[mapping_key]
        self._ensure_prepared_file_boundaries(
            directory, mapping_key, path, identity, lease, manifest
        )
        try:
            head = configuration.get_latest_project(snapshot.project.project_id)
        except StorageError:
            raise
        head_revision = None if head is None else head.config_revision
        if head_revision is not None and head_revision > revision:
            raise FixturePreparationConflict("target Project head is above selected revision")
        complete = head_revision == revision
        missing_projects: list[ProjectDefinition] = []
        for item in projects:
            self._ensure_prepared_file_boundaries(
                directory, mapping_key, path, identity, lease, manifest
            )
            try:
                existing = configuration.get_project_revision(item.project_id, item.config_revision)
            except StorageError:
                raise
            if item.config_revision <= (head_revision or 0):
                if existing != item:
                    raise FixturePreparationConflict("target Project prefix conflicts with source")
            elif existing is not None:
                raise FixturePreparationConflict("target has a Project above its recorded head")
            else:
                missing_projects.append(item)
        self._ensure_prepared_file_boundaries(
            directory, mapping_key, path, identity, lease, manifest
        )
        try:
            target_snapshot = configuration.get_snapshot(
                snapshot.project.project_id, snapshot.snapshot_id
            )
        except StorageError:
            raise
        if target_snapshot is not None and target_snapshot != snapshot:
            raise FixturePreparationConflict("target snapshot conflicts with source")
        snapshot_missing = target_snapshot is None
        if snapshot_missing:
            complete = False
        return complete, tuple(missing_projects), snapshot_missing

    def _write_configuration(
        self,
        configuration: SQLiteConfigurationStore,
        directory: Path,
        mapping_key: str,
        projects: tuple[ProjectDefinition, ...],
        snapshot: ConfigurationSnapshot,
        revision: int,
        lease: LocalOwnerLock,
        manifest: bytes,
    ) -> None:
        path = directory / _CONFIG_NAME
        identity = self._configuration_identities[mapping_key]
        complete, missing_projects, snapshot_missing = self._preflight_target(
            configuration,
            directory,
            mapping_key,
            projects,
            snapshot,
            projects[-1].config_revision,
            lease,
            manifest,
        )
        if complete:
            return
        try:
            head = configuration.get_latest_project(snapshot.project.project_id)
        except StorageError:
            raise
        previous = None if head is None else head.config_revision
        for project in missing_projects:
            self._ensure_prepared_file_boundaries(
                directory, mapping_key, path, identity, lease, manifest
            )
            try:
                configuration.save_project_revision(project, previous)
            except StorageError:
                raise
            previous = project.config_revision
        self._ensure_prepared_file_boundaries(
            directory, mapping_key, path, identity, lease, manifest
        )
        if snapshot_missing:
            try:
                configuration.save_snapshot(snapshot)
            except StorageError:
                raise

    def _verify_complete(
        self,
        configuration: SQLiteConfigurationStore,
        directory: Path,
        mapping_key: str,
        projects: tuple[ProjectDefinition, ...],
        snapshot: ConfigurationSnapshot,
        revision: int,
        lease: LocalOwnerLock,
        manifest: bytes,
    ) -> None:
        complete, _, _ = self._preflight_target(
            configuration, directory, mapping_key, projects, snapshot, revision, lease, manifest
        )
        if not complete:
            raise FixturePreparationConflict("target configuration is incomplete after writes")

    def _validate_handle(self, lease: LocalOwnerLock, directory: Path) -> None:
        mapping_key = directory.name
        try:
            lease.validate()
        except LocalOwnerLockContended as error:
            raise FixturePreparationBusy("Task preparation lease is not exclusive") from error
        except LocalOwnerPathError as error:
            raise FixturePreparationPathError("Task preparation lease path changed") from error
        except LocalOwnerUnavailable as error:
            raise StorageUnavailable("Task preparation lease validation failed") from error
        self._ensure_directory_chain(mapping_key, directory)
        self._validate_working_paths(directory, mapping_key, lease)
        expected = self._manifest_expected_by_identity(directory, mapping_key)
        if expected is None:
            raise FixturePreparationConflict("preparation binding is missing")
        self._validate_manifest(directory, mapping_key, expected)
        config_identity = self._configuration_identities.get(mapping_key)
        if (
            config_identity is None
            or _validate_regular_file(directory / _CONFIG_NAME, links=1, label="configuration file")
            != config_identity
        ):
            raise FixturePreparationPathError("configuration file identity changed")

    def _manifest_expected_by_identity(self, directory: Path, mapping_key: str) -> bytes | None:
        identity = self._manifest_identities.get(mapping_key)
        if identity is None:
            return None
        path = directory / _MANIFEST_NAME
        if _validate_regular_file(path, links=1, label="preparation binding") != identity:
            raise FixturePreparationPathError("preparation binding identity changed")
        return self._manifest_contents.get(mapping_key)


def _validate_id(value: object) -> str:
    try:
        return _ID.validate_python(value, strict=True)
    except (ValidationError, TypeError) as error:
        raise FixturePreparationInvalidInput("submission_id is invalid") from error


def _validate_directory(path: Path, *, root: bool = False) -> tuple[int, int]:
    try:
        if root and (not path.is_absolute() or path.resolve(strict=True) != path):
            raise FixturePreparationPathError("state_root must be canonical and absolute")
        info = path.lstat()
        if path.resolve(strict=True) != path:
            raise FixturePreparationPathError("directory path is not canonical")
    except FixturePreparationPathError:
        raise
    except (OSError, RuntimeError) as error:
        raise FixturePreparationPathError("directory is unavailable") from error
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise FixturePreparationPathError("path must be a non-symlink directory")
    if info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise FixturePreparationPathError("directory ownership or mode is unsafe")
    return (info.st_dev, info.st_ino)


def _identity(path: Path) -> tuple[int, int]:
    try:
        info = path.stat(follow_symlinks=False)
    except OSError as error:
        raise FixturePreparationPathError("path identity is unavailable") from error
    return (info.st_dev, info.st_ino)


def _has_supported_configuration_header(path: Path, identity: tuple[int, int]) -> bool:
    fd = _open_checked(path, os.O_RDONLY, identity)
    try:
        header = bytearray()
        while len(header) < 100:
            try:
                chunk = os.read(fd, 100 - len(header))
            except OSError as error:
                _raise_io(error, "configuration header could not be read")
            if not chunk:
                supported = False
                break
            header.extend(chunk)
        else:
            supported = (
                header[:16] == b"SQLite format 3\x00"
                and int.from_bytes(header[60:64], "big") == _FORMAT_VERSION
                and int.from_bytes(header[68:72], "big") == _FORMAT_APPLICATION_ID
            )
    except BaseException:
        _close_fd(fd, "configuration header descriptor could not be closed", suppress=True)
        raise
    else:
        _close_fd(fd, "configuration header descriptor could not be closed")
        return supported


def _validate_regular_file(path: Path, *, links: int, label: str) -> tuple[int, int]:
    try:
        info = path.lstat()
    except OSError as error:
        _raise_io(error, f"{label} is unavailable")
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise FixturePreparationPathError(f"{label} is not a regular file")
    if info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise FixturePreparationPathError(f"{label} ownership or mode is unsafe")
    if info.st_nlink != links:
        raise FixturePreparationPathError(f"{label} link count is unsafe")
    return (info.st_dev, info.st_ino)


def _validate_optional_regular_file(
    path: Path, *, links: int, label: str
) -> tuple[int, int] | None:
    try:
        path.lstat()
    except FileNotFoundError:
        return None
    except OSError as error:
        _raise_io(error, f"{label} is unavailable")
    return _validate_regular_file(path, links=links, label=label)


def _mkdir_or_validate(
    path: Path, expected: tuple[int, int] | None, *, root: bool
) -> tuple[int, int]:
    if expected is not None:
        identity = _validate_directory(path, root=root)
        if identity != expected:
            raise FixturePreparationPathError("Task directory identity changed")
        return identity
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        pass
    except OSError as error:
        _raise_io(error, "Task root directory could not be created")
    identity = _validate_directory(path, root=root)
    if expected is not None and identity != expected:
        raise FixturePreparationPathError("Task directory identity changed")
    return identity


def _canonical_json(value: object) -> str:
    return json.dumps(
        value, ensure_ascii=True, allow_nan=False, separators=(",", ":"), sort_keys=True
    )


def _canonical_model(model: ProjectDefinition | ConfigurationSnapshot) -> str:
    return _canonical_json(model.model_dump(mode="json", warnings=False))


def _mapping_key(runtime_id: str, project_id: str, task_id: str) -> str:
    return hashlib.sha256(
        _canonical_json(
            {
                "mapping_version": 1,
                "runtime_id": runtime_id,
                "project_id": project_id,
                "task_id": task_id,
            }
        ).encode("ascii")
    ).hexdigest()


def _manifest_bytes(
    stored: StoredFixtureSubmission, spec: FixtureTaskSpec, history_sha256: str
) -> bytes:
    return _canonical_json(
        {
            "format_id": "agent-harness-fixture-preparation",
            "format_version": 1,
            "runtime_id": stored.receipt.runtime_id,
            "submission_id": stored.receipt.submission_id,
            "scope": stored.receipt.scope.model_dump(mode="json", warnings=False),
            "request_sha256": stored.request.request_sha256,
            "spec_sha256": spec.digest,
            "project_revision": spec.project.config_revision,
            "snapshot_id": spec.snapshot.snapshot_id,
            "history_sha256": history_sha256,
        }
    ).encode("ascii")


def _future_timestamps_valid(
    request: FixtureSubmissionRequest, spec: FixtureTaskSpec, observed_at: datetime
) -> None:
    if _future_timestamps(request, spec, observed_at):
        raise FixturePreparationInvalidInput("submission timestamps are in the future")


def _validate_directory_exists(path: Path) -> tuple[int, int]:
    return _validate_directory(path)


def _read_bounded(path: Path, limit: int, *, links: int = 1) -> bytes:
    identity = _validate_regular_file(path, links=links, label="bounded file")
    fd = _open_checked(path, os.O_RDONLY, identity)
    try:
        chunks: list[bytes] = []
        total = 0
        while total <= limit:
            chunk = os.read(fd, min(4096, limit + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        if total > limit:
            raise FixturePreparationConflict("bounded file exceeds its byte limit")
        result = b"".join(chunks)
    except OSError as error:
        _close_fd(fd, "bounded file descriptor could not be closed", suppress=True)
        _raise_io(error, "bounded file could not be read")
    except BaseException:
        _close_fd(fd, "bounded file descriptor could not be closed", suppress=True)
        raise
    else:
        _close_fd(fd, "bounded file descriptor could not be closed")
        return result


def _open_checked(path: Path, flags: int, identity: tuple[int, int]) -> int:
    try:
        fd = os.open(path, flags | os.O_CLOEXEC | os.O_NOFOLLOW)
    except OSError as error:
        _raise_io(error, "bounded file could not be opened")
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o022
            or (info.st_dev, info.st_ino) != identity
        ):
            raise FixturePreparationPathError("opened file identity or metadata changed")
        if _identity(path) != identity:
            raise FixturePreparationPathError("named file identity changed")
        return fd
    except OSError as error:
        _close_fd(fd, "bounded file descriptor could not be closed", suppress=True)
        _raise_io(error, "bounded file metadata could not be checked")
    except BaseException:
        _close_fd(fd, "bounded file descriptor could not be closed", suppress=True)
        raise


def _write_new_file(path: Path, content: bytes, *, label: str) -> tuple[int, int]:
    flags = os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW
    try:
        fd = os.open(path, flags, 0o600)
    except FileExistsError:
        raise FixturePreparationConflict(f"{label} appeared during creation")
    except OSError as error:
        _raise_io(error, f"{label} could not be created")
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise FixturePreparationPathError(f"{label} metadata is unsafe")
        _write_all(fd, content)
        os.fsync(fd)
        identity = (info.st_dev, info.st_ino)
    except OSError as error:
        _close_fd(fd, f"{label} descriptor could not be closed", suppress=True)
        _raise_io(error, f"{label} could not be written")
    except BaseException:
        _close_fd(fd, f"{label} descriptor could not be closed", suppress=True)
        raise
    else:
        _close_fd(fd, f"{label} descriptor could not be closed")
    if _identity(path) != identity:
        raise FixturePreparationPathError(f"{label} identity changed after creation")
    return identity


def _write_all(fd: int, content: bytes) -> None:
    view = memoryview(content)
    offset = 0
    while offset < len(view):
        try:
            written = os.write(fd, view[offset:])
        except OSError as error:
            _raise_io(error, "bounded file write failed")
        if written <= 0:
            raise StorageUnavailable("bounded file write made no progress")
        offset += written


def _fsync_directory(directory: Path) -> None:
    try:
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW)
    except OSError as error:
        _raise_io(error, "directory could not be opened for synchronization")
    try:
        os.fsync(fd)
    except OSError as error:
        _close_fd(fd, "directory descriptor could not be closed", suppress=True)
        _raise_io(error, "directory synchronization failed")
    except BaseException:
        _close_fd(fd, "directory descriptor could not be closed", suppress=True)
        raise
    else:
        _close_fd(fd, "directory descriptor could not be closed")


def _close_fd(fd: int, message: str, *, suppress: bool = False) -> None:
    try:
        os.close(fd)
    except OSError as error:
        if suppress:
            return
        _raise_io(error, message)


def _raise_io(error: OSError, message: str) -> NoReturn:
    if error.errno in (
        errno.ENOENT,
        errno.ENOTDIR,
        errno.ELOOP,
        errno.EISDIR,
        errno.EACCES,
        errno.EPERM,
    ):
        raise FixturePreparationPathError(message) from error
    raise StorageUnavailable(message) from error


def _exists(path: Path) -> bool:
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False
    except OSError as error:
        _raise_io(error, "path cannot be inspected")


def _has_execution_files(names: set[str]) -> bool:
    return any(
        name == database or name.startswith(f"{database}-")
        for name in names
        for database in _EXECUTION_DATABASES
    )


def _has_state_files(names: set[str]) -> bool:
    return any(
        name == _CONFIG_NAME or name.startswith(f"{_CONFIG_NAME}-") for name in names
    ) or _has_execution_files(names)


__all__ = [
    "FixturePreparationBusy",
    "FixturePreparationConflict",
    "FixturePreparationError",
    "FixturePreparationInvalidInput",
    "FixturePreparationMissing",
    "FixturePreparationPathError",
    "FixturePreparationResult",
    "FixtureTaskPreparer",
    "PreparedFixtureTask",
]
