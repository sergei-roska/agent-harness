"""API-level status of originals parked by a real owner crash and a real restart (R with T).

A real child owner process dies after dispatch has begun, the API starts generation 2 through the
retained-history gate, and every status read reports UNRESOLVED. A cancellation request for the
parked original is a claim: it reports UNRESOLVED and changes no execution fact.
"""

from __future__ import annotations

import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from test_fixture_api import API, WRITE, create_project, make_client, submit, tree, wait_for
from test_fixture_restart import _PARKING_CRASH, _PARKING_WINDOWS

from agent_harness.contracts.runtime import RuntimeCommand
from agent_harness.control_plane.fixture_root import FIXTURE_RUNTIME_ID
from agent_harness.control_plane.fixture_service import FixtureApplicationService
from agent_harness.runtime.fixture_task_resources import open_existing_fixture_task_resources
from agent_harness.state.runtime_control import (
    RegisterCommand,
    RuntimeControlStoreConflict,
    RuntimeControlWriteRequest,
)
from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore
from agent_harness.state.tasks import TaskKey


def _register_start(root: Path) -> str:
    store = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", FIXTURE_RUNTIME_ID, mode="FIXTURE_DISPATCH"
    )
    now = datetime.now(UTC)
    command = RuntimeCommand(
        command_id="command.crash.start",
        runtime_id=FIXTURE_RUNTIME_ID,
        actor_ref="actor.test",
        operation="START",
        target_generation=0,
        requested_at=now,
        deadline=now + timedelta(seconds=120),
    )
    for attempt in range(50):
        try:
            store.apply(
                RuntimeControlWriteRequest(
                    write_id=f"write.crash.{attempt}",
                    runtime_id=FIXTURE_RUNTIME_ID,
                    expected_revision=store.get_head().revision,
                    operation=RegisterCommand(command=command),
                )
            )
            return command.command_id
        except RuntimeControlStoreConflict:
            continue
    raise AssertionError("the START command could not be registered")


def _crash_owner(root: Path, window: str) -> None:
    command_id = _register_start(root)
    process = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-c",
            _PARKING_CRASH,
            str(root),
            FIXTURE_RUNTIME_ID,
            command_id,
            window,
        ],
        env={},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        assert process.wait(60) == -9
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def _execution_facts(service: FixtureApplicationService, submission_id: str) -> dict[str, Any]:
    """Intents, observations and the retained Task, Run and invocation of one original."""
    resources = service._resources
    facts: dict[str, Any] = {
        "intents": resources.intents.list_intents().summaries,
        "observations": resources.observations.list_observations().summaries,
    }
    stored = resources.submissions.get_submission(submission_id)
    assert stored is not None
    with resources.preparer.read_existing(stored) as prepared:
        spec = prepared.spec
        try:
            task_resources = open_existing_fixture_task_resources(prepared, fixture_test_only=True)
        except Exception:
            facts["task_stores"] = None
            return facts
        key = TaskKey(project_id=spec.task.project_id, task_id=spec.task.task_id)
        facts["task"] = task_resources.tasks.get_task(key)
        facts["run"] = task_resources.runs.get_run_bundle(spec.scope)
        facts["invocation"] = task_resources.invocations.get_invocation_for_attempt(
            spec.scope, spec.run.attempts[0].attempt_id
        )
    return facts


@pytest.mark.parametrize("window", list(_PARKING_WINDOWS))
def test_original_parked_by_a_real_restart_reads_unresolved_and_cancel_changes_no_fact(
    tmp_path: Path, window: str
) -> None:
    root = tmp_path / "fixture-root"
    with make_client(root) as client:
        project_id = create_project(client)["project_id"]
        submission_id = submit(client, project_id).json()["submission"]["submission_id"]
        url = f"{API}/projects/{project_id}/tasks/{submission_id}"
        service: FixtureApplicationService = client.app.state.fixture_service  # type: ignore[attr-defined]

        _crash_owner(root, window)
        crashed = client.get(url).json()["status"]["status"]

        try:
            started = client.post(f"{API}/runtime/start", json={}, headers=WRITE)
            assert started.status_code in (200, 202), started.text
            wait_for(
                lambda: (
                    client.get(f"{API}/runtime").json()["generation"] == 2
                    and client.get(f"{API}/runtime").json()["state"] == "RUNNING"
                    and client.get(f"{API}/runtime").json()["process"] == "MATCH"
                )
            )

            detail = client.get(url).json()
            listing = client.get(f"{API}/projects/{project_id}/tasks").json()["tasks"]
            facts_before = _execution_facts(service, submission_id)
            cancelled = client.post(f"{url}/cancel", json={}, headers=WRITE)
            again = client.post(f"{url}/cancel", json={}, headers=WRITE)
            after_detail = client.get(url).json()
            after_listing = client.get(f"{API}/projects/{project_id}/tasks").json()["tasks"]
            facts_after = _execution_facts(service, submission_id)
        finally:
            client.post(f"{API}/runtime/stop", json={}, headers=WRITE)
            wait_for(lambda: client.get(f"{API}/runtime").json()["process"] == "ABSENT")

    assert crashed == "UNRESOLVED"
    assert detail["status"]["status"] == "UNRESOLVED"
    assert detail["status"]["verified"] is True
    assert detail["status"]["cancellation"] is None
    assert detail["dispatch"]["intent"]["owner_generation"] == 1
    assert detail["result"] is None and detail["evaluation"] is None
    assert [row["status"] for row in listing] == ["UNRESOLVED"]
    assert listing[0]["cancellation"] is None
    invocation_phase, task_state = _PARKING_WINDOWS[window]
    assert detail["task"]["task_state"] == task_state
    assert detail["task"]["invocation_phase"] == invocation_phase

    assert cancelled.status_code == 202 and cancelled.json()["created"] is True
    assert again.status_code == 200 and again.json()["created"] is False
    for status in (
        cancelled.json()["task"]["status"],
        again.json()["task"]["status"],
        after_detail["status"],
    ):
        assert status["status"] == "UNRESOLVED"
        assert status["cancellation"] == "UNRESOLVED"
        assert status["cancellation_read"] == "REQUESTED"
        assert status["verified"] is True
    assert [row["status"] for row in after_listing] == ["UNRESOLVED"]
    assert after_listing[0]["cancellation"] == "UNRESOLVED"
    assert facts_after == facts_before
    assert after_detail["task"] == detail["task"]


_ZERO_LENGTH_WINDOWS = [
    "zero_length_execution_database",
    "zero_length_invocation_database",
    "zero_length_artifact_database",
    "zero_length_task_database",
]


def _state_directory(service: FixtureApplicationService, submission_id: str) -> Path:
    stored = service._resources.submissions.get_submission(submission_id)
    assert stored is not None
    with service._resources.preparer.read_existing(stored) as prepared:
        directory: Path = prepared.state_directory
        return directory


@pytest.mark.parametrize("window", _ZERO_LENGTH_WINDOWS)
def test_zero_length_shape_the_gate_accepts_reads_unresolved_without_touching_a_file(
    tmp_path: Path, window: str
) -> None:
    root = tmp_path / "fixture-root"
    with make_client(root) as client:
        project_id = create_project(client)["project_id"]
        submission_id = submit(client, project_id).json()["submission"]["submission_id"]
        service: FixtureApplicationService = client.app.state.fixture_service  # type: ignore[attr-defined]
        _crash_owner(root, window)
        before = tree(root)

        detail = client.get(f"{API}/projects/{project_id}/tasks/{submission_id}").json()
        listing = client.get(f"{API}/projects/{project_id}/tasks").json()["tasks"]

        assert tree(root) == before
        assert _state_directory(service, submission_id).is_dir()

    assert detail["status"]["status"] == "UNRESOLVED"
    assert detail["status"]["verified"] is True
    assert [row["status"] for row in listing] == ["UNRESOLVED"]


def _garbage_predecessor(directory: Path) -> None:
    (directory / "invocations.sqlite").write_bytes(b"not a sqlite database at all" * 8)


def _second_zero_length(directory: Path) -> None:
    (directory / "execution.sqlite").write_bytes(b"")


def _zero_length_task_database_behind(directory: Path) -> None:
    (directory / "tasks.sqlite").write_bytes(b"")


def _symlinked_predecessor(directory: Path) -> None:
    target = directory / "elsewhere"
    target.write_bytes((directory / "invocations.sqlite").read_bytes())
    (directory / "invocations.sqlite").unlink()
    (directory / "invocations.sqlite").symlink_to(target)


@pytest.mark.parametrize(
    "mutate",
    [
        _garbage_predecessor,
        _second_zero_length,
        _zero_length_task_database_behind,
        _symlinked_predecessor,
    ],
)
def test_zero_length_shape_the_gate_would_refuse_reads_unknown_never_unresolved(
    tmp_path: Path, mutate: Any
) -> None:
    root = tmp_path / "fixture-root"
    with make_client(root) as client:
        project_id = create_project(client)["project_id"]
        submission_id = submit(client, project_id).json()["submission"]["submission_id"]
        service: FixtureApplicationService = client.app.state.fixture_service  # type: ignore[attr-defined]
        # Crash with executions and invocations initialized and the artifact store zero-length.
        _crash_owner(root, "zero_length_artifact_database")
        mutate(_state_directory(service, submission_id))
        before = tree(root)

        detail = client.get(f"{API}/projects/{project_id}/tasks/{submission_id}").json()
        listing = client.get(f"{API}/projects/{project_id}/tasks").json()["tasks"]

        assert tree(root) == before

    assert detail["status"]["status"] == "UNKNOWN", detail
    assert detail["status"]["verified"] is False
    assert [row["status"] for row in listing] == ["UNKNOWN"]


def test_killed_owner_reads_lost_with_recovery_available_and_start_recovers_generation_two(
    tmp_path: Path,
) -> None:
    import os
    import signal

    root = tmp_path / "fixture-root"
    with make_client(root) as client:
        started = client.post(f"{API}/runtime/start", json={}, headers=WRITE)
        assert started.status_code in (200, 202), started.text
        wait_for(
            lambda: (
                client.get(f"{API}/runtime").json()["owner_condition"] == "PRESENT"
                and client.get(f"{API}/runtime").json()["state"] == "RUNNING"
            )
        )
        present = client.get(f"{API}/runtime").json()
        service: FixtureApplicationService = client.app.state.fixture_service  # type: ignore[attr-defined]
        owner = service._resources.control.get_head().owner
        assert owner is not None
        os.kill(owner.process.pid, signal.SIGKILL)
        try:
            wait_for(lambda: client.get(f"{API}/runtime").json()["process"] == "ABSENT")
            lost = client.get(f"{API}/runtime").json()
            status = client.get(f"{API}/status").json()["runtime"]

            restarted = client.post(f"{API}/runtime/start", json={}, headers=WRITE)
            assert restarted.status_code in (200, 202), restarted.text
            wait_for(
                lambda: (
                    client.get(f"{API}/runtime").json()["generation"] == 2
                    and client.get(f"{API}/runtime").json()["owner_condition"] == "PRESENT"
                )
            )
            recovered = client.get(f"{API}/runtime").json()
        finally:
            client.post(f"{API}/runtime/stop", json={}, headers=WRITE)
            wait_for(lambda: client.get(f"{API}/runtime").json()["process"] == "ABSENT")

    assert present["recovery_available"] is False
    # The head keeps its recorded state; the derived condition says the owner is gone.
    assert lost["state"] == "RUNNING"
    assert lost["process"] == "ABSENT"
    assert lost["lock"] == "AVAILABLE"
    assert lost["owner_condition"] == "LOST"
    assert lost["recovery_available"] is True
    assert status["owner_condition"] == "LOST" and status["recovery_available"] is True
    assert recovered["state"] == "RUNNING" and recovered["generation"] == 2
    assert recovered["recovery_available"] is False
