from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
import threading
import warnings
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fixture_task_specs import make_spec
from test_run_terminal_projection import make_config

from agent_harness.contracts import (
    ConfigurationSnapshot,
    FixtureSubmissionRequest,
    ProjectDefinition,
    RunScope,
)
from agent_harness.control_plane import fixture_submissions as service_module
from agent_harness.control_plane.fixture_submissions import (
    FixtureSubmissionService,
    FixtureSubmissionServiceConfigurationError,
    FixtureSubmissionServiceInvalidInput,
    FixtureSubmissionServicePathError,
)
from agent_harness.state import (
    FixtureSubmissionCursor,
    SaveResult,
    SQLiteFixtureSubmissionStore,
    StorageUnavailable,
    SubmissionConflict,
    UnsupportedStorageFormat,
)

_NOW = datetime(2026, 10, 25, 12, tzinfo=UTC)


class ConfigurationSource:
    def __init__(self, spec: Any) -> None:
        self.projects = {(spec.project.project_id, spec.project.config_revision): spec.project}
        self.snapshots = {(spec.project.project_id, spec.snapshot.snapshot_id): spec.snapshot}
        self.calls: list[tuple[str, tuple[object, ...]]] = []
        self.failure: Exception | None = None

    def get_project_revision(self, project_id: str, revision: int) -> ProjectDefinition | None:
        self.calls.append(("get_project_revision", (project_id, revision)))
        if self.failure is not None:
            raise self.failure
        return self.projects.get((project_id, revision))

    def get_snapshot(self, project_id: str, snapshot_id: str) -> ConfigurationSnapshot | None:
        self.calls.append(("get_snapshot", (project_id, snapshot_id)))
        if self.failure is not None:
            raise self.failure
        return self.snapshots.get((project_id, snapshot_id))

    def list_projects(self) -> tuple[ProjectDefinition, ...]:
        raise AssertionError("the facade must not enumerate Projects")

    def get_latest_project(self, _project_id: str) -> ProjectDefinition | None:
        raise AssertionError("the facade must not read the Project head")

    def save_project_revision(
        self, _project: ProjectDefinition, _expected_previous_revision: int | None
    ) -> SaveResult:
        raise AssertionError("the facade must not write configuration")

    def save_snapshot(self, _snapshot: ConfigurationSnapshot) -> SaveResult:
        raise AssertionError("the facade must not write configuration")


def spec_for_revision(revision: int = 1) -> Any:
    config = make_config()
    if revision == 1:
        return make_spec(config=config)
    project = ProjectDefinition.model_validate(
        {**config.project.model_dump(mode="python"), "config_revision": revision}
    )
    snapshot = ConfigurationSnapshot.model_validate(
        {
            **config.model_dump(mode="python"),
            "snapshot_id": f"snapshot.revision{revision}",
            "project": project,
        }
    )
    return make_spec(config=snapshot)


def request_for(
    spec: Any,
    *,
    submission_id: str = "submission.service",
    requested_at: datetime = datetime(2026, 10, 25, 10, tzinfo=UTC),
) -> FixtureSubmissionRequest:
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
        runtime_id="runtime.service",
        actor_ref="actor.service",
        requested_at=requested_at,
        scope=spec.scope,
        spec_json=spec_json,
        spec_sha256=hashlib.sha256(spec_json.encode("ascii")).hexdigest(),
    )


def make_service(root: Path, spec: Any) -> tuple[FixtureSubmissionService, ConfigurationSource]:
    source = ConfigurationSource(spec)
    return FixtureSubmissionService(root, "runtime.service", source), source


@pytest.mark.parametrize("revision", [1, 3])
def test_submit_validates_exact_project_revision_and_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, revision: int
) -> None:
    clock_reads = 0

    def observe_time() -> datetime:
        nonlocal clock_reads
        clock_reads += 1
        return _NOW

    monkeypatch.setattr(service_module, "_utc_now", observe_time)
    spec = spec_for_revision(revision)
    service, source = make_service(tmp_path, spec)

    saved = service.submit(request_for(spec))

    assert saved.request.scope == spec.scope
    assert saved.request.spec_sha256 == spec.digest
    assert saved.receipt.sequence == 1
    assert source.calls == [
        ("get_project_revision", (spec.project.project_id, revision)),
        ("get_snapshot", (spec.project.project_id, spec.snapshot.snapshot_id)),
    ]
    assert clock_reads == 1
    assert sorted(path.name for path in tmp_path.iterdir()) == ["submissions.sqlite"]


@pytest.mark.parametrize("payload", ["{}", "[]", "null"])
def test_opaque_or_non_object_spec_is_rejected_before_catalog_creation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, payload: str
) -> None:
    monkeypatch.setattr(service_module, "_utc_now", lambda: _NOW)
    spec = spec_for_revision()
    opaque = FixtureSubmissionRequest(
        test_only=True,
        submission_id="submission.opaque",
        runtime_id="runtime.service",
        actor_ref="actor.service",
        requested_at=_NOW,
        scope=spec.scope,
        spec_json=payload if payload.startswith("{") else "{}",
        spec_sha256=hashlib.sha256(
            (payload if payload.startswith("{") else "{}").encode()
        ).hexdigest(),
    )
    if payload != "{}":
        opaque = opaque.model_copy(update={"spec_json": payload})
    service, source = make_service(tmp_path, spec)

    with pytest.raises(FixtureSubmissionServiceInvalidInput):
        service.submit(opaque)

    assert not (tmp_path / "submissions.sqlite").exists()
    assert source.calls == []


def test_omitted_default_field_changes_canonical_full_spec_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service_module, "_utc_now", lambda: _NOW)
    spec = spec_for_revision()
    original = request_for(spec)
    values = json.loads(original.spec_json)
    values.pop("schema_version")
    spec_json = json.dumps(
        values, ensure_ascii=True, allow_nan=False, separators=(",", ":"), sort_keys=True
    )
    request = FixtureSubmissionRequest(
        test_only=True,
        submission_id=original.submission_id,
        runtime_id=original.runtime_id,
        actor_ref=original.actor_ref,
        requested_at=original.requested_at,
        scope=original.scope,
        spec_json=spec_json,
        spec_sha256=hashlib.sha256(spec_json.encode("ascii")).hexdigest(),
    )
    service, source = make_service(tmp_path, spec)

    with pytest.raises(FixtureSubmissionServiceInvalidInput):
        service.submit(request)

    assert not (tmp_path / "submissions.sqlite").exists()
    assert source.calls == []


def test_constructor_and_invalid_service_arguments_are_lazy(tmp_path: Path) -> None:
    spec = spec_for_revision()
    source = ConfigurationSource(spec)
    service = FixtureSubmissionService(tmp_path, "runtime.service", source)
    assert not (tmp_path / "submissions.sqlite").exists()

    with pytest.raises(FixtureSubmissionServiceInvalidInput):
        FixtureSubmissionService(tmp_path, "Bad Runtime", source)
    with pytest.raises(FixtureSubmissionServiceInvalidInput):
        service.get_submission("Bad ID")
    with pytest.raises(FixtureSubmissionServiceInvalidInput):
        service.list_submissions(limit=True)
    with pytest.raises(FixtureSubmissionServiceInvalidInput):
        service.list_submissions(
            cursor=FixtureSubmissionCursor(
                runtime_id="runtime.other", after_sequence=0, through_sequence=0
            )
        )
    escaped_cursor = FixtureSubmissionCursor(
        runtime_id="runtime.service", after_sequence=0, through_sequence=0
    ).model_copy(update={"after_sequence": "synthetic-cursor-marker"})
    with warnings.catch_warnings(record=True) as captured:
        warnings.simplefilter("always")
        with pytest.raises(FixtureSubmissionServiceInvalidInput):
            service.list_submissions(cursor=escaped_cursor)
    assert captured == []
    with pytest.raises(FixtureSubmissionServiceInvalidInput):
        service.submit(request_for(spec).model_copy(update={"runtime_id": "runtime.other"}))
    with pytest.raises(FixtureSubmissionServiceInvalidInput):
        service.submit(request_for(spec).model_copy(update={"actor_ref": "invalid actor"}))

    assert not (tmp_path / "submissions.sqlite").exists()
    assert source.calls == []


def test_escaped_request_payload_is_not_emitted_as_a_serializer_warning(
    tmp_path: Path,
) -> None:
    spec = spec_for_revision()
    source = ConfigurationSource(spec)
    service = FixtureSubmissionService(tmp_path, "runtime.service", source)
    marker = "synthetic-payload-marker"
    escaped = request_for(spec).model_copy(update={"spec_json": {"marker": marker}})

    with warnings.catch_warnings(record=True) as captured:
        warnings.simplefilter("always")
        with pytest.raises(FixtureSubmissionServiceInvalidInput):
            service.submit(escaped)

    assert captured == []
    assert marker not in repr(captured)
    assert not (tmp_path / "submissions.sqlite").exists()
    assert source.calls == []


@pytest.mark.parametrize("case", ["scope", "digest", "future-request"])
def test_structural_mismatch_and_future_times_do_not_create_catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    monkeypatch.setattr(service_module, "_utc_now", lambda: _NOW)
    spec = spec_for_revision()
    request = request_for(spec)
    if case == "scope":
        request = request.model_copy(
            update={
                "scope": RunScope(
                    project_id="project.other", task_id="task.other", run_id="run.other"
                )
            }
        )
    elif case == "digest":
        request = request.model_copy(update={"spec_sha256": "0" * 64})
    elif case == "future-request":
        request = request_for(spec, requested_at=_NOW + timedelta(seconds=1))
    service, source = make_service(tmp_path, spec)

    with pytest.raises(FixtureSubmissionServiceInvalidInput):
        service.submit(request)

    assert not (tmp_path / "submissions.sqlite").exists()
    assert source.calls == []


@pytest.mark.parametrize(
    "timestamp", ["attached_at", "evaluated_at", "report_created_at", "output"]
)
def test_future_runner_observation_times_are_rejected_before_catalog_creation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, timestamp: str
) -> None:
    monkeypatch.setattr(service_module, "_utc_now", lambda: _NOW)
    spec = spec_for_revision()
    future = _NOW + timedelta(days=1)
    if timestamp == "attached_at":
        spec = spec.model_copy(
            update={
                "attached_at": future,
                "evaluated_at": future + timedelta(seconds=1),
                "report_created_at": future + timedelta(seconds=2),
            }
        )
    elif timestamp == "evaluated_at":
        spec = spec.model_copy(
            update={"evaluated_at": future, "report_created_at": future + timedelta(seconds=1)}
        )
    elif timestamp == "report_created_at":
        spec = spec.model_copy(update={"report_created_at": future})
    else:
        output = spec.outputs[0].model_copy(
            update={"record": spec.outputs[0].record.model_copy(update={"created_at": future})}
        )
        spec = spec.model_copy(
            update={
                "outputs": (output,),
                "evaluated_at": future + timedelta(seconds=1),
                "report_created_at": future + timedelta(seconds=2),
            }
        )
    service, source = make_service(tmp_path, spec)

    with pytest.raises(FixtureSubmissionServiceInvalidInput):
        service.submit(request_for(spec))

    assert not (tmp_path / "submissions.sqlite").exists()
    assert source.calls == []


def test_exact_retry_skips_clock_and_configuration_even_after_clock_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = spec_for_revision()
    service, source = make_service(tmp_path, spec)
    request = request_for(spec, requested_at=_NOW + timedelta(days=2))
    monkeypatch.setattr(service_module, "_utc_now", lambda: _NOW + timedelta(days=3))
    original = service.submit(request)
    assert source.calls

    source.calls.clear()
    source.failure = RuntimeError("configuration is unavailable")
    monkeypatch.setattr(
        service_module,
        "_utc_now",
        lambda: (_ for _ in ()).throw(AssertionError("exact retry read the clock")),
    )
    assert service.submit(request) == original
    assert source.calls == []


def test_changed_existing_identity_conflicts_before_clock_or_source_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = spec_for_revision()
    service, source = make_service(tmp_path, spec)
    monkeypatch.setattr(service_module, "_utc_now", lambda: _NOW)
    original = request_for(spec)
    service.submit(original)
    source.calls.clear()
    changed = original.model_copy(update={"actor_ref": "actor.changed"})
    monkeypatch.setattr(
        service_module,
        "_utc_now",
        lambda: (_ for _ in ()).throw(AssertionError("changed retry read the clock")),
    )

    with pytest.raises(SubmissionConflict):
        service.submit(changed)
    assert source.calls == []


def test_project_task_scope_conflict_is_preserved_from_catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service_module, "_utc_now", lambda: _NOW)
    spec = spec_for_revision()
    service, _source = make_service(tmp_path, spec)
    service.submit(request_for(spec))

    with pytest.raises(SubmissionConflict):
        service.submit(request_for(spec, submission_id="submission.other"))


def test_configuration_mismatch_or_missing_source_refuses_new_catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service_module, "_utc_now", lambda: _NOW)
    spec = spec_for_revision()
    source = ConfigurationSource(spec)
    source.projects.clear()
    service = FixtureSubmissionService(tmp_path, "runtime.service", source)

    with pytest.raises(FixtureSubmissionServiceConfigurationError):
        service.submit(request_for(spec))

    assert source.calls == [
        ("get_project_revision", (spec.project.project_id, spec.project.config_revision))
    ]
    assert not (tmp_path / "submissions.sqlite").exists()


@pytest.mark.parametrize("record", ["project", "snapshot"])
def test_unequal_selected_configuration_refuses_new_catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, record: str
) -> None:
    monkeypatch.setattr(service_module, "_utc_now", lambda: _NOW)
    spec = spec_for_revision()
    source = ConfigurationSource(spec)
    if record == "project":
        source.projects[(spec.project.project_id, spec.project.config_revision)] = (
            spec.project.model_copy(update={"name": "different"})
        )
    else:
        source.snapshots[(spec.project.project_id, spec.snapshot.snapshot_id)] = (
            spec.snapshot.model_copy(
                update={"created_at": spec.snapshot.created_at + timedelta(seconds=1)}
            )
        )
    service = FixtureSubmissionService(tmp_path, "runtime.service", source)

    with pytest.raises(FixtureSubmissionServiceConfigurationError):
        service.submit(request_for(spec))

    assert len(source.calls) == 2
    assert not (tmp_path / "submissions.sqlite").exists()


def test_malformed_escaped_source_model_is_revalidated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service_module, "_utc_now", lambda: _NOW)
    spec = spec_for_revision()
    source = ConfigurationSource(spec)
    source.projects[(spec.project.project_id, spec.project.config_revision)] = (
        spec.project.model_copy(update={"name": ""})
    )
    service = FixtureSubmissionService(tmp_path, "runtime.service", source)

    with pytest.raises(FixtureSubmissionServiceConfigurationError):
        service.submit(request_for(spec))

    assert not (tmp_path / "submissions.sqlite").exists()


def test_configuration_storage_error_passes_through_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service_module, "_utc_now", lambda: _NOW)
    spec = spec_for_revision()
    source = ConfigurationSource(spec)
    failure = StorageUnavailable("source is busy")
    source.failure = failure
    service = FixtureSubmissionService(tmp_path, "runtime.service", source)

    with pytest.raises(StorageUnavailable) as captured:
        service.submit(request_for(spec))

    assert captured.value is failure
    assert not (tmp_path / "submissions.sqlite").exists()


def test_direct_catalog_entry_can_be_acknowledged_without_validation_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service_module, "_utc_now", lambda: (_ for _ in ()).throw(AssertionError()))
    spec = spec_for_revision()
    request = request_for(spec)
    original = SQLiteFixtureSubmissionStore(
        tmp_path / "submissions.sqlite", "runtime.service"
    ).register(request)
    source = ConfigurationSource(spec)
    source.failure = RuntimeError("source must not be read")
    service = FixtureSubmissionService(tmp_path, "runtime.service", source)

    assert service.submit(request) == original
    assert service.get_submission(request.submission_id) == original
    page = service.list_submissions()
    assert page.summaries[0].receipt == original.receipt
    assert not hasattr(page.summaries[0], "spec_json")
    assert source.calls == []
    assert not hasattr(original, "validated")


def test_inspection_is_opaque_and_may_provision_empty_catalog(tmp_path: Path) -> None:
    spec = spec_for_revision()
    source = ConfigurationSource(spec)
    service = FixtureSubmissionService(tmp_path, "runtime.service", source)

    assert service.get_submission("submission.missing") is None
    page = service.list_submissions(limit=1)

    assert page.summaries == ()
    assert page.runtime_id == "runtime.service"
    assert source.calls == []
    assert sorted(path.name for path in tmp_path.iterdir()) == ["submissions.sqlite"]


def test_existing_safe_empty_catalog_can_retry_after_configuration_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service_module, "_utc_now", lambda: _NOW)
    catalog = tmp_path / "submissions.sqlite"
    catalog.touch(mode=0o600)
    spec = spec_for_revision()
    source = ConfigurationSource(spec)
    source.projects.clear()
    service = FixtureSubmissionService(tmp_path, "runtime.service", source)
    request = request_for(spec)

    with pytest.raises(FixtureSubmissionServiceConfigurationError):
        service.submit(request)
    assert (tmp_path / "submissions.sqlite").is_file()

    source.projects[(spec.project.project_id, spec.project.config_revision)] = spec.project
    saved = service.submit(request)
    assert saved.receipt.sequence == 1


def test_permissive_umask_still_creates_mode_0600_catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service_module, "_utc_now", lambda: _NOW)
    spec = spec_for_revision()
    service, _source = make_service(tmp_path, spec)
    original_umask = os.umask(0)
    try:
        service.list_submissions()
    finally:
        os.umask(original_umask)
    assert stat.S_IMODE((tmp_path / "submissions.sqlite").stat().st_mode) == 0o600


def test_catalog_symlink_mode_replacement_and_disappearance_are_refused(
    tmp_path: Path,
) -> None:
    spec = spec_for_revision()
    service, _source = make_service(tmp_path, spec)
    service.list_submissions()
    catalog = tmp_path / "submissions.sqlite"
    saved_mode = stat.S_IMODE(catalog.stat().st_mode)

    catalog.chmod(0o622)
    with pytest.raises(FixtureSubmissionServicePathError):
        service.get_submission("submission.missing")
    catalog.chmod(saved_mode)

    moved = tmp_path / "moved.sqlite"
    catalog.rename(moved)
    with pytest.raises(FixtureSubmissionServicePathError):
        service.get_submission("submission.missing")

    catalog.touch(mode=0o600)
    with pytest.raises(FixtureSubmissionServicePathError):
        service.get_submission("submission.missing")

    fresh_root = tmp_path / "fresh"
    fresh_root.mkdir()
    fresh_root.chmod(0o700)
    (fresh_root / "real.sqlite").touch()
    (fresh_root / "submissions.sqlite").symlink_to(fresh_root / "real.sqlite")
    fresh, _source2 = make_service(fresh_root, spec)
    with pytest.raises(FixtureSubmissionServicePathError):
        fresh.list_submissions()


def test_nonregular_catalog_and_wrong_uid_catalog_are_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory_root = tmp_path / "directory-catalog"
    directory_root.mkdir()
    directory_root.chmod(0o700)
    (directory_root / "submissions.sqlite").mkdir(mode=0o700)
    directory_service, _source = make_service(directory_root, spec_for_revision())
    with pytest.raises(FixtureSubmissionServicePathError):
        directory_service.list_submissions()

    uid_root = tmp_path / "uid-catalog"
    uid_root.mkdir()
    uid_root.chmod(0o700)
    uid_service, _source2 = make_service(uid_root, spec_for_revision())
    uid_service.list_submissions()
    catalog = uid_root / "submissions.sqlite"
    original_lstat = Path.lstat

    def wrong_catalog_owner(path: Path) -> os.stat_result:
        result = original_lstat(path)
        if path == catalog:
            values = list(result)
            values[4] = os.getuid() + 1
            return os.stat_result(values)
        return result

    monkeypatch.setattr(Path, "lstat", wrong_catalog_owner)
    with pytest.raises(FixtureSubmissionServicePathError):
        uid_service.get_submission("submission.missing")


def test_unsafe_or_symlink_root_is_refused(tmp_path: Path) -> None:
    unsafe = tmp_path / "unsafe-root"
    unsafe.mkdir()
    unsafe.chmod(0o770)
    with pytest.raises(FixtureSubmissionServicePathError):
        FixtureSubmissionService(
            unsafe, "runtime.service", ConfigurationSource(spec_for_revision())
        )
    unsafe.chmod(0o700)

    link = tmp_path / "root-link"
    link.symlink_to(unsafe, target_is_directory=True)
    with pytest.raises(FixtureSubmissionServicePathError):
        FixtureSubmissionService(link, "runtime.service", ConfigurationSource(spec_for_revision()))


def test_root_with_wrong_uid_or_noncanonical_path_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "uid-root"
    root.mkdir()
    root.chmod(0o700)
    original_lstat = Path.lstat

    def wrong_root_owner(path: Path) -> os.stat_result:
        result = original_lstat(path)
        if path == root:
            values = list(result)
            values[4] = os.getuid() + 1
            return os.stat_result(values)
        return result

    monkeypatch.setattr(Path, "lstat", wrong_root_owner)
    with pytest.raises(FixtureSubmissionServicePathError):
        FixtureSubmissionService(root, "runtime.service", ConfigurationSource(spec_for_revision()))
    monkeypatch.setattr(Path, "lstat", original_lstat)

    with pytest.raises(FixtureSubmissionServicePathError):
        FixtureSubmissionService(
            root / ".." / "uid-root", "runtime.service", ConfigurationSource(spec_for_revision())
        )


def test_disappearing_root_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "disappearing"
    root.mkdir()
    root.chmod(0o700)
    service, _source = make_service(root, spec_for_revision())
    moved = tmp_path / "disappeared"
    root.rename(moved)

    with pytest.raises(FixtureSubmissionServicePathError):
        service.list_submissions()


@pytest.mark.parametrize("replace_root", [False, True])
def test_root_or_catalog_replacement_during_source_reads_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, replace_root: bool
) -> None:
    monkeypatch.setattr(service_module, "_utc_now", lambda: _NOW)
    spec = spec_for_revision()
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    service, source = make_service(root, spec)
    service.get_submission("submission.prime")
    catalog = root / "submissions.sqlite"
    moved_path = root / "old-submissions.sqlite"
    original_project_read = source.get_project_revision
    original_snapshot_read = source.get_snapshot

    def replace_during_project_read(project_id: str, revision: int) -> ProjectDefinition | None:
        result = original_project_read(project_id, revision)
        if not replace_root:
            catalog.rename(moved_path)
            catalog.touch(mode=0o600)
        return result

    def replace_during_snapshot_read(
        project_id: str, snapshot_id: str
    ) -> ConfigurationSnapshot | None:
        result = original_snapshot_read(project_id, snapshot_id)
        if replace_root:
            old_root = tmp_path / "old-root"
            root.rename(old_root)
            root.mkdir(mode=0o700)
        return result

    source.get_project_revision = replace_during_project_read  # type: ignore[method-assign]
    source.get_snapshot = replace_during_snapshot_read  # type: ignore[method-assign]

    with pytest.raises(FixtureSubmissionServicePathError):
        service.submit(request_for(spec, submission_id="submission.during-source"))

    if not replace_root:
        reopened = SQLiteFixtureSubmissionStore(catalog, "runtime.service")
        assert reopened.list_submissions().through_sequence == 0
    else:
        assert (root / "submissions.sqlite").exists() is False


def test_root_replacement_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    root.chmod(0o700)
    service, _source = make_service(root, spec_for_revision())
    moved = tmp_path / "moved-root"
    root.rename(moved)
    root.mkdir()
    root.chmod(0o700)

    with pytest.raises(FixtureSubmissionServicePathError):
        service.list_submissions()


def test_foreign_and_busy_catalog_fail_with_original_storage_errors(
    tmp_path: Path,
) -> None:
    foreign_root = tmp_path / "foreign"
    foreign_root.mkdir()
    foreign_root.chmod(0o700)
    foreign = sqlite3.connect(foreign_root / "submissions.sqlite")
    foreign.execute("PRAGMA application_id=1234")
    foreign.commit()
    foreign.close()
    foreign_service, _source = make_service(foreign_root, spec_for_revision())
    with pytest.raises(UnsupportedStorageFormat):
        foreign_service.list_submissions()

    busy_root = tmp_path / "busy"
    busy_root.mkdir()
    busy_root.chmod(0o700)
    busy_service, _source2 = make_service(busy_root, spec_for_revision())
    busy_service.list_submissions()
    blocker = sqlite3.connect(busy_root / "submissions.sqlite", isolation_level=None)
    blocker.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(StorageUnavailable):
            busy_service.submit(request_for(spec_for_revision()))
    finally:
        blocker.rollback()
        blocker.close()


def test_concurrent_identical_facade_calls_return_one_original_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service_module, "_utc_now", lambda: _NOW)
    spec = spec_for_revision()
    request = request_for(spec)
    barrier = threading.Barrier(2)
    source = ConfigurationSource(spec)
    original_read = source.get_project_revision

    def synchronized_read(project_id: str, revision: int) -> ProjectDefinition | None:
        result = original_read(project_id, revision)
        barrier.wait(timeout=10)
        return result

    source.get_project_revision = synchronized_read  # type: ignore[method-assign]
    services = (
        FixtureSubmissionService(tmp_path, "runtime.service", source),
        FixtureSubmissionService(tmp_path, "runtime.service", source),
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda item: item.submit(request), services))
    assert results[0] == results[1]
    assert results[0].receipt.sequence == 1
    store = SQLiteFixtureSubmissionStore(tmp_path / "submissions.sqlite", "runtime.service")
    assert store.list_submissions().through_sequence == 1
