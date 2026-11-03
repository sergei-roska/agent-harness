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
from test_fixture_api import API, WRITE, create_project, make_client, submit, wait_for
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


@pytest.mark.parametrize(
    ("stores", "expected"),
    [
        ({}, False),
        ({"execution.sqlite": 0}, True),
        ({"execution.sqlite": 5, "invocations.sqlite": 0}, True),
        ({"execution.sqlite": 5, "invocations.sqlite": 5, "artifacts.sqlite": 0}, True),
        (
            {
                "execution.sqlite": 5,
                "invocations.sqlite": 5,
                "artifacts.sqlite": 5,
                "tasks.sqlite": 0,
            },
            True,
        ),
        # Every present store initialized: nothing is a crashed initialization.
        ({"execution.sqlite": 5, "invocations.sqlite": 5}, False),
        # A gap in the creation order, a second zero-length file or an early zero-length file.
        ({"execution.sqlite": 5, "artifacts.sqlite": 0}, False),
        ({"execution.sqlite": 0, "invocations.sqlite": 0}, False),
        ({"execution.sqlite": 0, "invocations.sqlite": 5}, False),
        ({"tasks.sqlite": 0}, False),
    ],
)
def test_crashed_store_initialization_shape_is_the_restart_gate_prefix(
    tmp_path: Path, stores: dict[str, int], expected: bool
) -> None:
    from agent_harness.control_plane.fixture_service import _crashed_store_initialization

    for name, size in stores.items():
        (tmp_path / name).write_bytes(b"x" * size)

    assert _crashed_store_initialization(tmp_path) is expected


def test_non_regular_task_store_is_not_a_crashed_initialization(tmp_path: Path) -> None:
    from agent_harness.control_plane.fixture_service import _crashed_store_initialization

    (tmp_path / "elsewhere").write_bytes(b"")
    (tmp_path / "execution.sqlite").symlink_to(tmp_path / "elsewhere")

    assert _crashed_store_initialization(tmp_path) is False
