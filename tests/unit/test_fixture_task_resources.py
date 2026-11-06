from __future__ import annotations

import fcntl
import os
import shutil
import sqlite3
import stat
import time
import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fixture_task_specs import LedgerAdapter, run_spec
from test_fixture_dispatch_binding import _system
from test_fixture_observation_audit import _observation, _retained

from agent_harness.control_plane import fixture_preparation, fixture_submissions
from agent_harness.control_plane.fixture_dispatch_binding import FixtureDispatchBinder
from agent_harness.control_plane.fixture_observation_audit import (
    audit_fixture_dispatch_observation,
)
from agent_harness.control_plane.fixture_preparation import (
    FixturePreparationBusy,
    FixturePreparationError,
    FixturePreparationPathError,
    PreparedFixtureTask,
)
from agent_harness.core import offline_run
from agent_harness.core.offline_run import OfflineRunDriver
from agent_harness.runtime import fixture_task_resources as module
from agent_harness.runtime.fixture_task_resources import (
    FixtureTaskResourceConflict,
    FixtureTaskResourceError,
    FixtureTaskResourceInvalidInput,
    FixtureTaskResourceMissing,
    FixtureTaskResourcePathError,
    FixtureTaskResources,
    open_existing_fixture_task_resources,
)
from agent_harness.state.dispatch_observations import FixtureRunnerObservationClaim
from agent_harness.state.execution import ExecutionWriteRequest
from agent_harness.state.interfaces import (
    StorageError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)
from agent_harness.state.sqlite_configuration import SQLiteConfigurationStore
from agent_harness.state.sqlite_tasks import SQLiteTaskStore
from agent_harness.state.tasks import TaskKey

FILES = (
    "configuration.sqlite",
    "execution.sqlite",
    "invocations.sqlite",
    "artifacts.sqlite",
    "tasks.sqlite",
)
CONSTRUCTORS = (
    "SQLiteConfigurationStore",
    "SQLiteExecutionStore",
    "SQLiteProviderInvocationStore",
    "SQLiteArtifactContentStore",
    "SQLiteTaskStore",
)
CHECKPOINTS = ("graph.sqlite", "task_graph.sqlite")
TABLES = {
    "configuration.sqlite": "snapshots",
    "execution.sqlite": "run_heads",
    "invocations.sqlite": "invocations",
    "artifacts.sqlite": "artifact_contents",
    "tasks.sqlite": "task_heads",
}
ALLOWED_MESSAGES = frozenset(
    {
        "fixture_test_only must be True",
        "preparation handle is invalid",
        "preparation data is invalid",
        "preparation handle is closed",
        "supported local SQLite safety is unavailable",
        "Task root is missing",
        "Task root identity changed",
        "Task root cannot be checked safely",
        "Task root metadata is unsafe",
        "required Task database is missing",
        "Task database identity changed",
        "Task database cannot be checked safely",
        "Task database metadata is unsafe",
        "Task database cannot be read safely",
        "SQLite companion cannot be checked safely",
        "SQLite companion metadata is unsafe",
        "Task databases must have distinct identities",
    }
)
SUBMISSION_ID = "submission.bind1"


@dataclass
class Closed:
    """A really prepared, bound and runner-closed fixture Task."""

    binder: FixtureDispatchBinder
    intent: Any
    bound: Any
    prepared: PreparedFixtureTask
    adapter: LedgerAdapter
    returned: Any

    @property
    def root(self) -> Path:
        return self.prepared.state_directory

    def open(self) -> FixtureTaskResources:
        return open_existing_fixture_task_resources(self.prepared, fixture_test_only=True)


@contextmanager
def closed_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, revision: int = 1, run: bool = True
) -> Iterator[Closed]:
    binder, intent, _ = _system(tmp_path / "runtime", monkeypatch, revision=revision)
    with binder.bind(intent, fixture_test_only=True) as bound:
        prepared = bound.preparation
        adapter = LedgerAdapter()
        returned = run_spec(prepared.spec, prepared.state_directory, adapter) if run else None
        if returned is not None:
            assert returned.status == "CLOSED"
        yield Closed(binder, intent, bound, prepared, adapter, returned)


def sanitized(error: BaseException, tmp_path: Path) -> None:
    assert type(error).__module__ == module.__name__
    assert str(error) in ALLOWED_MESSAGES
    assert str(tmp_path) not in str(error)


def forbidden(*args: object, **kwargs: object) -> Any:
    raise AssertionError("forbidden call reached")


def forbid_constructors(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in CONSTRUCTORS:
        monkeypatch.setattr(module, name, forbidden)


def forbid_filesystem(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "lstat", forbidden)
    monkeypatch.setattr(Path, "resolve", forbidden)
    monkeypatch.setattr(os, "open", forbidden)
    forbid_constructors(monkeypatch)


def forbid_validate(task: Closed, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(task.prepared, "validate", forbidden)


def no_validate(task: Closed, monkeypatch: pytest.MonkeyPatch) -> None:
    """Let this handle's own checks run by silencing the earlier preparation validator."""
    monkeypatch.setattr(task.prepared, "validate", lambda: None)


def snapshot(root: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in sorted(root.iterdir()) if path.is_file()}


def names(root: Path) -> set[str]:
    return {entry.name for entry in root.iterdir()}


def replace_file(path: Path) -> None:
    """Replace a file by a same-content file with a different identity."""
    fresh = path.with_name(path.name + ".fresh")
    fresh.write_bytes(path.read_bytes())
    fresh.chmod(stat.S_IRUSR | stat.S_IWUSR)
    os.replace(fresh, path)


def copy_root(source: Path, target: Path) -> None:
    target.mkdir(mode=0o700)
    for name in FILES:
        shutil.copyfile(source / name, target / name)
        (target / name).chmod(stat.S_IRUSR | stat.S_IWUSR)


def foreign_owner(monkeypatch: pytest.MonkeyPatch, victim: Path) -> None:
    real_lstat = Path.lstat

    def lstat(self: Path) -> os.stat_result:
        info = real_lstat(self)
        if self == victim:
            fields = list(info)
            fields[4] = os.getuid() + 1
            return os.stat_result(fields)
        return info

    monkeypatch.setattr(Path, "lstat", lstat)


# --- real composition -------------------------------------------------------------------------


@pytest.mark.parametrize("revision", [1, 2])
def test_real_closed_task_audit_adds_no_graph_provider_or_record_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, revision: int
) -> None:
    with closed_task(tmp_path, monkeypatch, revision=revision) as task:
        spec = task.prepared.spec
        assert spec.project.config_revision == revision
        observation = _observation(
            task.bound,
            FixtureRunnerObservationClaim(
                spec_digest=spec.digest,
                status=task.returned.status,
                task_state=task.returned.task_state,
                task_storage_revision=task.returned.task_storage_revision,
                run_storage_revision=task.returned.run_storage_revision,
            ),
        )
        store, retained = _retained(tmp_path, task.intent.owner_identity.runtime_id, observation)
        before = snapshot(task.root)
        connected: list[str] = []
        flocked: list[int] = []
        real_connect = sqlite3.connect
        real_flock = fcntl.flock

        def record_connect(database: Any, *args: Any, **kwargs: Any) -> Any:
            connected.append(str(database))
            return real_connect(database, *args, **kwargs)

        def record_flock(descriptor: int, operation: int) -> None:
            flocked.append(descriptor)
            real_flock(descriptor, operation)

        with monkeypatch.context() as patch:
            patch.setattr(sqlite3, "connect", record_connect)
            patch.setattr(fcntl, "flock", record_flock)
            patch.setattr(OfflineRunDriver, "__init__", forbidden)
            patch.setattr(offline_run, "_root_lock", forbidden)
            patch.setattr(fixture_preparation, "_root_lock", forbidden)
            patch.setattr(fixture_preparation, "_utc_now", forbidden)
            patch.setattr(fixture_submissions, "_utc_now", forbidden)
            resources = task.open()
            resources.validate()
            result = audit_fixture_dispatch_observation(
                task.bound,
                retained.receipt.observation_id,
                observations=store,
                control=task.binder._control,
                tasks=resources.tasks,
                runs=resources.runs,
                invocations=resources.invocations,
                fixture_test_only=True,
            )
            resources.validate()
        assert result.support == "JOURNAL_CLOSURE"
        assert task.adapter.calls == 1
        assert snapshot(task.root) == before
        assert connected
        assert not any(name in path for path in connected for name in CHECKPOINTS)
        assert set(flocked) <= {task.prepared._lease._lock_fd}
        assert type(resources) is FixtureTaskResources
        assert resources.state_directory == task.root
        assert task.prepared.result.prepared_project_revision == revision
        key = TaskKey(project_id=spec.task.project_id, task_id=spec.task.task_id)
        stored = resources.tasks.get_task(key)
        assert stored is not None and stored.closure is not None


def test_format_table_matches_protocol_and_excludes_checkpoints() -> None:
    assert dict(module._FORMATS) == {
        "configuration.sqlite": (1095254867, 1),
        "execution.sqlite": (1096111173, 1),
        "invocations.sqlite": (1096111174, 1),
        "artifacts.sqlite": (1096111176, 1),
        "tasks.sqlite": (1096111177, 2),
    }
    assert tuple(module._FORMATS) == FILES
    assert module._TIMEOUT == 0.05


def test_stores_are_wired_in_dependency_order_with_bounded_timeouts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        resources = task.open()
        assert resources.runs._configuration_store is resources.configuration
        assert resources.invocations._execution_store is resources.runs
        assert resources.tasks._configuration_store is resources.configuration
        assert resources.tasks._execution_store is resources.runs
        assert resources.tasks._invocation_history is resources.invocations
        assert resources.tasks._content_store is resources.content
        for store in (
            resources.configuration,
            resources.runs,
            resources.invocations,
            resources.content,
            resources.tasks,
        ):
            assert store._timeout == 0.05


def test_repeated_opens_do_not_change_any_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        before = snapshot(task.root)
        for handle in [task.open() for _ in range(3)]:
            handle.validate()
        assert snapshot(task.root) == before


def test_error_family_and_exports() -> None:
    for error_type in (
        FixtureTaskResourceInvalidInput,
        FixtureTaskResourceMissing,
        FixtureTaskResourcePathError,
        FixtureTaskResourceConflict,
    ):
        assert issubclass(error_type, FixtureTaskResourceError)
        assert not issubclass(error_type, StorageError)
    assert set(module.__all__) == {
        "FixtureTaskResourceConflict",
        "FixtureTaskResourceError",
        "FixtureTaskResourceInvalidInput",
        "FixtureTaskResourceMissing",
        "FixtureTaskResourcePathError",
        "FixtureTaskResources",
        "open_existing_fixture_task_resources",
    }


# --- strict gates before IO -------------------------------------------------------------------


@pytest.mark.parametrize("flag", [False, 1, None, "yes", 1.0])
def test_flag_gate_precedes_everything(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flag: object
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        forbid_validate(task, monkeypatch)
        forbid_filesystem(monkeypatch)
        with pytest.raises(FixtureTaskResourceInvalidInput) as error:
            open_existing_fixture_task_resources(task.prepared, fixture_test_only=flag)  # type: ignore[arg-type]
        sanitized(error.value, tmp_path)
        with pytest.raises(FixtureTaskResourceInvalidInput):
            open_existing_fixture_task_resources(task.prepared)


def test_only_an_exact_prepared_handle_is_accepted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Impostor(PreparedFixtureTask):
        pass

    with closed_task(tmp_path, monkeypatch) as task:
        impostor = Impostor.__new__(Impostor)
        impostor.__dict__.update(task.prepared.__dict__)
        forbid_filesystem(monkeypatch)
        for value in (None, object(), SimpleNamespace(), impostor, task.root, "prepared"):
            with pytest.raises(FixtureTaskResourceInvalidInput) as error:
                open_existing_fixture_task_resources(value, fixture_test_only=True)  # type: ignore[arg-type]
            sanitized(error.value, tmp_path)


def test_platform_gate_precedes_preparation_validation_and_filesystem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        forbid_validate(task, monkeypatch)
        forbid_filesystem(monkeypatch)
        monkeypatch.setattr(module, "sys", SimpleNamespace(platform="darwin"))
        with pytest.raises(FixtureTaskResourceInvalidInput) as error:
            task.open()
        sanitized(error.value, tmp_path)


def test_missing_nofollow_support_is_refused_before_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        forbid_validate(task, monkeypatch)
        monkeypatch.delattr(os, "O_NOFOLLOW")
        with pytest.raises(FixtureTaskResourceInvalidInput):
            task.open()


@pytest.mark.parametrize(
    "case", ["digest", "revision", "snapshot", "scope", "history_syntax", "mapping", "status"]
)
def test_malformed_or_unpinned_result_is_refused_before_io(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        result = task.prepared.result
        scope = task.prepared.spec.scope.model_copy(update={"task_id": "task.other"})
        updates: dict[str, dict[str, Any]] = {
            "digest": {"spec_sha256": "0" * 64},
            "revision": {"prepared_project_revision": 2},
            "snapshot": {"snapshot_id": "snapshot.other"},
            "scope": {"receipt": result.receipt.model_copy(update={"scope": scope})},
            "history_syntax": {"history_sha256": "not-a-digest"},
            "mapping": {"relative_task_root": "tasks/elsewhere"},
            "status": {"status": "OTHER"},
        }
        task.prepared._result = result.model_copy(update=updates[case])
        forbid_validate(task, monkeypatch)
        forbid_filesystem(monkeypatch)
        with pytest.raises(FixtureTaskResourceInvalidInput) as error:
            task.open()
        sanitized(error.value, tmp_path)


@pytest.mark.parametrize(
    "update",
    [{"project": "invalid"}, {"test_only": False}, {"report_artifact_id": ""}, {"outputs": ()}],
)
def test_malformed_escaped_spec_is_refused_before_io(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, update: dict[str, Any]
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        task.prepared._spec = task.prepared.spec.model_copy(update=update)
        forbid_validate(task, monkeypatch)
        forbid_filesystem(monkeypatch)
        with pytest.raises(FixtureTaskResourceInvalidInput) as error:
            task.open()
        sanitized(error.value, tmp_path)


def test_spec_with_a_different_project_revision_is_refused_before_io(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch, revision=2) as task:
        other = task.prepared.spec.project.model_copy(update={"config_revision": 1})
        task.prepared._spec = task.prepared.spec.model_copy(update={"project": other})
        forbid_validate(task, monkeypatch)
        forbid_filesystem(monkeypatch)
        with pytest.raises(FixtureTaskResourceInvalidInput):
            task.open()


def test_model_revalidation_suppresses_serialization_warnings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        task.prepared._spec = task.prepared.spec.model_copy(update={"project": "invalid"})
        forbid_validate(task, monkeypatch)
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            with pytest.raises(FixtureTaskResourceInvalidInput):
                task.open()


def test_preparation_errors_propagate_unchanged_after_the_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        forbid_filesystem(monkeypatch)
        for error in (
            FixturePreparationPathError("root unsafe"),
            FixturePreparationBusy("lease lost"),
            StorageUnavailable("lease validation failed"),
        ):

            def refuse(error: Exception = error) -> None:
                raise error

            monkeypatch.setattr(task.prepared, "validate", refuse)
            with pytest.raises(type(error)) as caught:
                task.open()
            assert caught.value is error


# --- lifetime ---------------------------------------------------------------------------------


def test_every_use_is_refused_after_the_preparation_context_exits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        resources = task.open()
        resources.validate()
        prepared = task.prepared
    for name in ("state_directory", "configuration", "runs", "invocations", "content", "tasks"):
        with pytest.raises(FixtureTaskResourceInvalidInput) as error:
            getattr(resources, name)
        sanitized(error.value, tmp_path)
    with pytest.raises(FixtureTaskResourceInvalidInput):
        resources.validate()
    forbid_filesystem(monkeypatch)
    with pytest.raises(FixtureTaskResourceInvalidInput) as error:
        open_existing_fixture_task_resources(prepared, fixture_test_only=True)
    sanitized(error.value, tmp_path)


def test_handle_is_a_read_only_context_scoped_reference_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        resources = task.open()
        for name in ("state_directory", "configuration", "runs", "invocations", "content", "tasks"):
            with pytest.raises(AttributeError):
                setattr(resources, name, None)
        with pytest.raises(AttributeError):
            resources.extra = 1  # type: ignore[attr-defined]
        assert not hasattr(resources, "model_dump")
        assert not hasattr(resources, "close")
        assert not hasattr(resources, "__enter__")


def test_preparation_lease_is_held_through_the_handle_and_released_by_the_context_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        preparer = task.binder._preparer
        resources = task.open()
        with pytest.raises(FixturePreparationBusy):
            preparer.prepare(SUBMISSION_ID).__enter__()
        resources.validate()
        del resources
        with pytest.raises(FixturePreparationBusy):
            preparer.prepare(SUBMISSION_ID).__enter__()
        task.prepared.validate()
    with preparer.prepare(SUBMISSION_ID) as again:
        assert again is not task.prepared
        fresh = open_existing_fixture_task_resources(again, fixture_test_only=True)
        fresh.validate()
        with pytest.raises(FixtureTaskResourceInvalidInput):
            task.open()
    with pytest.raises(FixtureTaskResourceInvalidInput):
        fresh.validate()


def test_a_refused_open_leaves_the_lease_held_and_releasable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        (task.root / "tasks.sqlite").write_bytes(b"foreign" * 20)
        with pytest.raises(UnsupportedStorageFormat):
            task.open()
        with pytest.raises(FixturePreparationBusy):
            task.binder._preparer.prepare(SUBMISSION_ID).__enter__()
    with task.binder._preparer.prepare(SUBMISSION_ID):
        pass


# --- all-file preflight before every constructor ----------------------------------------------


@pytest.mark.parametrize("name", FILES)
@pytest.mark.parametrize("damage", ["missing", "empty", "foreign", "truncated"])
def test_each_slot_is_refused_before_any_constructor_without_creation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, damage: str
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        path = task.root / name
        if damage == "missing":
            path.unlink()
        else:
            path.write_bytes({"empty": b"", "foreign": b"x" * 120, "truncated": b"SQLite"}[damage])
        before = snapshot(task.root)
        entries = names(task.root)
        forbid_constructors(monkeypatch)
        expected: type[Exception]
        if damage != "missing":
            expected = UnsupportedStorageFormat
        elif name == "configuration.sqlite":
            expected = FixturePreparationPathError
        else:
            expected = FixtureTaskResourceMissing
        with pytest.raises(expected) as error:
            task.open()
        if isinstance(error.value, FixtureTaskResourceError):
            sanitized(error.value, tmp_path)
        assert snapshot(task.root) == before
        assert names(task.root) == entries


@pytest.mark.parametrize("later", FILES[1:])
def test_valid_earlier_slots_are_not_constructed_when_a_later_slot_is_invalid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, later: str
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        (task.root / later).write_bytes(b"not sqlite" * 12)
        before = snapshot(task.root)
        entries = names(task.root)
        calls: list[str] = []
        for name in CONSTRUCTORS:
            monkeypatch.setattr(module, name, lambda *a, _name=name, **k: calls.append(_name))
        with pytest.raises(UnsupportedStorageFormat):
            task.open()
        assert calls == []
        assert snapshot(task.root) == before
        assert names(task.root) == entries


@pytest.mark.parametrize("name", FILES)
@pytest.mark.parametrize("offset,value", [(60, 3), (68, 1)])
def test_wrong_header_version_or_application_id_is_unsupported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, offset: int, value: int
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        descriptor = os.open(task.root / name, os.O_RDWR)
        try:
            os.pwrite(descriptor, value.to_bytes(4, "big"), offset)
        finally:
            os.close(descriptor)
        forbid_constructors(monkeypatch)
        with pytest.raises(UnsupportedStorageFormat):
            task.open()


@pytest.mark.parametrize("name", FILES)
def test_unrelated_sqlite_database_is_not_adopted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        path = task.root / name
        path.write_bytes(b"")
        with sqlite3.connect(path) as connection:
            connection.execute("CREATE TABLE unrelated (value TEXT)")
        before = snapshot(task.root)
        forbid_constructors(monkeypatch)
        with pytest.raises(UnsupportedStorageFormat):
            task.open()
        assert snapshot(task.root) == before


@pytest.mark.parametrize("name", FILES)
def test_malformed_schema_after_a_correct_header_propagates_the_backend_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        with sqlite3.connect(task.root / name) as connection:
            connection.execute(f"DROP TABLE {TABLES[name]}")
        with pytest.raises(StorageError) as error:
            task.open()
        assert type(error.value).__module__.startswith("agent_harness.state")
        assert str(tmp_path) not in str(error.value)


@pytest.mark.parametrize("name", FILES)
def test_malformed_metadata_after_a_correct_header_propagates_the_backend_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        with sqlite3.connect(task.root / name) as connection:
            connection.execute("UPDATE metadata SET value = 'tampered'")
        with pytest.raises(StorageError) as error:
            task.open()
        assert type(error.value).__module__.startswith("agent_harness.state")
        assert str(tmp_path) not in str(error.value)


def test_constructor_failures_propagate_unchanged_without_retry_or_repair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        before = snapshot(task.root)
        for failure in (StorageUnavailable("sentinel"), RuntimeError("sentinel")):
            calls: list[object] = []

            def fail(*args: object, failure: Exception = failure, **kwargs: object) -> None:
                calls.append(args)
                raise failure

            monkeypatch.setattr(module, "SQLiteTaskStore", fail)
            with pytest.raises(type(failure)) as caught:
                task.open()
            assert caught.value is failure
            assert len(calls) == 1
        assert snapshot(task.root) == before


def test_open_before_the_runner_created_the_stores_is_missing_and_creates_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch, run=False) as task:
        entries = names(task.root)
        forbid_constructors(monkeypatch)
        with pytest.raises(FixtureTaskResourceMissing) as error:
            task.open()
        sanitized(error.value, tmp_path)
        assert names(task.root) == entries
        assert not any((task.root / name).exists() for name in FILES[1:] + CHECKPOINTS)


# --- unsafe root, file and companion metadata -------------------------------------------------


@pytest.mark.parametrize("name", FILES)
def test_unsafe_file_type_mode_link_and_owner_are_path_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        no_validate(task, monkeypatch)
        forbid_constructors(monkeypatch)
        path = task.root / name
        original = path.read_bytes()
        backup = tmp_path / "backup.bin"
        shutil.copyfile(path, backup)

        def refused() -> None:
            with pytest.raises(FixtureTaskResourcePathError) as error:
                task.open()
            sanitized(error.value, tmp_path)

        path.unlink()
        path.symlink_to(backup)
        refused()
        path.unlink()
        path.mkdir()
        refused()
        path.rmdir()
        path.write_bytes(original)
        for mode in (0o666, 0o620, 0o602):
            path.chmod(mode)
            refused()
        path.chmod(0o600)
        alias = task.root / "alias.sqlite"
        os.link(path, alias)
        refused()
        alias.unlink()
        foreign_owner(monkeypatch, path)
        refused()


def test_a_hard_link_between_two_selected_files_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        forbid_constructors(monkeypatch)
        target = task.root / "tasks.sqlite"
        target.unlink()
        os.link(task.root / "execution.sqlite", target)
        with pytest.raises(FixtureTaskResourcePathError):
            task.open()


def test_equal_primary_identities_are_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        forbid_constructors(monkeypatch)
        monkeypatch.setattr(module, "_check_file", lambda path, expected: (1, 1))
        with pytest.raises(FixtureTaskResourcePathError) as error:
            task.open()
        assert str(error.value) == "Task databases must have distinct identities"


@pytest.mark.parametrize("name", FILES)
@pytest.mark.parametrize("suffix", ["-journal", "-wal", "-shm"])
def test_unsafe_companions_are_refused_and_never_removed_or_adopted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, suffix: str
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        no_validate(task, monkeypatch)
        forbid_constructors(monkeypatch)
        companion = task.root / f"{name}{suffix}"
        alias = task.root / "alias.companion"

        def refused() -> None:
            with pytest.raises(FixtureTaskResourcePathError) as error:
                task.open()
            sanitized(error.value, tmp_path)
            assert companion.is_symlink() or companion.exists()

        companion.symlink_to(name)
        refused()
        companion.unlink()
        companion.symlink_to("missing-target")
        refused()
        companion.unlink()
        companion.write_bytes(b"companion")
        for mode in (0o666, 0o620, 0o602):
            companion.chmod(mode)
            refused()
        companion.chmod(0o600)
        os.link(companion, alias)
        refused()
        alias.unlink()
        companion.unlink()
        companion.mkdir()
        refused()
        companion.rmdir()
        foreign = task.root / f"{name}{suffix}"
        foreign.write_bytes(b"companion")
        foreign.chmod(0o600)
        foreign_owner(monkeypatch, foreign)
        refused()


def test_safe_companions_are_neither_adopted_nor_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        companions = [task.root / f"{name}-shm" for name in FILES]
        for companion in companions:
            companion.write_bytes(b"")
            companion.chmod(0o600)
        resources = task.open()
        resources.validate()
        assert all(companion.exists() for companion in companions)
        for companion in companions:
            companion.unlink()
        resources.validate()


def test_unsafe_root_mode_is_refused_first_by_the_preparation_validator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        forbid_constructors(monkeypatch)
        task.root.chmod(0o777)
        try:
            with pytest.raises(FixturePreparationError):
                task.open()
        finally:
            task.root.chmod(0o700)


def test_own_root_checks_refuse_unsafe_foreign_and_non_canonical_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        no_validate(task, monkeypatch)
        forbid_constructors(monkeypatch)
        root = task.root
        root.chmod(0o777)
        try:
            with pytest.raises(FixtureTaskResourcePathError) as error:
                task.open()
            sanitized(error.value, tmp_path)
        finally:
            root.chmod(0o700)
        alias = tmp_path / "alias"
        alias.symlink_to(root, target_is_directory=True)
        for bad in (alias, Path("relative/root"), root / "tasks.sqlite", root / "x\0y"):
            task.prepared._state_directory = bad
            with pytest.raises(FixtureTaskResourcePathError) as error:
                task.open()
            sanitized(error.value, tmp_path)
        task.prepared._state_directory = tmp_path / "does-not-exist"
        with pytest.raises(FixtureTaskResourceMissing):
            task.open()
        task.prepared._state_directory = "not-a-path"  # type: ignore[assignment]
        with pytest.raises(FixtureTaskResourceInvalidInput):
            task.open()
        task.prepared._state_directory = root
        foreign_owner(monkeypatch, root)
        with pytest.raises(FixtureTaskResourcePathError):
            task.open()


def test_own_canonical_root_check_refuses_symlinked_parent_and_dot_dot_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        no_validate(task, monkeypatch)
        forbid_constructors(monkeypatch)
        root = task.root
        linked_parent = tmp_path / "linked-parent"
        linked_parent.symlink_to(root.parent, target_is_directory=True)
        for bad in (linked_parent / root.name, root / ".." / root.name):
            # The final component is a safe, owned directory, so only the canonical-path
            # comparison can refuse these.
            info = bad.lstat()
            assert stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
            assert info.st_mode & (stat.S_IWGRP | stat.S_IWOTH) == 0
            assert bad.resolve(strict=True) != bad
            before = sorted(tmp_path.rglob("*"))
            task.prepared._state_directory = bad
            with pytest.raises(FixtureTaskResourcePathError) as error:
                task.open()
            sanitized(error.value, tmp_path)
            assert str(error.value) == "Task root metadata is unsafe"
            assert sorted(tmp_path.rglob("*")) == before


def test_os_errors_are_sanitized_path_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        forbid_constructors(monkeypatch)
        real_lstat = Path.lstat
        for victim in (task.root / "execution.sqlite", task.root / "tasks.sqlite-wal"):

            def broken(self: Path, victim: Path = victim) -> os.stat_result:
                if self == victim:
                    raise PermissionError("private backend path and diagnostic")
                return real_lstat(self)

            with monkeypatch.context() as patch:
                patch.setattr(Path, "lstat", broken)
                with pytest.raises(FixtureTaskResourcePathError) as error:
                    task.open()
            sanitized(error.value, tmp_path)
            assert "private" not in str(error.value)


def _open_descriptors() -> set[str]:
    return set(os.listdir("/proc/self/fd"))


def _is_selected_database(descriptor: int) -> bool:
    try:
        return os.path.basename(os.readlink(f"/proc/self/fd/{descriptor}")) in FILES
    except OSError:
        return False


def test_header_read_failure_is_sanitized_and_descriptors_are_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        forbid_constructors(monkeypatch)
        real_read = os.read
        failures: list[int] = []

        def fail_read(descriptor: int, size: int) -> bytes:
            if _is_selected_database(descriptor):
                failures.append(descriptor)
                raise OSError("private backend path and diagnostic")
            return real_read(descriptor, size)

        before = _open_descriptors()
        with monkeypatch.context() as patch:
            patch.setattr(os, "read", fail_read)
            with pytest.raises(FixtureTaskResourcePathError) as error:
                task.open()
        sanitized(error.value, tmp_path)
        assert error.value.__cause__ is not None
        assert len(failures) == 1
        assert _open_descriptors() == before


def test_header_descriptors_are_closed_after_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        real_read = os.read
        reads: list[int] = []

        def record(descriptor: int, size: int) -> bytes:
            if _is_selected_database(descriptor):
                reads.append(descriptor)
            return real_read(descriptor, size)

        before = _open_descriptors()
        with monkeypatch.context() as patch:
            patch.setattr(os, "read", record)
            resources = task.open()
            resources.validate()
        assert len(reads) == 3 * len(FILES)  # preflight, final check, explicit validate
        assert _open_descriptors() == before


# --- replacement and disappearance after capture ----------------------------------------------


@pytest.mark.parametrize("name", FILES)
def test_primary_replacement_or_disappearance_is_conflict_never_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        resources = task.open()
        no_validate(task, monkeypatch)
        path = task.root / name
        backup = tmp_path / "backup.bin"
        backup.write_bytes(path.read_bytes())

        def conflict() -> None:
            with pytest.raises(FixtureTaskResourceConflict) as error:
                resources.validate()
            sanitized(error.value, tmp_path)

        replace_file(path)
        conflict()
        path.unlink()
        conflict()
        path.symlink_to(backup)
        conflict()
        path.unlink()
        path.mkdir()
        conflict()


@pytest.mark.parametrize("name", FILES[1:])
def test_primary_replacement_is_conflict_with_the_real_preparation_validator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        resources = task.open()
        replace_file(task.root / name)
        with pytest.raises(FixtureTaskResourceConflict):
            resources.validate()
        (task.root / name).unlink()
        with pytest.raises(FixtureTaskResourceConflict):
            resources.validate()
        assert not (task.root / name).exists()


def test_configuration_drift_is_refused_first_by_the_preparation_validator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        resources = task.open()
        replace_file(task.root / "configuration.sqlite")
        with pytest.raises(FixturePreparationError) as error:
            resources.validate()
        assert not isinstance(error.value, FixtureTaskResourceError)
        (task.root / "configuration.sqlite").unlink()
        with pytest.raises(FixturePreparationError):
            resources.validate()


def test_root_disappearance_and_replacement_are_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        resources = task.open()
        no_validate(task, monkeypatch)
        moved = tmp_path / "moved-root"
        task.root.rename(moved)
        try:
            with pytest.raises(FixtureTaskResourceConflict) as error:
                resources.validate()
            sanitized(error.value, tmp_path)
            copy_root(moved, task.root)
            with pytest.raises(FixtureTaskResourceConflict):
                resources.validate()
            shutil.rmtree(task.root)
            task.root.symlink_to(moved, target_is_directory=True)
            with pytest.raises(FixtureTaskResourceConflict):
                resources.validate()
            task.root.unlink()
        finally:
            moved.rename(task.root)
        resources.validate()


def test_root_drift_is_refused_first_by_the_real_preparation_validator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        resources = task.open()
        moved = tmp_path / "moved-root"
        task.root.rename(moved)
        try:
            with pytest.raises(FixturePreparationError):
                resources.validate()
            with pytest.raises(FixturePreparationError):
                _ = resources.tasks
        finally:
            moved.rename(task.root)
        resources.validate()


def test_unsafe_mode_or_companion_after_capture_is_a_path_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        resources = task.open()
        path = task.root / "tasks.sqlite"
        path.chmod(0o666)
        with pytest.raises(FixtureTaskResourcePathError):
            resources.validate()
        path.chmod(0o600)
        resources.validate()
        companion = task.root / "execution.sqlite-wal"
        companion.symlink_to("execution.sqlite")
        with pytest.raises(FixtureTaskResourcePathError):
            resources.validate()
        companion.unlink()
        resources.validate()


def test_header_damage_after_capture_is_unsupported_format(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        resources = task.open()
        descriptor = os.open(task.root / "tasks.sqlite", os.O_RDWR)
        try:
            os.pwrite(descriptor, (3).to_bytes(4, "big"), 60)
        finally:
            os.close(descriptor)
        with pytest.raises(UnsupportedStorageFormat):
            resources.validate()


@pytest.mark.parametrize("victim", FILES[1:])
def test_replacement_during_construction_is_caught_before_returning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, victim: str
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        original = SQLiteConfigurationStore

        def swap(path: Path, *, timeout: float) -> Any:
            store = original(path, timeout=timeout)
            replace_file(task.root / victim)
            return store

        monkeypatch.setattr(module, "SQLiteConfigurationStore", swap)
        with pytest.raises(FixtureTaskResourceConflict) as error:
            task.open()
        sanitized(error.value, tmp_path)


def test_root_replacement_during_construction_is_caught_before_returning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        no_validate(task, monkeypatch)
        original = SQLiteTaskStore
        moved = tmp_path / "moved-root"

        def swap(*args: Any, **kwargs: Any) -> Any:
            store = original(*args, **kwargs)
            task.root.rename(moved)
            copy_root(moved, task.root)
            return store

        monkeypatch.setattr(module, "SQLiteTaskStore", swap)
        try:
            with pytest.raises(FixtureTaskResourceConflict):
                task.open()
        finally:
            shutil.rmtree(task.root)
            moved.rename(task.root)


# --- bounded errors and in-place history -------------------------------------------------------


@pytest.mark.parametrize("name", FILES)
def test_write_locked_database_is_bounded_sanitized_storage_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        before = snapshot(task.root)
        connection = sqlite3.connect(task.root / name, timeout=0.1, isolation_level=None)
        connection.execute("BEGIN EXCLUSIVE")
        started = time.monotonic()
        try:
            with pytest.raises(StorageUnavailable) as error:
                task.open()
        finally:
            elapsed = time.monotonic() - started
            connection.rollback()
            connection.close()
        assert elapsed < 2.0
        assert str(tmp_path) not in str(error.value)
        assert snapshot(task.root) == before
        task.open().validate()


def test_in_place_history_append_keeps_the_handle_valid_and_closure_verified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closed_task(tmp_path, monkeypatch) as task:
        resources = task.open()
        spec = task.prepared.spec
        inodes = {name: (task.root / name).lstat().st_ino for name in FILES}
        current = resources.runs.get_run_bundle(spec.scope)
        assert current is not None
        advanced = resources.runs.write_run_bundle(
            ExecutionWriteRequest(
                write_id="resources.run.advance",
                bundle=current.bundle,
                expected_revision=current.storage_revision,
            )
        )
        assert advanced.stored.storage_revision == current.storage_revision + 1
        resources.validate()
        assert {name: (task.root / name).lstat().st_ino for name in FILES} == inodes
        key = TaskKey(project_id=spec.task.project_id, task_id=spec.task.task_id)
        stored = resources.tasks.get_task(key)
        assert stored is not None and stored.closure is not None
        resources.validate()
