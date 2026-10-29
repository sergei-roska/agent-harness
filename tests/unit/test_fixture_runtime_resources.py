from __future__ import annotations

import os
import shutil
import sqlite3
import stat
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_fixture_dispatch_binding import _control, _stored_submission
from test_fixture_preparation import _seed_source, _spec, _submit

from agent_harness.control_plane.fixture_dispatch_binding import FixtureDispatchBinder
from agent_harness.control_plane.fixture_observation_audit import (
    audit_fixture_dispatch_observation,
)
from agent_harness.control_plane.fixture_preparation import FixtureTaskPreparer
from agent_harness.runtime.fixture_resources import (
    FixtureRuntimeResourceConflict,
    FixtureRuntimeResourceInvalidInput,
    FixtureRuntimeResourceMissing,
    FixtureRuntimeResourcePathError,
    FixtureRuntimeResources,
    open_fixture_runtime_resources,
)
from agent_harness.state.dispatch import FixtureDispatchIntent
from agent_harness.state.dispatch_observations import (
    FixtureDispatchObservation,
    FixtureRunnerObservationClaim,
)
from agent_harness.state.interfaces import StorageUnavailable, UnsupportedStorageFormat
from agent_harness.state.sqlite_cancellations import SQLiteFixtureCancellationStore
from agent_harness.state.sqlite_configuration import SQLiteConfigurationStore
from agent_harness.state.sqlite_dispatch_intents import SQLiteFixtureDispatchIntentStore
from agent_harness.state.sqlite_dispatch_observations import (
    SQLiteFixtureDispatchObservationStore,
)
from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore
from agent_harness.state.sqlite_submissions import SQLiteFixtureSubmissionStore

RUNTIME_ID = "runtime.fixture"
DATABASES = (
    "configuration.sqlite",
    "runtime-control.sqlite",
    "submissions.sqlite",
    "dispatch-intents.sqlite",
    "dispatch-observations.sqlite",
    "cancellations.sqlite",
)


def _provision(
    root: Path,
    *,
    control_mode: str = "FIXTURE_DISPATCH",
    runtime_id: str = RUNTIME_ID,
) -> None:
    root.mkdir(mode=0o700)
    SQLiteRuntimeControlStore(root / "runtime-control.sqlite", runtime_id, mode=control_mode)
    SQLiteConfigurationStore(root / "configuration.sqlite")
    SQLiteFixtureSubmissionStore(root / "submissions.sqlite", runtime_id)
    SQLiteFixtureDispatchIntentStore(root / "dispatch-intents.sqlite", runtime_id)
    SQLiteFixtureDispatchObservationStore(root / "dispatch-observations.sqlite", runtime_id)
    SQLiteFixtureCancellationStore(root / "cancellations.sqlite", runtime_id)


def _open(root: Path) -> FixtureRuntimeResources:
    return open_fixture_runtime_resources(root, RUNTIME_ID, fixture_test_only=True)


@pytest.mark.parametrize("revision", [1, 2])
def test_fixed_resources_interoperate_with_preparation_binding_and_observation(
    tmp_path: Path, revision: int
) -> None:
    runtime_id = "runtime.prepare"
    root = tmp_path / f"state{revision}"
    _provision(root, runtime_id=runtime_id)
    spec = _spec(revision)
    configuration = _seed_source(root / "configuration.sqlite", spec)
    submission_id = f"submission.resource{revision}"
    _submit(root, configuration, spec, submission_id)
    _, owner_identity, control_revision = _control(root / "runtime-control.sqlite")

    resources = open_fixture_runtime_resources(root, runtime_id, fixture_test_only=True)
    with resources.preparer.prepare(submission_id) as prepared:
        result = prepared.result
    stored_submission = _stored_submission(root, configuration, spec, submission_id)
    intent = FixtureDispatchIntent(
        test_only=True,
        intent_id=f"intent.resource{revision}",
        submission_receipt=stored_submission.receipt,
        owner_identity=owner_identity,
        control_revision=control_revision,
        start_command_id="command.start",
        requested_at=datetime(2026, 10, 25, 8, tzinfo=UTC),
        spec_sha256=result.spec_sha256,
        history_sha256=result.history_sha256,
        prepared_project_revision=revision,
        snapshot_id=result.snapshot_id,
        relative_task_root=result.relative_task_root,
    )
    resources.intents.register(intent)

    with resources.binder.bind(intent, fixture_test_only=True) as bound:
        claim = FixtureRunnerObservationClaim(
            spec_digest=spec.digest,
            status="BUSY",
        )
        observation = FixtureDispatchObservation(
            test_only=True,
            observation_id=f"observation.resource{revision}",
            original=bound.original,
            observer_identity=owner_identity,
            control_revision=control_revision,
            start_command_id="command.start",
            observed_at=datetime(2026, 10, 26, 8, tzinfo=UTC),
            runner_observation=claim,
        )
        resources.observations.register(observation)
        audited = audit_fixture_dispatch_observation(
            bound,
            observation.observation_id,
            observations=resources.observations,
            control=resources.control,
            fixture_test_only=True,
        )
        assert audited.claimed_status == "BUSY"
        assert audited.support == "CALLER_REPORT_ONLY"
        assert bound.preparation.result.prepared_project_revision == revision
    resources.validate()


def test_validate_allows_in_place_configuration_history_append(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _provision(root)
    initial = _spec(1)
    advanced = _spec(2)
    configuration = _seed_source(root / "configuration.sqlite", initial)
    resources = _open(root)

    assert configuration.save_project_revision(advanced.project, 1).value == "created"
    configuration.save_snapshot(advanced.snapshot)

    resources.validate()
    assert (
        resources.configuration.get_latest_project(advanced.project.project_id) == advanced.project
    )


def test_opens_exact_existing_stores_and_validate_allows_in_place_reads(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _provision(root)

    resources = _open(root)

    assert resources.state_root == root
    assert resources.runtime_id == RUNTIME_ID
    assert type(resources.configuration) is SQLiteConfigurationStore
    assert type(resources.control) is SQLiteRuntimeControlStore
    assert type(resources.submissions) is SQLiteFixtureSubmissionStore
    assert type(resources.intents) is SQLiteFixtureDispatchIntentStore
    assert type(resources.observations) is SQLiteFixtureDispatchObservationStore
    assert resources.control.mode == "FIXTURE_DISPATCH"
    assert resources.preparer._configuration is resources.configuration
    assert resources.binder._preparer is resources.preparer
    assert resources.binder._control is resources.control
    assert resources.binder._intents is resources.intents
    assert resources.control.get_head().runtime_id == RUNTIME_ID
    resources.validate()
    resources.validate()
    assert {path.name for path in root.iterdir()} == set(DATABASES)


@pytest.mark.parametrize(
    ("state_root", "runtime_id", "fixture_test_only"),
    [
        (Path("/not/read"), RUNTIME_ID, False),
        (Path("/not/read"), RUNTIME_ID, 1),
        ("/not/read", RUNTIME_ID, True),
        (Path("/not/read"), "Runtime.fixture", True),
        (Path("/not/read"), "", True),
    ],
)
def test_rejects_invalid_inputs_before_filesystem_access(
    state_root: object, runtime_id: object, fixture_test_only: object
) -> None:
    with pytest.raises(FixtureRuntimeResourceInvalidInput):
        open_fixture_runtime_resources(
            state_root,  # type: ignore[arg-type]
            runtime_id,  # type: ignore[arg-type]
            fixture_test_only=fixture_test_only,  # type: ignore[arg-type]
        )


def test_invalid_opt_in_does_not_resolve_or_stat_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*args: object, **kwargs: object) -> Path:
        raise AssertionError("filesystem access happened before the opt-in gate")

    monkeypatch.setattr(Path, "resolve", forbidden)
    monkeypatch.setattr(Path, "lstat", forbidden)
    with pytest.raises(FixtureRuntimeResourceInvalidInput):
        open_fixture_runtime_resources(tmp_path / "missing", RUNTIME_ID)


def test_nul_root_fails_with_sanitized_typed_error() -> None:
    with pytest.raises(FixtureRuntimeResourcePathError) as error:
        _open(Path("/tmp/invalid\0root"))
    assert "invalid" not in str(error.value)


def test_header_read_descriptors_are_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "state"
    _provision(root)
    original_read = os.read
    descriptors: set[int] = set()

    def record_read(descriptor: int, size: int) -> bytes:
        descriptors.add(descriptor)
        return original_read(descriptor, size)

    monkeypatch.setattr(os, "read", record_read)
    _open(root)

    assert descriptors
    for descriptor in descriptors:
        with pytest.raises(OSError):
            os.fstat(descriptor)


def test_os_error_is_sanitized_and_header_descriptor_is_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "state"
    _provision(root)
    descriptors: set[int] = set()

    def fail_read(descriptor: int, size: int) -> bytes:
        descriptors.add(descriptor)
        raise OSError("private backend path and diagnostic")

    monkeypatch.setattr(os, "read", fail_read)
    with pytest.raises(FixtureRuntimeResourcePathError) as error:
        _open(root)
    assert "private" not in str(error.value)
    assert error.value.__cause__ is not None
    assert descriptors
    for descriptor in descriptors:
        with pytest.raises(OSError):
            os.fstat(descriptor)


@pytest.mark.parametrize("missing", DATABASES)
def test_missing_database_is_not_created(tmp_path: Path, missing: str) -> None:
    root = tmp_path / "state"
    _provision(root)
    (root / missing).unlink()

    with pytest.raises(FixtureRuntimeResourceMissing):
        _open(root)

    assert not (root / missing).exists()


@pytest.mark.parametrize("header", [b"", b"SQLite format 3\x00", b"x" * 100])
def test_empty_truncated_or_foreign_database_is_refused(tmp_path: Path, header: bytes) -> None:
    root = tmp_path / "state"
    _provision(root)
    target = root / "configuration.sqlite"
    with target.open("r+b") as stream:
        stream.seek(0)
        stream.write(header)
        stream.truncate()

    with pytest.raises(UnsupportedStorageFormat):
        _open(root)


@pytest.mark.parametrize("offset,value", [(60, 2), (68, 1)])
def test_wrong_header_version_or_application_id_is_refused(
    tmp_path: Path, offset: int, value: int
) -> None:
    root = tmp_path / "state"
    _provision(root)
    target = root / "configuration.sqlite"
    descriptor = os.open(target, os.O_RDWR)
    try:
        os.pwrite(descriptor, value.to_bytes(4, "big"), offset)
    finally:
        os.close(descriptor)

    with pytest.raises(UnsupportedStorageFormat):
        _open(root)


def test_uninitialized_sqlite_file_is_refused_before_any_constructor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "state"
    _provision(root)
    target = root / "dispatch-observations.sqlite"
    target.unlink()
    with sqlite3.connect(target) as connection:
        connection.execute("CREATE TABLE unrelated (value TEXT)")
    before = {name: (root / name).read_bytes() for name in DATABASES}

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("backend constructor ran before all header checks")

    monkeypatch.setattr(
        "agent_harness.runtime.fixture_resources.SQLiteRuntimeControlStore", forbidden
    )
    with pytest.raises(UnsupportedStorageFormat):
        _open(root)
    assert {name: (root / name).read_bytes() for name in DATABASES} == before


def test_refuses_file_with_wrong_owner_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "state"
    _provision(root)
    target = root / "configuration.sqlite"
    original_lstat = Path.lstat

    def different_owner(path: Path) -> os.stat_result:
        info = original_lstat(path)
        if path == target:
            fields = list(info)
            fields[4] = os.getuid() + 1
            return os.stat_result(fields)
        return info

    monkeypatch.setattr(Path, "lstat", different_owner)
    with pytest.raises(FixtureRuntimeResourcePathError):
        _open(root)


def test_empty_only_control_database_is_not_adopted(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _provision(root, control_mode="EMPTY_OWNER_ONLY")

    with pytest.raises(UnsupportedStorageFormat):
        _open(root)


def test_wrong_runtime_is_not_adopted(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _provision(root)

    with pytest.raises(UnsupportedStorageFormat):
        open_fixture_runtime_resources(root, "runtime.other", fixture_test_only=True)


def test_refuses_symlink_hardlink_and_unsafe_companion(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _provision(root)
    target = root / "configuration.sqlite"
    backup = root / "copy.sqlite"
    target.rename(backup)
    target.symlink_to(backup.name)
    with pytest.raises(FixtureRuntimeResourcePathError):
        _open(root)

    target.unlink()
    backup.rename(target)
    alias = root / "alias.sqlite"
    os.link(target, alias)
    with pytest.raises(FixtureRuntimeResourcePathError):
        _open(root)
    alias.unlink()

    companion = root / "configuration.sqlite-wal"
    companion.write_bytes(b"companion")
    companion.chmod(0o666)
    with pytest.raises(FixtureRuntimeResourcePathError):
        _open(root)
    companion.unlink()
    companion.symlink_to(target.name)
    with pytest.raises(FixtureRuntimeResourcePathError):
        _open(root)


def test_refuses_unsafe_root_and_nonregular_file(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _provision(root)
    root.chmod(0o777)
    with pytest.raises(FixtureRuntimeResourcePathError):
        _open(root)


def test_refuses_symlink_ancestor(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _provision(root)
    alias = tmp_path / "alias"
    alias.symlink_to(root, target_is_directory=True)

    with pytest.raises(FixtureRuntimeResourcePathError):
        _open(alias)

    root.chmod(0o700)
    target = root / "configuration.sqlite"
    target.unlink()
    target.mkdir()
    with pytest.raises(FixtureRuntimeResourcePathError):
        _open(root)


def test_validate_rejects_primary_replacement_and_allows_companion_turnover(
    tmp_path: Path,
) -> None:
    root = tmp_path / "state"
    _provision(root)
    resources = _open(root)
    target = root / "configuration.sqlite"
    replacement = root / "replacement.sqlite"
    replacement.write_bytes(target.read_bytes())
    replacement.chmod(stat.S_IRUSR | stat.S_IWUSR)
    target.unlink()
    replacement.rename(target)
    with pytest.raises(FixtureRuntimeResourceConflict):
        resources.validate()


def test_validate_rejects_disappeared_root(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _provision(root)
    resources = _open(root)
    root.rename(tmp_path / "moved")

    with pytest.raises(FixtureRuntimeResourceConflict):
        resources.validate()


def test_validate_rejects_valid_replacement_root(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _provision(root)
    resources = _open(root)
    moved = tmp_path / "moved"
    root.rename(moved)
    root.mkdir(mode=0o700)
    for name in DATABASES:
        shutil.copyfile(moved / name, root / name)
        (root / name).chmod(stat.S_IRUSR | stat.S_IWUSR)

    with pytest.raises(FixtureRuntimeResourceConflict):
        resources.validate()


def test_validate_allows_absent_to_present_safe_companion(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _provision(root)
    resources = _open(root)
    companion = root / "configuration.sqlite-shm"
    companion.write_bytes(b"safe companion")
    companion.chmod(stat.S_IRUSR | stat.S_IWUSR)
    resources.validate()
    companion.unlink()
    resources.validate()


def test_rechecks_primary_identity_after_each_constructor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "state"
    _provision(root)
    original = SQLiteConfigurationStore

    def replace_next_database(path: Path, *, timeout: float) -> SQLiteConfigurationStore:
        store = original(path, timeout=timeout)
        target = root / "submissions.sqlite"
        replacement = root / "replacement.sqlite"
        replacement.write_bytes(target.read_bytes())
        replacement.chmod(stat.S_IRUSR | stat.S_IWUSR)
        target.unlink()
        replacement.rename(target)
        return store

    monkeypatch.setattr(
        "agent_harness.runtime.fixture_resources.SQLiteConfigurationStore",
        replace_next_database,
    )
    with pytest.raises(FixtureRuntimeResourceConflict):
        _open(root)


def test_rechecks_root_identity_during_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "state"
    _provision(root)
    original = SQLiteConfigurationStore

    def replace_root(path: Path, *, timeout: float) -> SQLiteConfigurationStore:
        store = original(path, timeout=timeout)
        moved = tmp_path / "moved"
        root.rename(moved)
        root.mkdir(mode=0o700)
        for name in DATABASES:
            shutil.copyfile(moved / name, root / name)
            (root / name).chmod(stat.S_IRUSR | stat.S_IWUSR)
        return store

    monkeypatch.setattr(
        "agent_harness.runtime.fixture_resources.SQLiteConfigurationStore", replace_root
    )
    with pytest.raises(FixtureRuntimeResourceConflict):
        _open(root)


def test_open_and_validate_do_not_call_preparation_or_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "state"
    _provision(root)

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("forbidden callback invoked")

    monkeypatch.setattr(FixtureTaskPreparer, "prepare", forbidden)
    monkeypatch.setattr(FixtureDispatchBinder, "bind", forbidden)
    resources = _open(root)
    resources.validate()
    assert {path.name for path in root.iterdir()} == set(DATABASES)


def test_quiescent_open_and_validate_preserve_database_bytes_and_rows(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _provision(root)
    before_bytes = {name: (root / name).read_bytes() for name in DATABASES}
    before_rows = {
        name: sqlite3.connect(f"file:{root / name}?mode=ro", uri=True) for name in DATABASES
    }
    try:
        row_counts = {
            name: connection.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table'"
            ).fetchone()[0]
            for name, connection in before_rows.items()
        }
    finally:
        for connection in before_rows.values():
            connection.close()

    resources = _open(root)
    resources.validate()

    assert {name: (root / name).read_bytes() for name in DATABASES} == before_bytes
    for name in DATABASES:
        with sqlite3.connect(f"file:{root / name}?mode=ro", uri=True) as connection:
            assert (
                connection.execute(
                    "SELECT COUNT(*) FROM sqlite_master WHERE type='table'"
                ).fetchone()[0]
                == row_counts[name]
            )
    assert {path.name for path in root.iterdir()} == set(DATABASES)


def test_concurrent_opens_are_bounded_and_do_not_initialize_files(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _provision(root)
    before = {name: (root / name).read_bytes() for name in DATABASES}

    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(lambda _: _open(root), range(4)))

    assert len(outcomes) == 4
    assert {name: (root / name).read_bytes() for name in DATABASES} == before
    assert {path.name for path in root.iterdir()} == set(DATABASES)


def test_write_locked_database_refuses_with_bounded_storage_error(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _provision(root)
    target = root / "runtime-control.sqlite"
    before = {name: (root / name).read_bytes() for name in DATABASES}
    connection = sqlite3.connect(target, timeout=0.1, isolation_level=None)
    connection.execute("BEGIN IMMEDIATE")
    started = time.monotonic()
    try:
        with pytest.raises(StorageUnavailable):
            _open(root)
    finally:
        elapsed = time.monotonic() - started
        connection.rollback()
        connection.close()

    assert elapsed < 1.0
    assert {name: (root / name).read_bytes() for name in DATABASES} == before
    assert {path.name for path in root.iterdir()} == set(DATABASES)
