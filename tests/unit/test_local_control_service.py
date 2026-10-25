from __future__ import annotations

import os
import signal
import sqlite3
import stat
import subprocess
import time
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import NoReturn

import pytest

from agent_harness.contracts import (
    ConfigurationSnapshot,
    GlobalInstructionBundle,
    ProjectDefinition,
)
from agent_harness.contracts.runtime import RuntimeCommand
from agent_harness.control_plane import local_service
from agent_harness.control_plane.local_service import (
    LocalControlService,
    LocalControlServiceInvalidInput,
    LocalControlServicePathError,
)
from agent_harness.runtime.empty_owner import _validate_root
from agent_harness.state.interfaces import (
    ProjectRevisionConflict,
    SaveResult,
    StorageUnavailable,
)
from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore


def project(revision: int = 1, name: str = "Alpha") -> ProjectDefinition:
    return ProjectDefinition(
        project_id="project.alpha",
        config_revision=revision,
        name=name,
        workspace_ref="workspace:alpha",
        project_type="test",
        instructions="instructions",
    )


def snapshot(
    value: ProjectDefinition, snapshot_id: str = "snapshot.alpha"
) -> ConfigurationSnapshot:
    return ConfigurationSnapshot(
        snapshot_id=snapshot_id,
        created_at=datetime(2026, 10, 25, 8, tzinfo=UTC),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.default", revision=1, text="global instructions"
        ),
        project=value,
    )


def command(command_id: str, operation: str, generation: int) -> RuntimeCommand:
    now = datetime.now(UTC)
    return RuntimeCommand.model_validate(
        {
            "command_id": command_id,
            "runtime_id": "runtime.test",
            "actor_ref": "actor.test",
            "operation": operation,
            "target_generation": generation,
            "requested_at": now,
            "deadline": now + timedelta(seconds=20),
        }
    )


def cleanup(service: LocalControlService) -> None:
    controller = service._runtime
    if controller is None:
        return
    try:
        head = controller.inspect().head
        if head.owner is not None and head.owner.state not in ("STOPPED", "FAILED"):
            controller.stop(
                command("command.service.cleanup", "STOP", head.owner.identity.generation)
            )
    except Exception:
        for child in controller._children:
            if child.poll() is None:
                child.send_signal(signal.SIGTERM)
    for child in controller._children:
        try:
            child.wait(timeout=2)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=2)


@pytest.fixture
def service(tmp_path: Path) -> Generator[LocalControlService]:
    instance = LocalControlService(tmp_path, "runtime.test")
    yield instance
    cleanup(instance)


def test_constructor_is_lazy_and_config_round_trips_around_real_runtime(
    service: LocalControlService, tmp_path: Path
) -> None:
    assert service._configuration is None
    assert service._runtime is None
    assert not (tmp_path / "configuration.sqlite").exists()
    assert not (tmp_path / "runtime-control.sqlite").exists()

    first = project()
    assert service.save_project_revision(first, None) is SaveResult.CREATED
    first_snapshot = snapshot(first)
    assert service.save_snapshot(first_snapshot) is SaveResult.CREATED
    assert service.get_project_revision("project.alpha", 1) == first
    assert service.get_latest_project("project.alpha") == first
    assert service.get_snapshot("project.alpha", "snapshot.alpha") == first_snapshot
    config_store = service._configuration
    assert config_store is not None
    assert service._configuration is config_store
    assert service._runtime is None

    reopened = LocalControlService(tmp_path, "runtime.test")
    assert reopened.get_project_revision("project.alpha", 1) == first
    assert reopened.get_snapshot("project.alpha", "snapshot.alpha") == first_snapshot

    started = service.runtime_start(command("command.service.start", "START", 0))
    assert started.command.outcome == "SUCCEEDED"
    assert service._runtime is not None
    runtime_controller = service._runtime
    inspection = service.runtime_inspect()
    assert inspection.head.owner is not None
    assert inspection.head.owner.state == "RUNNING"

    second = project(2, "Beta")
    assert service.save_project_revision(second, 1) is SaveResult.CREATED
    second_snapshot = snapshot(second, "snapshot.beta")
    assert service.save_snapshot(second_snapshot) is SaveResult.CREATED
    assert service.get_latest_project("project.alpha") == second
    assert service.get_snapshot("project.alpha", "snapshot.beta") == second_snapshot
    assert service._configuration is config_store
    assert service._runtime is runtime_controller

    stopped = service.runtime_stop(command("command.service.stop", "STOP", 1))
    assert stopped.command.outcome == "SUCCEEDED"
    assert stopped.inspection.head.owner is not None
    assert stopped.inspection.head.owner.state == "STOPPED"

    third = project(3, "Gamma")
    assert service.save_project_revision(third, 2) is SaveResult.CREATED
    assert service.get_project_revision("project.alpha", 1) == first
    assert service.get_latest_project("project.alpha") == third
    assert service._configuration is config_store
    assert service._runtime is runtime_controller


def test_exact_revision_retry_cas_and_snapshot_linkage(service: LocalControlService) -> None:
    first = project()
    assert service.save_project_revision(first, None) is SaveResult.CREATED
    assert service.save_snapshot(snapshot(first)) is SaveResult.CREATED
    second = project(2, "Second")
    assert service.save_project_revision(second, 1) is SaveResult.CREATED
    assert service.save_project_revision(first, None) is SaveResult.UNCHANGED
    with pytest.raises(ProjectRevisionConflict):
        service.save_project_revision(project(name="different"), None)
    with pytest.raises(ProjectRevisionConflict):
        service.save_project_revision(project(3), 1)
    stored_snapshot = service.get_snapshot("project.alpha", "snapshot.alpha")
    assert stored_snapshot is not None and stored_snapshot.project == first


def test_configuration_does_not_open_foreign_or_busy_runtime_journal(
    service: LocalControlService, tmp_path: Path
) -> None:
    journal = tmp_path / "runtime-control.sqlite"
    journal.write_bytes(b"foreign runtime bytes")
    value = project()
    assert service.save_project_revision(value, None) is SaveResult.CREATED
    assert journal.read_bytes() == b"foreign runtime bytes"
    assert service._runtime is None

    journal.unlink()
    runtime_store = SQLiteRuntimeControlStore(journal, "runtime.test")
    connection = sqlite3.connect(journal, timeout=0.1, isolation_level=None)
    connection.execute("BEGIN IMMEDIATE")
    try:
        assert service.save_project_revision(project(2, "Second"), 1) is SaveResult.CREATED
        assert service._runtime is None
    finally:
        connection.rollback()
        connection.close()
    assert runtime_store.get_head().last_generation == 0


def test_runtime_does_not_open_foreign_or_busy_configuration_file(
    service: LocalControlService, tmp_path: Path
) -> None:
    config = tmp_path / "configuration.sqlite"
    config.write_bytes(b"preserve foreign configuration bytes")
    started = service.runtime_start(command("command.foreign.config.start", "START", 0))
    assert started.command.outcome == "SUCCEEDED"
    assert config.read_bytes() == b"preserve foreign configuration bytes"
    assert service._configuration is None
    stopped = service.runtime_stop(command("command.foreign.config.stop", "STOP", 1))
    assert stopped.command.outcome == "SUCCEEDED"
    assert service._configuration is None


def test_runtime_works_while_cached_configuration_store_is_busy(
    service: LocalControlService, tmp_path: Path
) -> None:
    assert service.save_project_revision(project(), None) is SaveResult.CREATED
    config_store = service._configuration
    assert config_store is not None
    connection = sqlite3.connect(tmp_path / "configuration.sqlite", isolation_level=None)
    connection.execute("BEGIN IMMEDIATE")
    try:
        started = service.runtime_start(command("command.busy.config.start", "START", 0))
        assert started.command.outcome == "SUCCEEDED"
        stopped = service.runtime_stop(command("command.busy.config.stop", "STOP", 1))
        assert stopped.command.outcome == "SUCCEEDED"
        assert service._configuration is config_store
    finally:
        connection.rollback()
        connection.close()


def test_configuration_returns_backend_busy_error_after_fifty_ms(
    service: LocalControlService, tmp_path: Path
) -> None:
    assert service.save_project_revision(project(), None) is SaveResult.CREATED
    assert service._configuration is not None
    assert service._configuration._timeout == 0.05
    connection = sqlite3.connect(tmp_path / "configuration.sqlite", isolation_level=None)
    connection.execute("BEGIN IMMEDIATE")
    began = time.monotonic()
    try:
        with pytest.raises(StorageUnavailable):
            service.save_project_revision(project(2, "Second"), 1)
    finally:
        connection.rollback()
        connection.close()
    assert time.monotonic() - began < 1


def test_invalid_and_escaped_inputs_fail_before_configuration_creation(
    service: LocalControlService, tmp_path: Path
) -> None:
    path = tmp_path / "configuration.sqlite"
    escaped_project = project().model_copy(update={"config_revision": True})
    with pytest.raises(LocalControlServiceInvalidInput):
        service.save_project_revision(escaped_project, None)
    with pytest.raises(LocalControlServiceInvalidInput):
        service.save_project_revision(project(), True)
    with pytest.raises(LocalControlServiceInvalidInput):
        service.save_project_revision(project(), 0)
    with pytest.raises(LocalControlServiceInvalidInput):
        service.get_latest_project("Bad/Id")
    with pytest.raises(LocalControlServiceInvalidInput):
        service.get_project_revision("project.alpha", True)
    with pytest.raises(LocalControlServiceInvalidInput):
        service.get_snapshot("project.alpha", "")
    assert not path.exists()
    assert service._configuration is None


def test_invalid_snapshot_and_runtime_command_fail_before_their_store_creation(
    service: LocalControlService, tmp_path: Path
) -> None:
    escaped_snapshot = snapshot(project()).model_copy(
        update={"project": project().model_copy(update={"config_revision": False})}
    )
    with pytest.raises(LocalControlServiceInvalidInput):
        service.save_snapshot(escaped_snapshot)
    with pytest.raises(LocalControlServiceInvalidInput):
        service.runtime_start(
            command("command.wrong.runtime", "START", 0).model_copy(
                update={"runtime_id": "runtime.other"}
            )
        )
    with pytest.raises(LocalControlServiceInvalidInput):
        service.runtime_start(command("command.wrong.operation", "STOP", 1))
    assert service._configuration is None
    assert service._runtime is None
    assert not (tmp_path / "configuration.sqlite").exists()
    assert not (tmp_path / "runtime-control.sqlite").exists()


def test_invalid_runtime_id_is_rejected_in_constructor_without_database(tmp_path: Path) -> None:
    with pytest.raises(LocalControlServiceInvalidInput):
        LocalControlService(tmp_path, "Bad/Runtime")
    assert not (tmp_path / "configuration.sqlite").exists()
    assert not (tmp_path / "runtime-control.sqlite").exists()


def test_constructor_does_not_construct_either_backend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*args: object, **kwargs: object) -> NoReturn:
        raise AssertionError("backend constructor was called")

    monkeypatch.setattr(local_service, "SQLiteConfigurationStore", forbidden)
    monkeypatch.setattr(local_service, "EmptyOwnerController", forbidden)
    instance = LocalControlService(tmp_path, "runtime.test")
    assert instance._configuration is None
    assert instance._runtime is None
    assert tuple(tmp_path.iterdir()) == ()


def test_permissive_umask_still_creates_configuration_mode_0600(tmp_path: Path) -> None:
    old_umask = os.umask(0)
    try:
        service = LocalControlService(tmp_path, "runtime.test")
        assert service.save_project_revision(project(), None) is SaveResult.CREATED
        mode = stat.S_IMODE((tmp_path / "configuration.sqlite").stat().st_mode)
        assert mode == 0o600
    finally:
        os.umask(old_umask)


@pytest.mark.parametrize("unsafe_kind", ["symlink", "directory", "writable"])
def test_unsafe_configuration_path_is_refused_without_repair(
    tmp_path: Path, unsafe_kind: str
) -> None:
    service = LocalControlService(tmp_path, "runtime.test")
    path = tmp_path / "configuration.sqlite"
    outside = tmp_path.parent / f"{tmp_path.name}.outside"
    outside.write_bytes(b"outside bytes")
    try:
        if unsafe_kind == "symlink":
            path.symlink_to(outside)
            old_mode = stat.S_IMODE(outside.stat().st_mode)
        elif unsafe_kind == "directory":
            path.mkdir()
            old_mode = stat.S_IMODE(path.stat().st_mode)
        else:
            path.write_bytes(b"preserve unsafe bytes")
            path.chmod(0o620)
            old_mode = stat.S_IMODE(path.stat().st_mode)
        with pytest.raises(LocalControlServicePathError):
            service.get_latest_project("project.alpha")
        if unsafe_kind == "symlink":
            assert path.is_symlink()
            assert outside.read_bytes() == b"outside bytes"
            assert stat.S_IMODE(outside.stat().st_mode) == old_mode
        elif unsafe_kind == "directory":
            assert path.is_dir()
            assert stat.S_IMODE(path.stat().st_mode) == old_mode
        else:
            assert path.read_bytes() == b"preserve unsafe bytes"
            assert stat.S_IMODE(path.stat().st_mode) == old_mode
    finally:
        outside.unlink(missing_ok=True)


def test_other_owner_configuration_file_is_refused_without_mutation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = LocalControlService(tmp_path, "runtime.test")
    path = tmp_path / "configuration.sqlite"
    path.write_bytes(b"foreign owner bytes")
    original_lstat = Path.lstat

    def foreign_owner(candidate: Path) -> os.stat_result | SimpleNamespace:
        result = original_lstat(candidate)
        if candidate == path:
            return SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_uid=os.getuid() + 1)
        return result

    monkeypatch.setattr(Path, "lstat", foreign_owner)
    with pytest.raises(LocalControlServicePathError):
        service.get_latest_project("project.alpha")
    assert path.read_bytes() == b"foreign owner bytes"
    assert service._configuration is None


def test_root_replacement_and_disappearance_are_typed_and_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "root"
    root.mkdir(mode=0o700)
    service = LocalControlService(root, "runtime.test")
    root.rename(tmp_path / "root.old")
    root.mkdir(mode=0o700)
    with pytest.raises(LocalControlServicePathError):
        service.get_latest_project("project.alpha")
    assert not (root / "configuration.sqlite").exists()

    disappearing = tmp_path / "disappearing"
    disappearing.mkdir(mode=0o700)
    original = _validate_root

    def validate_then_remove(path: Path) -> None:
        original(path)
        if path == disappearing:
            path.rmdir()

    monkeypatch.setattr(local_service, "_validate_root", validate_then_remove)
    with pytest.raises(LocalControlServicePathError) as raised:
        LocalControlService(disappearing, "runtime.test")
    assert isinstance(raised.value.__cause__, OSError)
    assert not disappearing.exists()


def test_root_permission_change_is_refused_before_configuration_io(tmp_path: Path) -> None:
    root = tmp_path / "unsafe-root"
    root.mkdir(mode=0o700)
    service = LocalControlService(root, "runtime.test")
    root.chmod(0o770)
    with pytest.raises(LocalControlServicePathError):
        service.get_latest_project("project.alpha")
    assert not (root / "configuration.sqlite").exists()


def test_missing_reads_provision_only_configuration_store(service: LocalControlService) -> None:
    assert service.get_project_revision("project.alpha", 1) is None
    assert service.get_snapshot("project.alpha", "snapshot.missing") is None
    assert service._configuration is not None
    assert service._runtime is None
