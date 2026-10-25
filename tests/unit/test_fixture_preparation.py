from __future__ import annotations

import asyncio
import errno
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from fixture_task_specs import make_spec
from test_run_terminal_projection import make_config

from agent_harness.contracts import TaskRecord
from agent_harness.contracts.execution import ArtifactReference
from agent_harness.control_plane import fixture_preparation as _preparation_module
from agent_harness.control_plane import fixture_submissions as submissions_module
from agent_harness.control_plane.fixture_preparation import (
    FixturePreparationConflict,
    FixturePreparationInvalidInput,
    FixturePreparationMissing,
    FixtureTaskPreparer,
    _mapping_key,
)
from agent_harness.control_plane.fixture_submissions import (
    FixtureSubmissionService,
    FixtureSubmissionServiceConfigurationError,
    FixtureSubmissionServiceInvalidInput,
)
from agent_harness.core.evaluation import task_evaluation_input_sha256
from agent_harness.state.interfaces import (
    ConfigurationStore,
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)
from agent_harness.state.sqlite_configuration import SQLiteConfigurationStore

_NOW = datetime(2026, 10, 25, 12, tzinfo=UTC)
preparation_module: Any = _preparation_module


def _spec(revision: int = 1) -> Any:
    original = make_config()
    project = original.project.model_copy(update={"config_revision": revision})
    snapshot = original.model_copy(
        update={"snapshot_id": f"snapshot.prepare{revision}", "project": project}
    )
    return make_spec(config=snapshot)


def _spec_with_task_id(spec: Any, task_id: str) -> Any:
    original = spec.task.task_id

    def replace(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                key: task_id if key == "task_id" and item == original else replace(item)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [replace(item) for item in value]
        if isinstance(value, tuple):
            return tuple(replace(item) for item in value)
        return value

    data = replace(spec.model_dump(mode="python"))
    task = TaskRecord.model_validate(data["task"])
    references = tuple(
        ArtifactReference(
            artifact_id=item["record"]["artifact_id"],
            scope=spec.scope.model_copy(update={"task_id": task_id}),
        )
        for item in data["outputs"]
    )
    pinned = task.model_copy(update={"result_artifact_refs": references})
    data["evaluation_plan"]["task_input_sha256"] = task_evaluation_input_sha256(pinned)
    return type(spec).model_validate(data)


def _seed_source(path: Path, spec: Any) -> SQLiteConfigurationStore:
    source = SQLiteConfigurationStore(path)
    for revision in range(1, spec.project.config_revision + 1):
        project = spec.project.model_copy(update={"config_revision": revision})
        source.save_project_revision(project, revision - 1 if revision > 1 else None)
    source.save_snapshot(spec.snapshot)
    return source


def _request(spec: Any, submission_id: str = "submission.prepare") -> Any:
    from agent_harness.contracts.submission import FixtureSubmissionRequest

    spec_json = json.dumps(
        spec.model_dump(mode="json", warnings=False),
        ensure_ascii=True,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return FixtureSubmissionRequest(
        test_only=True,
        submission_id=submission_id,
        runtime_id="runtime.prepare",
        actor_ref="actor.prepare",
        requested_at=datetime(2026, 10, 25, 10, tzinfo=UTC),
        scope=spec.scope,
        spec_json=spec_json,
        spec_sha256=hashlib.sha256(spec_json.encode("ascii")).hexdigest(),
    )


def _submit(root: Path, source: SQLiteConfigurationStore, spec: Any, submission_id: str) -> None:
    FixtureSubmissionService(root, "runtime.prepare", source).submit(_request(spec, submission_id))


@pytest.fixture(autouse=True)
def _fixed_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(submissions_module, "_utc_now", lambda: _NOW)
    monkeypatch.setattr(preparation_module, "_utc_now", lambda: _NOW)


@pytest.mark.parametrize("revision", [1, 3])
def test_prepares_exact_real_configuration_history_and_retains_lease(
    tmp_path: Path, revision: int
) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    source = _seed_source(tmp_path / "source.sqlite", _spec(revision))
    spec = _spec(revision)
    submission_id = f"submission.prepare{revision}"
    _submit(root, source, spec, submission_id)
    source_bytes = (tmp_path / "source.sqlite").read_bytes()
    target_path = root / "fixture-tasks-v1"
    preparer = FixtureTaskPreparer(root, "runtime.prepare", source)

    with preparer.prepare(submission_id) as prepared:
        assert prepared.spec == spec
        assert prepared.result.prepared_project_revision == revision
        assert prepared.result.status == "CONFIGURATION_PREPARED"
        canonical_history = json.dumps(
            [
                spec.project.model_copy(update={"config_revision": item}).model_dump(
                    mode="json", warnings=False
                )
                for item in range(1, revision + 1)
            ],
            ensure_ascii=True,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        assert (
            prepared.result.history_sha256
            == hashlib.sha256(canonical_history.encode("ascii")).hexdigest()
        )
        assert prepared.state_directory.parent == target_path
        target_file = prepared.state_directory / "configuration.sqlite"
        projected = SQLiteConfigurationStore(target_file)
        assert projected.get_latest_project(spec.project.project_id) == spec.project
        assert (
            projected.get_snapshot(spec.project.project_id, spec.snapshot.snapshot_id)
            == spec.snapshot
        )
        assert not any(
            (prepared.state_directory / name).exists()
            for name in (
                "execution.sqlite",
                "invocations.sqlite",
                "graph.sqlite",
                "tasks.sqlite",
                "artifacts.sqlite",
                "task_graph.sqlite",
            )
        )
        prepared.validate()
        with pytest.raises(AttributeError):
            setattr(prepared, "spec", spec)
        with pytest.raises(AttributeError):
            setattr(prepared, "state_directory", root)

    with pytest.raises(FixturePreparationInvalidInput):
        prepared.validate()
    assert (prepared.state_directory / "fixture-submission.json").is_file()
    assert (tmp_path / "source.sqlite").read_bytes() == source_bytes


def test_missing_catalog_or_submission_does_not_create_task_root(tmp_path: Path) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    preparer = FixtureTaskPreparer(
        root, "runtime.prepare", _seed_source(tmp_path / "source.sqlite", _spec())
    )
    with pytest.raises(FixturePreparationMissing):
        with preparer.prepare("submission.absent"):
            raise AssertionError("missing submission must not yield")
    assert list(root.iterdir()) == []


def test_mapping_key_separately_pins_runtime_project_and_task() -> None:
    baseline = _mapping_key("runtime.one", "project.one", "task.one")
    assert _mapping_key("runtime.two", "project.one", "task.one") != baseline
    assert _mapping_key("runtime.one", "project.two", "task.one") != baseline
    assert _mapping_key("runtime.one", "project.one", "task.two") != baseline


def test_exact_reentry_cleans_same_inode_binding_link(tmp_path: Path) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec()
    source = _seed_source(tmp_path / "source.sqlite", spec)
    _submit(root, source, spec, "submission.retry")
    preparer = FixtureTaskPreparer(root, "runtime.prepare", source)
    with preparer.prepare("submission.retry") as prepared:
        directory = prepared.state_directory
        final = directory / "fixture-submission.json"
        pending = directory / ".fixture-submission.pending"
        os.link(final, pending)
        assert final.stat().st_ino == pending.stat().st_ino
    with preparer.prepare("submission.retry") as replay:
        assert not (replay.state_directory / ".fixture-submission.pending").exists()
        assert (replay.state_directory / "fixture-submission.json").stat().st_nlink == 1
        replay.validate()


def test_unrelated_execution_companion_without_binding_is_not_adopted(
    tmp_path: Path,
) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec()
    source = _seed_source(tmp_path / "source.sqlite", spec)
    _submit(root, source, spec, "submission.companion")
    mapping_key = _mapping_key("runtime.prepare", spec.project.project_id, spec.task.task_id)
    parent = root / "fixture-tasks-v1"
    parent.mkdir(mode=0o700)
    directory = parent / mapping_key
    directory.mkdir(mode=0o700)
    companion = directory / "execution.sqlite-wal"
    companion.write_bytes(b"")
    companion.chmod(0o600)
    preparer = FixtureTaskPreparer(root, "runtime.prepare", source)
    with pytest.raises(FixturePreparationConflict):
        with preparer.prepare("submission.companion") as prepared:
            raise AssertionError(f"unexpected preparation: {prepared.state_directory}")


def _child(
    root: Path, source: Path, submission_id: str, action: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(Path(__file__).parents[1] / "fixture_preparation_process.py"),
            str(root),
            str(source),
            submission_id,
            action,
        ],
        cwd=Path(__file__).parents[2],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )


@pytest.mark.parametrize(
    ("action", "exit_code"),
    [
        ("pending-partial", 41),
        ("binding-before-link", 42),
        ("binding-after-link", 43),
        ("project-before-commit-1", 41),
        ("project-before-commit-2", 42),
        ("project-before-commit-3", 43),
        ("project-commit-1", 51),
        ("project-commit-2", 52),
        ("project-commit-3", 53),
        ("snapshot-before-commit", 59),
        ("snapshot-commit", 60),
        ("final-verify-before", 70),
        ("final-verify-after", 71),
    ],
)
def test_child_process_crash_recovers_exact_configuration(
    tmp_path: Path, action: str, exit_code: int
) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec(3)
    source_path = tmp_path / "source.sqlite"
    source = _seed_source(source_path, spec)
    _submit(root, source, spec, "submission.crash")

    crashed = _child(root, source_path, "submission.crash", action)
    assert crashed.returncode == exit_code, crashed.stderr

    target_source = SQLiteConfigurationStore(source_path)
    with FixtureTaskPreparer(root, "runtime.prepare", target_source).prepare(
        "submission.crash"
    ) as prepared:
        target = SQLiteConfigurationStore(prepared.state_directory / "configuration.sqlite")
        assert [
            target.get_project_revision(spec.project.project_id, revision)
            for revision in range(1, 4)
        ] == [
            spec.project.model_copy(update={"config_revision": revision})
            for revision in range(1, 4)
        ]
        assert (
            target.get_snapshot(spec.project.project_id, spec.snapshot.snapshot_id) == spec.snapshot
        )
        assert (prepared.state_directory / "fixture-submission.json").is_file()
        assert not (prepared.state_directory / ".fixture-submission.pending").exists()
        prepared.validate()


def test_pending_prefix_mismatch_is_preserved_and_refused(tmp_path: Path) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec()
    source_path = tmp_path / "source.sqlite"
    source = _seed_source(source_path, spec)
    _submit(root, source, spec, "submission.prefix")
    crashed = _child(root, source_path, "submission.prefix", "pending-partial")
    assert crashed.returncode == 41
    key = _mapping_key("runtime.prepare", spec.project.project_id, spec.task.task_id)
    pending = root / "fixture-tasks-v1" / key / ".fixture-submission.pending"
    pending.write_bytes(b"x" * pending.stat().st_size)
    pending.chmod(0o600)
    with pytest.raises(FixturePreparationConflict):
        with FixtureTaskPreparer(
            root, "runtime.prepare", SQLiteConfigurationStore(source_path)
        ).prepare("submission.prefix"):
            raise AssertionError("mismatched pending prefix must not be adopted")
    assert pending.exists()


def test_pending_resume_fsync_and_close_errors_are_typed_and_sanitized(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec()
    source_path = tmp_path / "source.sqlite"
    source = _seed_source(source_path, spec)
    _submit(root, source, spec, "submission.io")
    child = _child(root, source_path, "submission.io", "pending-partial")
    assert child.returncode == 41
    key = _mapping_key("runtime.prepare", spec.project.project_id, spec.task.task_id)
    directory = root / "fixture-tasks-v1" / key
    pending = directory / ".fixture-submission.pending"
    original_open_checked = preparation_module._open_checked
    original_close = os.close
    pending_descriptor: list[int] = []

    def remember_pending_fd(path: Path, flags: int, identity: tuple[int, int]) -> int:
        fd = cast(int, original_open_checked(path, flags, identity))
        if path == pending and flags & os.O_WRONLY:
            pending_descriptor.append(fd)
        return fd

    def fail_fsync(_fd: int) -> None:
        raise OSError(errno.EIO, "private failure detail")

    def close_then_fail(fd: int) -> None:
        original_close(fd)
        if pending_descriptor and fd == pending_descriptor[0]:
            raise OSError(errno.EIO, "private close detail")

    monkeypatch.setattr(preparation_module, "_open_checked", remember_pending_fd)
    monkeypatch.setattr(preparation_module.os, "fsync", fail_fsync)
    monkeypatch.setattr(preparation_module.os, "close", close_then_fail)
    with pytest.raises(
        StorageUnavailable, match="pending binding synchronization failed"
    ) as raised:
        with FixtureTaskPreparer(root, "runtime.prepare", source).prepare("submission.io"):
            raise AssertionError("failed sync must not yield a handle")
    assert isinstance(raised.value.__cause__, OSError)
    assert raised.value.__cause__.errno == errno.EIO
    assert "private" not in str(raised.value)
    assert pending.exists()
    assert not (directory / "fixture-submission.json").exists()


def test_opened_file_metadata_eio_is_typed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "bounded.txt"
    target.write_bytes(b"content")
    identity = preparation_module._identity(target)

    def fail_fstat(_fd: int) -> os.stat_result:
        raise OSError(errno.EIO, "private metadata detail")

    monkeypatch.setattr(preparation_module.os, "fstat", fail_fstat)
    with pytest.raises(
        StorageUnavailable, match="bounded file metadata could not be checked"
    ) as raised:
        preparation_module._open_checked(target, os.O_RDONLY, identity)
    assert isinstance(raised.value.__cause__, OSError)
    assert raised.value.__cause__.errno == errno.EIO
    assert "private" not in str(raised.value)


def test_close_error_is_typed_inside_caller_exception_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_close(_fd: int) -> None:
        raise OSError(errno.EIO, "private close detail")

    monkeypatch.setattr(preparation_module.os, "close", fail_close)
    try:
        raise LookupError("caller failure")
    except LookupError:
        with pytest.raises(StorageUnavailable, match="descriptor could not be closed") as raised:
            preparation_module._close_fd(7, "descriptor could not be closed")
    assert isinstance(raised.value.__cause__, OSError)
    assert raised.value.__cause__.errno == errno.EIO
    assert "private" not in str(raised.value)


def test_runner_lock_is_reacquired_in_body_while_task_lease_stays_held(tmp_path: Path) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec()
    source = _seed_source(tmp_path / "source.sqlite", spec)
    _submit(root, source, spec, "submission.runner")
    from agent_harness.core.fixture_task import _RUNNER_LOCK_NAME
    from agent_harness.core.offline_run import _root_lock

    with FixtureTaskPreparer(root, "runtime.prepare", source).prepare(
        "submission.runner"
    ) as prepared:
        prepared.validate()
        with _root_lock(prepared.state_directory, _RUNNER_LOCK_NAME):
            prepared.validate()


def test_existing_runner_lock_contention_is_reported_busy(tmp_path: Path) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec()
    source = _seed_source(tmp_path / "source.sqlite", spec)
    _submit(root, source, spec, "submission.runner-busy")
    from agent_harness.core.fixture_task import _RUNNER_LOCK_NAME
    from agent_harness.core.offline_run import _root_lock

    with FixtureTaskPreparer(root, "runtime.prepare", source).prepare(
        "submission.runner-busy"
    ) as prepared:
        directory = prepared.state_directory
    with _root_lock(directory, _RUNNER_LOCK_NAME):
        with pytest.raises(preparation_module.FixturePreparationBusy):
            with FixtureTaskPreparer(root, "runtime.prepare", source).prepare(
                "submission.runner-busy"
            ):
                raise AssertionError("held runner lock must prevent preparation")


def test_same_task_process_contention(tmp_path: Path) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec()
    source_path = tmp_path / "source.sqlite"
    source = _seed_source(source_path, spec)
    _submit(root, source, spec, "submission.contend")
    ready = tmp_path / "ready"
    release = tmp_path / "release"
    child = subprocess.Popen(
        [
            sys.executable,
            str(Path(__file__).parents[1] / "fixture_preparation_process.py"),
            str(root),
            str(source_path),
            "submission.contend",
            "hold",
            str(ready),
            str(release),
        ],
        cwd=Path(__file__).parents[2],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.monotonic() + 10
    while not ready.exists() and child.poll() is None and time.monotonic() < deadline:
        time.sleep(0.01)
    assert ready.exists(), "child did not acquire its Task preparation lease"
    contender = _child(root, source_path, "submission.contend", "prepare")
    assert contender.returncode == 3
    release.touch()
    stdout, stderr = child.communicate(timeout=10)
    assert child.returncode == 0, f"{stdout}\n{stderr}"


def test_different_task_processes_prepare_independently(tmp_path: Path) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    first = _spec()
    second = _spec_with_task_id(first, "task.other")
    source_path = tmp_path / "source.sqlite"
    source = _seed_source(source_path, first)
    _submit(root, source, first, "submission.first-task")
    _submit(root, source, second, "submission.second-task")
    ready = tmp_path / "ready"
    release = tmp_path / "release"
    child = subprocess.Popen(
        [
            sys.executable,
            str(Path(__file__).parents[1] / "fixture_preparation_process.py"),
            str(root),
            str(source_path),
            "submission.first-task",
            "hold",
            str(ready),
            str(release),
        ],
        cwd=Path(__file__).parents[2],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.monotonic() + 10
    while not ready.exists() and child.poll() is None and time.monotonic() < deadline:
        time.sleep(0.01)
    assert ready.exists(), "first Task process did not acquire its lease"
    independent = _child(root, source_path, "submission.second-task", "prepare")
    assert independent.returncode == 0, independent.stderr
    release.touch()
    stdout, stderr = child.communicate(timeout=10)
    assert child.returncode == 0, f"{stdout}\n{stderr}"


def test_awaited_and_offloaded_body_retains_task_lease(tmp_path: Path) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec()
    source_path = tmp_path / "source.sqlite"
    source = _seed_source(source_path, spec)
    _submit(root, source, spec, "submission.await")
    preparer = FixtureTaskPreparer(root, "runtime.prepare", source)

    async def run() -> None:
        with preparer.prepare("submission.await") as prepared:
            await asyncio.sleep(0)
            await asyncio.to_thread(prepared.validate)
            contender = await asyncio.to_thread(
                _child, root, source_path, "submission.await", "prepare"
            )
            assert contender.returncode == 3
        finished = await asyncio.to_thread(_child, root, source_path, "submission.await", "prepare")
        assert finished.returncode == 0

    asyncio.run(run())


def test_cached_parent_task_owner_and_catalog_identities_cannot_be_replaced(
    tmp_path: Path,
) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec()
    source_path = tmp_path / "source.sqlite"
    source = _seed_source(source_path, spec)
    _submit(root, source, spec, "submission.identity")
    preparer = FixtureTaskPreparer(root, "runtime.prepare", source)
    with preparer.prepare("submission.identity") as prepared:
        directory = prepared.state_directory
    parent = directory.parent
    moved_parent = parent.with_name("fixture-tasks-old")
    parent.rename(moved_parent)
    parent.mkdir(mode=0o700)
    with pytest.raises(preparation_module.FixturePreparationPathError):
        with preparer.prepare("submission.identity"):
            raise AssertionError("replacement parent must not be adopted")
    parent.rmdir()
    moved_parent.rename(parent)

    owner = directory / "runtime-owner.lock"
    moved_owner = directory / "runtime-owner.old"
    owner.rename(moved_owner)
    owner.touch(mode=0o600)
    with pytest.raises(preparation_module.FixturePreparationPathError):
        with preparer.prepare("submission.identity"):
            raise AssertionError("replacement owner lock must not be adopted")


def test_disappeared_pinned_configuration_file_is_not_recreated(tmp_path: Path) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec()
    source = _seed_source(tmp_path / "source.sqlite", spec)
    _submit(root, source, spec, "submission.config-disappear")
    preparer = FixtureTaskPreparer(root, "runtime.prepare", source)
    with preparer.prepare("submission.config-disappear") as prepared:
        config = prepared.state_directory / "configuration.sqlite"
    moved = config.with_name("configuration.moved")
    config.rename(moved)
    with pytest.raises(preparation_module.FixturePreparationPathError):
        with preparer.prepare("submission.config-disappear"):
            raise AssertionError("a pinned configuration file must not be recreated")
    assert not config.exists()
    assert moved.exists()


def test_source_exact_reads_and_missing_revision_fail_before_task_directory(
    tmp_path: Path,
) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec(3)
    source = _seed_source(tmp_path / "source.sqlite", spec)
    _submit(root, source, spec, "submission.source-gap")

    class SourceProxy:
        def __init__(self, missing_revision: int | None = None) -> None:
            self.calls: list[tuple[str, tuple[object, ...]]] = []
            self.missing_revision = missing_revision

        def get_project_revision(self, project_id: str, revision: int) -> Any:
            self.calls.append(("project", (project_id, revision)))
            if revision == self.missing_revision:
                return None
            return source.get_project_revision(project_id, revision)

        def get_snapshot(self, project_id: str, snapshot_id: str) -> Any:
            self.calls.append(("snapshot", (project_id, snapshot_id)))
            return source.get_snapshot(project_id, snapshot_id)

    proxy = SourceProxy(missing_revision=2)
    with pytest.raises(FixtureSubmissionServiceConfigurationError):
        with FixtureTaskPreparer(root, "runtime.prepare", cast(ConfigurationStore, proxy)).prepare(
            "submission.source-gap"
        ):
            raise AssertionError("missing exact source history must fail")
    assert proxy.calls == [
        ("project", (spec.project.project_id, 1)),
        ("project", (spec.project.project_id, 2)),
    ]
    assert not (root / "fixture-tasks-v1").exists()


def test_direct_e2_envelope_is_rechecked_by_full_spec_boundary(tmp_path: Path) -> None:
    from agent_harness.state.sqlite_submissions import SQLiteFixtureSubmissionStore

    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec()
    source = _seed_source(tmp_path / "source.sqlite", spec)
    request = _request(spec, "submission.direct-e2").model_copy(
        update={"spec_json": "{}", "spec_sha256": hashlib.sha256(b"{}").hexdigest()}
    )
    SQLiteFixtureSubmissionStore(root / "submissions.sqlite", "runtime.prepare").register(request)
    with pytest.raises(FixtureSubmissionServiceInvalidInput):
        with FixtureTaskPreparer(root, "runtime.prepare", source).prepare("submission.direct-e2"):
            raise AssertionError("an opaque direct e2 payload is not a validated spec")
    assert not (root / "fixture-tasks-v1").exists()


def test_future_retained_time_is_rechecked_on_exact_reentry(tmp_path: Path) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec()
    source = _seed_source(tmp_path / "source.sqlite", spec)
    _submit(root, source, spec, "submission.future")
    preparer = FixtureTaskPreparer(root, "runtime.prepare", source)
    with preparer.prepare("submission.future") as prepared:
        config_path = prepared.state_directory / "configuration.sqlite"
        before = config_path.read_bytes()
    monkeypatch_clock = datetime(2026, 10, 25, 9, tzinfo=UTC)
    original_now = preparation_module._utc_now
    preparation_module._utc_now = lambda: monkeypatch_clock
    try:
        with pytest.raises(FixturePreparationInvalidInput):
            with preparer.prepare("submission.future"):
                raise AssertionError("future retained times must be rechecked")
    finally:
        preparation_module._utc_now = original_now
    assert config_path.read_bytes() == before


def test_revision_bound_is_checked_before_source_reads_or_task_creation(tmp_path: Path) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec(65)
    source = _seed_source(tmp_path / "source.sqlite", spec)
    _submit(root, source, spec, "submission.too-many-revisions")

    class UnreadSource:
        def get_project_revision(self, project_id: str, revision: int) -> Any:
            raise AssertionError("bounded history must be rejected before source reads")

        def get_snapshot(self, project_id: str, snapshot_id: str) -> Any:
            raise AssertionError("bounded history must be rejected before source reads")

    with pytest.raises(FixturePreparationInvalidInput):
        with FixtureTaskPreparer(
            root, "runtime.prepare", cast(ConfigurationStore, UnreadSource())
        ).prepare("submission.too-many-revisions"):
            raise AssertionError("more than 64 revisions must fail")
    assert not (root / "fixture-tasks-v1").exists()


def test_single_project_history_byte_bound_is_enforced_before_task_creation(
    tmp_path: Path,
) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec(2)
    source = SQLiteConfigurationStore(tmp_path / "source.sqlite")
    oversized = spec.project.model_copy(
        update={"config_revision": 1, "instructions": "x" * 1_050_000}
    )
    source.save_project_revision(oversized, None)
    source.save_project_revision(spec.project, 1)
    source.save_snapshot(spec.snapshot)
    _submit(root, source, spec, "submission.oversized-project")
    with pytest.raises(FixturePreparationInvalidInput, match="revision exceeds byte bounds"):
        with FixtureTaskPreparer(root, "runtime.prepare", source).prepare(
            "submission.oversized-project"
        ):
            raise AssertionError("oversized Project history must fail")
    assert not (root / "fixture-tasks-v1").exists()


def test_total_project_history_byte_bound_is_enforced_before_task_creation(
    tmp_path: Path,
) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec(18)
    source = SQLiteConfigurationStore(tmp_path / "source.sqlite")
    for revision in range(1, 18):
        project = spec.project.model_copy(
            update={"config_revision": revision, "instructions": "x" * 990_000}
        )
        source.save_project_revision(project, revision - 1 if revision > 1 else None)
    source.save_project_revision(spec.project, 17)
    source.save_snapshot(spec.snapshot)
    _submit(root, source, spec, "submission.oversized-history")
    with pytest.raises(FixturePreparationInvalidInput, match="total byte bounds"):
        with FixtureTaskPreparer(root, "runtime.prepare", source).prepare(
            "submission.oversized-history"
        ):
            raise AssertionError("oversized total history must fail")
    assert not (root / "fixture-tasks-v1").exists()


@pytest.mark.parametrize("conflict_kind", ["project", "snapshot"])
def test_target_conflicts_fail_before_any_additional_configuration_write(
    tmp_path: Path, conflict_kind: str
) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec(3)
    source = _seed_source(tmp_path / "source.sqlite", spec)
    _submit(root, source, spec, f"submission.conflict-{conflict_kind}")
    with FixtureTaskPreparer(root, "runtime.prepare", source).prepare(
        f"submission.conflict-{conflict_kind}"
    ) as prepared:
        config = prepared.state_directory / "configuration.sqlite"
    connection = sqlite3.connect(config)
    if conflict_kind == "project":
        changed = spec.project.model_copy(
            update={"config_revision": 2, "instructions": "changed target history"}
        )
        connection.execute(
            "UPDATE project_revisions SET payload = ? WHERE project_id = ? AND revision = 2",
            (changed.model_dump_json(), spec.project.project_id),
        )
    else:
        global_instructions = spec.snapshot.global_instructions.model_copy(
            update={"text": "changed target snapshot"}
        )
        changed = spec.snapshot.model_copy(update={"global_instructions": global_instructions})
        connection.execute(
            "UPDATE snapshots SET payload = ? WHERE project_id = ? AND snapshot_id = ?",
            (
                changed.model_dump_json(),
                spec.project.project_id,
                spec.snapshot.snapshot_id,
            ),
        )
    connection.commit()
    connection.close()
    before = config.read_bytes()
    with pytest.raises(FixturePreparationConflict):
        with FixtureTaskPreparer(root, "runtime.prepare", source).prepare(
            f"submission.conflict-{conflict_kind}"
        ):
            raise AssertionError("conflicting target must fail before writes")
    assert config.read_bytes() == before


@pytest.mark.parametrize("execution_state", ["complete", "incomplete"])
def test_execution_files_require_complete_configuration_and_never_repair(
    tmp_path: Path, execution_state: str
) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec(3)
    source = _seed_source(tmp_path / "source.sqlite", spec)
    _submit(root, source, spec, f"submission.execution-{execution_state}")
    with FixtureTaskPreparer(root, "runtime.prepare", source).prepare(
        f"submission.execution-{execution_state}"
    ) as prepared:
        config = prepared.state_directory / "configuration.sqlite"
        (prepared.state_directory / "execution.sqlite").touch(mode=0o600)
    if execution_state == "incomplete":
        connection = sqlite3.connect(config)
        connection.execute(
            "DELETE FROM project_revisions WHERE project_id = ? AND revision = 2",
            (spec.project.project_id,),
        )
        connection.commit()
        connection.close()
    before = config.read_bytes()
    if execution_state == "complete":
        with FixtureTaskPreparer(root, "runtime.prepare", source).prepare(
            f"submission.execution-{execution_state}"
        ) as prepared:
            assert prepared.result.status == "CONFIGURATION_PREPARED"
            assert not hasattr(prepared.result, "task_state")
            prepared.validate()
    else:
        with pytest.raises(FixturePreparationConflict):
            with FixtureTaskPreparer(root, "runtime.prepare", source).prepare(
                f"submission.execution-{execution_state}"
            ):
                raise AssertionError("incomplete execution-bearing target must not be repaired")
    assert config.read_bytes() == before


@pytest.mark.parametrize(
    "bad_kind",
    [
        "catalog-symlink",
        "catalog-mode",
        "task-symlink",
        "owner-lock-symlink",
        "config-mode",
        "config-symlink",
    ],
)
def test_preparation_rejects_unsafe_facade_paths_and_modes(tmp_path: Path, bad_kind: str) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec()
    source = _seed_source(tmp_path / "source.sqlite", spec)
    _submit(root, source, spec, f"submission.unsafe-{bad_kind}")
    key = _mapping_key("runtime.prepare", spec.project.project_id, spec.task.task_id)
    parent = root / "fixture-tasks-v1"
    directory = parent / key
    if bad_kind == "catalog-symlink":
        catalog = root / "submissions.sqlite"
        moved = root / "catalog.data"
        catalog.rename(moved)
        catalog.symlink_to(moved)
    elif bad_kind == "catalog-mode":
        (root / "submissions.sqlite").chmod(0o620)
    elif bad_kind == "task-symlink":
        parent.mkdir(mode=0o700)
        target = tmp_path / "target"
        target.mkdir(mode=0o700)
        directory.symlink_to(target, target_is_directory=True)
    else:
        parent.mkdir(mode=0o700)
        directory.mkdir(mode=0o700)
        if bad_kind == "owner-lock-symlink":
            target = tmp_path / "lock-target"
            target.touch(mode=0o600)
            (directory / "runtime-owner.lock").symlink_to(target)
        else:
            with FixtureTaskPreparer(root, "runtime.prepare", source).prepare(
                f"submission.unsafe-{bad_kind}"
            ) as prepared:
                config = prepared.state_directory / "configuration.sqlite"
            if bad_kind == "config-mode":
                config.chmod(0o620)
            else:
                moved_config = tmp_path / "configuration.data"
                config.rename(moved_config)
                config.symlink_to(moved_config)
    with pytest.raises(preparation_module.FixturePreparationPathError):
        with FixtureTaskPreparer(root, "runtime.prepare", source).prepare(
            f"submission.unsafe-{bad_kind}"
        ):
            raise AssertionError("unsafe facade path or mode must fail closed")


def test_preparation_rejects_foreign_uid_and_respects_process_umask(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec()
    source = _seed_source(tmp_path / "source.sqlite", spec)
    _submit(root, source, spec, "submission.uid")
    actual_uid = os.getuid()
    monkeypatch.setattr(preparation_module.os, "getuid", lambda: actual_uid + 1)
    with pytest.raises(preparation_module.FixturePreparationPathError):
        FixtureTaskPreparer(root, "runtime.prepare", source)
    monkeypatch.setattr(preparation_module.os, "getuid", lambda: actual_uid)

    previous = os.umask(0o077)
    try:
        with FixtureTaskPreparer(root, "runtime.prepare", source).prepare(
            "submission.uid"
        ) as prepared:
            assert prepared.state_directory.parent.stat().st_mode & 0o777 == 0o700
            assert prepared.state_directory.stat().st_mode & 0o777 == 0o700
            assert (
                prepared.state_directory / "fixture-submission.json"
            ).stat().st_mode & 0o777 == 0o600
            assert (
                prepared.state_directory / "configuration.sqlite"
            ).stat().st_mode & 0o777 == 0o600
    finally:
        os.umask(previous)


def test_directory_entry_bound_is_enforced_before_binding_publication(tmp_path: Path) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec()
    source = _seed_source(tmp_path / "source.sqlite", spec)
    _submit(root, source, spec, "submission.entries")
    key = _mapping_key("runtime.prepare", spec.project.project_id, spec.task.task_id)
    parent = root / "fixture-tasks-v1"
    parent.mkdir(mode=0o700)
    directory = parent / key
    directory.mkdir(mode=0o700)
    for index in range(34):
        item = directory / f"unexpected-{index}"
        item.touch(mode=0o600)
    with pytest.raises(FixturePreparationConflict, match="too many entries"):
        with FixtureTaskPreparer(root, "runtime.prepare", source).prepare("submission.entries"):
            raise AssertionError("entry bound must fail before binding")
    assert not (directory / "fixture-submission.json").exists()


@pytest.mark.parametrize("bad_source", ["malformed", "wrong-project", "unequal-selected"])
def test_malformed_or_unequal_source_models_fail_before_task_writes(
    tmp_path: Path, bad_source: str
) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec(2)
    source = _seed_source(tmp_path / "source.sqlite", spec)
    _submit(root, source, spec, f"submission.bad-source-{bad_source}")

    class ChangedSource:
        def get_project_revision(self, project_id: str, revision: int) -> Any:
            original = source.get_project_revision(project_id, revision)
            assert original is not None
            if bad_source == "malformed" and revision == 1:
                return object()
            if bad_source == "wrong-project" and revision == 1:
                return original.model_copy(update={"project_id": "project.other"})
            if bad_source == "unequal-selected" and revision == 2:
                return original.model_copy(update={"instructions": "unequal source"})
            return original

        def get_snapshot(self, project_id: str, snapshot_id: str) -> Any:
            return source.get_snapshot(project_id, snapshot_id)

    expected_error = (
        FixtureSubmissionServiceConfigurationError
        if bad_source == "malformed"
        else FixturePreparationConflict
    )
    with pytest.raises(expected_error):
        with FixtureTaskPreparer(
            root, "runtime.prepare", cast(ConfigurationStore, ChangedSource())
        ).prepare(f"submission.bad-source-{bad_source}"):
            raise AssertionError("unequal exact source model must fail")
    assert not (root / "fixture-tasks-v1").exists()


def test_busy_target_is_reported_as_storage_unavailable(tmp_path: Path) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec()
    source = _seed_source(tmp_path / "source.sqlite", spec)
    _submit(root, source, spec, "submission.busy-target")
    with FixtureTaskPreparer(root, "runtime.prepare", source).prepare(
        "submission.busy-target"
    ) as prepared:
        config = prepared.state_directory / "configuration.sqlite"
    connection = sqlite3.connect(config, timeout=0.01)
    connection.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(StorageUnavailable):
            with FixtureTaskPreparer(root, "runtime.prepare", source).prepare(
                "submission.busy-target"
            ):
                raise AssertionError("busy configuration target must not yield")
    finally:
        connection.rollback()
        connection.close()


@pytest.mark.parametrize("target_kind", ["foreign", "corrupt"])
def test_foreign_and_corrupt_targets_preserve_backend_errors_and_bytes(
    tmp_path: Path, target_kind: str
) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec(3)
    source = _seed_source(tmp_path / "source.sqlite", spec)
    _submit(root, source, spec, f"submission.{target_kind}-target")
    with FixtureTaskPreparer(root, "runtime.prepare", source).prepare(
        f"submission.{target_kind}-target"
    ) as prepared:
        config = prepared.state_directory / "configuration.sqlite"
    if target_kind == "foreign":
        connection = sqlite3.connect(config)
        connection.execute("CREATE TABLE foreign_data (value TEXT)")
        connection.commit()
        connection.close()
        expected_error: type[Exception] = UnsupportedStorageFormat
    else:
        connection = sqlite3.connect(config)
        connection.execute(
            "UPDATE project_revisions SET payload = ? WHERE project_id = ? AND revision = 1",
            ("{", spec.project.project_id),
        )
        connection.commit()
        connection.close()
        expected_error = StorageCorruptionError
    before = config.read_bytes()
    with pytest.raises(expected_error):
        with FixtureTaskPreparer(root, "runtime.prepare", source).prepare(
            f"submission.{target_kind}-target"
        ):
            raise AssertionError("foreign or corrupt target must not yield")
    assert config.read_bytes() == before


def test_capacity_failure_from_configuration_cas_is_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec()
    source = _seed_source(tmp_path / "source.sqlite", spec)
    _submit(root, source, spec, "submission.capacity")
    with FixtureTaskPreparer(root, "runtime.prepare", source).prepare(
        "submission.capacity"
    ) as prepared:
        config = prepared.state_directory / "configuration.sqlite"
    connection = sqlite3.connect(config)
    connection.execute("DELETE FROM snapshots")
    connection.execute("DELETE FROM project_heads")
    connection.execute("DELETE FROM project_revisions")
    connection.commit()
    connection.close()
    before = config.read_bytes()

    def capacity_failure(
        _store: SQLiteConfigurationStore, _project: Any, _previous: int | None
    ) -> Any:
        raise StorageUnavailable("configuration database is busy or unavailable")

    monkeypatch.setattr(SQLiteConfigurationStore, "save_project_revision", capacity_failure)
    with pytest.raises(StorageUnavailable, match="configuration database is busy or unavailable"):
        with FixtureTaskPreparer(root, "runtime.prepare", source).prepare("submission.capacity"):
            raise AssertionError("configuration capacity failure must not yield")
    assert config.read_bytes() == before


def test_disappeared_pinned_task_root_and_catalog_are_not_recreated(tmp_path: Path) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec()
    source = _seed_source(tmp_path / "source.sqlite", spec)
    _submit(root, source, spec, "submission.disappear")
    preparer = FixtureTaskPreparer(root, "runtime.prepare", source)
    with preparer.prepare("submission.disappear") as prepared:
        directory = prepared.state_directory
    directory.rename(directory.with_name("moved-task-root"))
    with pytest.raises(preparation_module.FixturePreparationPathError):
        with preparer.prepare("submission.disappear"):
            raise AssertionError("a pinned Task root must not be recreated")

    directory.with_name("moved-task-root").rename(directory)
    (root / "submissions.sqlite").unlink()
    with pytest.raises(preparation_module.FixturePreparationPathError):
        with preparer.prepare("submission.disappear"):
            raise AssertionError("a disappeared pinned catalog is a path failure")


def test_orphan_configuration_companion_is_not_adopted(tmp_path: Path) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec()
    source = _seed_source(tmp_path / "source.sqlite", spec)
    _submit(root, source, spec, "submission.orphan")
    key = _mapping_key("runtime.prepare", spec.project.project_id, spec.task.task_id)
    directory = root / "fixture-tasks-v1" / key
    directory.parent.mkdir(mode=0o700)
    directory.mkdir(mode=0o700)
    journal = directory / "configuration.sqlite-wal"
    journal.write_bytes(b"")
    journal.chmod(0o600)
    with pytest.raises(FixturePreparationConflict):
        with FixtureTaskPreparer(root, "runtime.prepare", source).prepare("submission.orphan"):
            raise AssertionError("orphan configuration companion must not be adopted")
    assert not (directory / "fixture-submission.json").exists()


def test_empty_configuration_is_not_initialized_beside_execution_state(
    tmp_path: Path,
) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec()
    source = _seed_source(tmp_path / "source.sqlite", spec)
    _submit(root, source, spec, "submission.empty-execution")
    preparer = FixtureTaskPreparer(root, "runtime.prepare", source)
    with preparer.prepare("submission.empty-execution") as prepared:
        directory = prepared.state_directory
        config = directory / "configuration.sqlite"
        config.unlink()
        config.touch(mode=0o600)
        execution = directory / "execution.sqlite"
        execution.touch(mode=0o600)
    with pytest.raises(FixturePreparationConflict):
        with FixtureTaskPreparer(root, "runtime.prepare", source).prepare(
            "submission.empty-execution"
        ):
            raise AssertionError("empty configuration must not be initialized")
    assert config.stat().st_size == 0


def test_uninitialized_sqlite_header_is_not_initialized_beside_execution_state(
    tmp_path: Path,
) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    spec = _spec()
    source = _seed_source(tmp_path / "source.sqlite", spec)
    _submit(root, source, spec, "submission.empty-header")
    preparer = FixtureTaskPreparer(root, "runtime.prepare", source)
    with preparer.prepare("submission.empty-header") as prepared:
        directory = prepared.state_directory
        config = directory / "configuration.sqlite"
        config.unlink()
        connection = sqlite3.connect(config)
        connection.execute("VACUUM")
        connection.close()
        config.chmod(0o600)
        (directory / "execution.sqlite").touch(mode=0o600)
    before = config.read_bytes()
    with pytest.raises(FixturePreparationConflict):
        with FixtureTaskPreparer(root, "runtime.prepare", source).prepare(
            "submission.empty-header"
        ):
            raise AssertionError("uninitialized SQLite header must not be adopted")
    assert config.read_bytes() == before
    with sqlite3.connect(f"file:{config}?mode=ro", uri=True) as check:
        assert check.execute("PRAGMA application_id").fetchone()[0] == 0
        assert check.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == []
