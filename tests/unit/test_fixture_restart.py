from __future__ import annotations

import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, cast

import pytest
from test_dispatch_observations import make_observation, make_original
from test_fixture_dispatch_lane import RUNTIME, _wait_until, build_runtime, command, register

import agent_harness.runtime.fixture_restart as restart_module
from agent_harness.contracts.execution import RunScope
from agent_harness.control_plane.fixture_preparation import FixturePreparationBusy
from agent_harness.runtime.fixture_owner import FixtureOwnerController, _OwnerCandidate
from agent_harness.runtime.fixture_restart import (
    FixtureRestartAssessment,
    FixtureRestartConflict,
    FixtureRestartInvalidInput,
    FixtureRestartUnresolved,
    assess_fixture_restart,
)
from agent_harness.runtime.fixture_task_resources import open_existing_fixture_task_resources
from agent_harness.runtime.local import LocalOwnerLock, observe_process
from agent_harness.state.execution import ExecutionWriteReceipt, ExecutionWriteRequest
from agent_harness.state.sqlite_execution import SQLiteExecutionStore
from agent_harness.state.sqlite_invocations import SQLiteProviderInvocationStore

_CRASH_AFTER_CLAIM = """
import os
import signal
import sys
from pathlib import Path
from agent_harness.runtime.fixture_owner import _internal_main, _resource_fingerprint
from agent_harness.runtime.fixture_resources import open_fixture_runtime_resources

root = Path(sys.argv[1])
runtime_id = sys.argv[2]
command_id = sys.argv[3]
resources = open_fixture_runtime_resources(root, runtime_id, fixture_test_only=True)

def crash(operation, phase, receipt):
    if getattr(operation, 'operation', None) == 'CLAIM_START' and phase == 'after':
        os.kill(os.getpid(), signal.SIGKILL)

raise SystemExit(_internal_main(
    root, runtime_id, command_id, _resource_fingerprint(resources), lambda: False, crash
))
"""

_CRASH_AFTER_RECOVERY = _CRASH_AFTER_CLAIM.replace("== 'CLAIM_START'", "== 'RECOVER_ABANDONED'")


def test_empty_inventory_assesses_under_the_runtime_lease(tmp_path: Path) -> None:
    rt = build_runtime(tmp_path)
    resources = rt.controller()._resources
    lease = LocalOwnerLock(rt.root).acquire()
    try:
        assessment = assess_fixture_restart(resources, lease, fixture_test_only=True)
    finally:
        lease.close()

    assert assessment == FixtureRestartAssessment(
        runtime_id=RUNTIME,
        intent_watermark=0,
        observation_watermark=0,
        settled_submission_ids=(),
        task_run_revisions=(),
    )


def _stop_generation_if_active(
    controller: FixtureOwnerController, generation: int, command_id: str
) -> None:
    head = controller._resources.control.get_head()
    if (
        head.owner is None
        or head.owner.identity.generation != generation
        or head.owner.state not in ("STARTING", "RUNNING", "STOPPING")
    ):
        return
    try:
        controller.stop(command(command_id, "STOP", generation, seconds=20.0))
    except Exception:
        return
    for child in controller._children:
        if child.poll() is None:
            try:
                child.wait(timeout=20.0)
            except subprocess.TimeoutExpired:
                continue


def test_retained_closure_assesses_and_restarts_without_replaying_old_work(
    tmp_path: Path,
) -> None:
    rt = build_runtime(tmp_path)
    old_submission = rt.submit("old", 1)
    controller = rt.controller()

    started = controller.start(command("command.start1", "START", 0, seconds=10.0))
    assert started.command.outcome == "SUCCEEDED"
    resources = controller._resources
    _wait_until(lambda: len(resources.observations.list_observations().summaries) == 1)
    stopped = controller.stop(command("command.stop1", "STOP", 1, seconds=20.0))
    assert stopped.command.outcome == "SUCCEEDED"
    old_intents = resources.intents.list_intents().summaries
    old_observations = resources.observations.list_observations().summaries

    lease = LocalOwnerLock(rt.root).acquire()
    try:
        assessment = assess_fixture_restart(resources, lease, fixture_test_only=True)
    finally:
        lease.close()
    assert assessment.settled_submission_ids == (old_submission,)
    assert assessment.task_run_revisions[0].task_revision >= 2
    assert assessment.task_run_revisions[0].run_revision >= 2

    new_submission = rt.submit("new", 2)
    restarted = controller.start(command("command.start2", "START", 1, seconds=10.0))
    assert restarted.command.outcome == "SUCCEEDED"
    assert restarted.inspection.head.owner is not None
    assert restarted.inspection.head.owner.identity.generation == 2
    _wait_until(lambda: len(resources.observations.list_observations().summaries) == 2)
    current = resources.observations.list_observations().summaries
    assert resources.intents.list_intents().summaries[:1] == old_intents
    assert current[:1] == old_observations
    assert current[1].receipt.intent_receipt.submission_id == new_submission
    assert current[1].observer_generation == 2

    stopped_again = controller.stop(command("command.stop2", "STOP", 2, seconds=20.0))
    assert stopped_again.command.outcome == "SUCCEEDED"
    assert resources.intents.list_intents().summaries[:1] == old_intents
    assert resources.observations.list_observations().summaries[:1] == old_observations


def test_missing_task_business_store_is_unresolved_and_not_created(tmp_path: Path) -> None:
    rt = build_runtime(tmp_path)
    rt.submit("old", 1)
    controller = rt.controller()
    started = controller.start(command("command.start1", "START", 0, seconds=10.0))
    assert started.command.outcome == "SUCCEEDED"
    resources = controller._resources
    _wait_until(lambda: len(resources.observations.list_observations().summaries) == 1)
    stopped = controller.stop(command("command.stop1", "STOP", 1, seconds=20.0))
    assert stopped.command.outcome == "SUCCEEDED"

    task_root = rt.task_root("submission.old")
    tasks = task_root / "tasks.sqlite"
    tasks.unlink()
    lease = LocalOwnerLock(rt.root).acquire()
    try:
        with pytest.raises(FixtureRestartUnresolved):
            assess_fixture_restart(resources, lease, fixture_test_only=True)
    finally:
        lease.close()
    assert not tasks.exists()


def test_restart_assessment_requires_exact_opt_in_and_matching_lease(tmp_path: Path) -> None:
    rt = build_runtime(tmp_path)
    resources = rt.controller()._resources
    lease = LocalOwnerLock(rt.root).acquire()
    try:
        with pytest.raises(FixtureRestartInvalidInput):
            assess_fixture_restart(resources, lease)
        with pytest.raises(FixtureRestartInvalidInput):
            assess_fixture_restart(resources, lease, fixture_test_only=cast(bool, 1))
        other_root = tmp_path / "other"
        other_root.mkdir()
        other_root.chmod(0o700)
        other_lease = LocalOwnerLock(other_root).acquire()
        try:
            with pytest.raises(FixtureRestartInvalidInput):
                assess_fixture_restart(resources, other_lease, fixture_test_only=True)
        finally:
            other_lease.close()
    finally:
        lease.close()


def test_dead_starting_owner_is_reconciled_before_claim_and_old_start_is_unknown(
    tmp_path: Path,
) -> None:
    rt = build_runtime(tmp_path)
    controller = rt.controller()
    resources = controller._resources
    old_start = command("command.crashed.start", "START", 0, seconds=30.0)
    register(resources.control, old_start)
    child = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-c",
            _CRASH_AFTER_CLAIM,
            str(rt.root),
            RUNTIME,
            old_start.command_id,
        ],
        env={},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    assert child.wait(20.0) == -signal.SIGKILL
    old_head = resources.control.get_head()
    assert old_head.owner is not None and old_head.owner.state == "STARTING"
    assert observe_process(old_head.owner.process).status == "ABSENT"

    try:
        restarted = controller.start(command("command.after-crash", "START", 1, seconds=20.0))
        assert restarted.command.outcome == "SUCCEEDED"
        assert restarted.inspection.head.owner is not None
        assert restarted.inspection.head.owner.identity.generation == 2
        prior = resources.control.get_command(old_start.command_id)
        assert prior is not None and prior.outcome == "UNKNOWN"
        old_owner = resources.control.get_owner_revision(1, 2)
        assert old_owner is not None and old_owner.state == "FAILED"
        stopped = controller.stop(command("command.after-crash.stop", "STOP", 2, seconds=20.0))
        assert stopped.command.outcome == "SUCCEEDED"
    finally:
        _stop_generation_if_active(controller, 2, "command.after-crash.stop.cleanup")


def test_busy_intent_inventory_leaves_the_exact_start_pending(tmp_path: Path) -> None:
    rt = build_runtime(tmp_path)
    controller = rt.controller()
    resources = controller._resources
    start = command("command.busy.assessment", "START", 0, seconds=20.0)
    register(resources.control, start)
    before = resources.control.get_head()
    database = sqlite3.connect(rt.root / "dispatch-intents.sqlite", timeout=0, isolation_level=None)
    database.execute("BEGIN EXCLUSIVE")
    try:
        status = _OwnerCandidate(resources, lambda: False, None).run(start.command_id)
    finally:
        database.rollback()
        database.close()

    assert status == 2
    assert resources.control.get_head() == before
    current = resources.control.get_command(start.command_id)
    assert current is not None and current.outcome == "PENDING"


def test_busy_closure_store_leaves_the_exact_start_pending(tmp_path: Path) -> None:
    rt = build_runtime(tmp_path)
    rt.submit("settled", 1)
    controller = rt.controller()
    started = controller.start(command("command.busy.start1", "START", 0, seconds=10.0))
    assert started.command.outcome == "SUCCEEDED"
    resources = controller._resources
    _wait_until(lambda: len(resources.observations.list_observations().summaries) == 1)
    stopped = controller.stop(command("command.busy.stop1", "STOP", 1, seconds=20.0))
    assert stopped.command.outcome == "SUCCEEDED"
    _wait_until(
        lambda: (
            (inspection := controller.inspect()).lock_status == "AVAILABLE"
            and inspection.process is not None
            and inspection.process.status in ("ABSENT", "DIFFERENT_IDENTITY")
        ),
        seconds=20.0,
    )

    task_root = rt.task_root("submission.settled")
    task_lease = LocalOwnerLock(task_root).acquire()
    start = command("command.busy.start2", "START", 1, seconds=20.0)
    register(resources.control, start)
    before = resources.control.get_head()
    try:
        status = _OwnerCandidate(resources, lambda: False, None).run(start.command_id)
    finally:
        task_lease.close()

    assert status == 2
    assert resources.control.get_head() == before
    current = resources.control.get_command(start.command_id)
    assert current is not None and current.outcome == "PENDING"


def test_assessment_detects_same_revision_task_database_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = build_runtime(tmp_path)
    rt.submit("settled", 1)
    controller = rt.controller()
    started = controller.start(command("command.replace.start", "START", 0, seconds=10.0))
    assert started.command.outcome == "SUCCEEDED"
    resources = controller._resources
    _wait_until(lambda: len(resources.observations.list_observations().summaries) == 1)
    stopped = controller.stop(command("command.replace.stop", "STOP", 1, seconds=20.0))
    assert stopped.command.outcome == "SUCCEEDED"
    _wait_until(
        lambda: (
            (inspection := controller.inspect()).lock_status == "AVAILABLE"
            and inspection.process is not None
            and inspection.process.status in ("ABSENT", "DIFFERENT_IDENTITY")
        ),
        seconds=20.0,
    )

    task_root = rt.task_root("submission.settled")
    task_database = task_root / "tasks.sqlite"
    replacement = task_root / "tasks.sqlite.replacement"
    assess_all = restart_module._assess_all
    calls = 0

    def replace_after_first_pass(*args: Any) -> Any:
        nonlocal calls
        result = assess_all(*args)
        calls += 1
        if calls == 1:
            shutil.copyfile(task_database, replacement)
            replacement.chmod(task_database.stat().st_mode & 0o777)
            os.replace(replacement, task_database)
        return result

    monkeypatch.setattr(restart_module, "_assess_all", replace_after_first_pass)
    lease = LocalOwnerLock(rt.root).acquire()
    try:
        with pytest.raises(FixtureRestartConflict):
            assess_fixture_restart(resources, lease, fixture_test_only=True)
    finally:
        lease.close()
    assert calls == 2


def test_assessment_requires_exact_initial_run_bundle_match(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = build_runtime(tmp_path)
    rt.submit("settled", 1)
    controller = rt.controller()
    started = controller.start(command("command.initial-run.start", "START", 0, seconds=10.0))
    assert started.command.outcome == "SUCCEEDED"
    resources = controller._resources
    _wait_until(lambda: len(resources.observations.list_observations().summaries) == 1)
    stopped = controller.stop(command("command.initial-run.stop", "STOP", 1, seconds=20.0))
    assert stopped.command.outcome == "SUCCEEDED"
    with resources.preparer.prepare("submission.settled") as prepared:
        scope = prepared.spec.scope
    original = SQLiteExecutionStore.get_run_revision

    def alter_initial_run(
        store: SQLiteExecutionStore, selected_scope: RunScope, revision: int
    ) -> ExecutionWriteReceipt | None:
        receipt = original(store, selected_scope, revision)
        if receipt is not None and selected_scope == scope and revision == 1:
            changed_run = receipt.stored.bundle.run.model_copy(
                update={"checkpoint_ref": "checkpoint.initial.changed"}
            )
            changed_bundle = receipt.stored.bundle.model_copy(update={"run": changed_run})
            changed_stored = receipt.stored.model_copy(update={"bundle": changed_bundle})
            return receipt.model_copy(update={"stored": changed_stored})
        return receipt

    monkeypatch.setattr(SQLiteExecutionStore, "get_run_revision", alter_initial_run)
    lease = LocalOwnerLock(rt.root).acquire()
    try:
        with pytest.raises(FixtureRestartConflict):
            assess_fixture_restart(resources, lease, fixture_test_only=True)
    finally:
        lease.close()


def test_assessment_refuses_forged_retained_observation(tmp_path: Path) -> None:
    rt = build_runtime(tmp_path)
    rt.submit("settled", 1)
    controller = rt.controller()
    started = controller.start(command("command.forged.start", "START", 0, seconds=10.0))
    assert started.command.outcome == "SUCCEEDED"
    resources = controller._resources
    _wait_until(lambda: len(resources.observations.list_observations().summaries) == 1)
    stopped = controller.stop(command("command.forged.stop", "STOP", 1, seconds=20.0))
    assert stopped.command.outcome == "SUCCEEDED"
    original = resources.observations.list_observations().summaries[0]
    retained = resources.observations.get_observation(original.receipt.observation_id)
    assert retained is not None
    forged_claim = retained.observation.runner_observation.model_copy(
        update={"task_state": "FAILED"}
    )
    forged = retained.observation.model_copy(
        update={
            "observation_id": "observation.forged",
            "runner_observation": forged_claim,
        }
    )
    resources.observations.register(forged)

    lease = LocalOwnerLock(rt.root).acquire()
    try:
        with pytest.raises(FixtureRestartConflict):
            assess_fixture_restart(resources, lease, fixture_test_only=True)
    finally:
        lease.close()


def test_assessment_refuses_mismatched_retained_invocation_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = build_runtime(tmp_path)
    rt.submit("settled", 1)
    controller = rt.controller()
    started = controller.start(command("command.invocation.start", "START", 0, seconds=10.0))
    assert started.command.outcome == "SUCCEEDED"
    resources = controller._resources
    _wait_until(lambda: len(resources.observations.list_observations().summaries) == 1)
    stopped = controller.stop(command("command.invocation.stop", "STOP", 1, seconds=20.0))
    assert stopped.command.outcome == "SUCCEEDED"
    with resources.preparer.prepare("submission.settled") as prepared:
        scope = prepared.spec.scope
    original = SQLiteProviderInvocationStore.get_invocation_for_attempt

    def alter_plan(
        store: SQLiteProviderInvocationStore, selected_scope: RunScope, attempt_id: str
    ) -> Any:
        record = original(store, selected_scope, attempt_id)
        if record is not None and selected_scope == scope:
            request = record.plan.request.model_copy(
                update={"timeout_seconds": record.plan.request.timeout_seconds + 1}
            )
            return record.model_copy(
                update={"plan": record.plan.model_copy(update={"request": request})}
            )
        return record

    monkeypatch.setattr(SQLiteProviderInvocationStore, "get_invocation_for_attempt", alter_plan)
    lease = LocalOwnerLock(rt.root).acquire()
    try:
        with pytest.raises(FixtureRestartConflict):
            assess_fixture_restart(resources, lease, fixture_test_only=True)
    finally:
        lease.close()


def test_assessment_detects_inventory_growth_between_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = build_runtime(tmp_path)
    controller = rt.controller()
    resources = controller._resources
    assess_all = restart_module._assess_all
    calls = 0

    def grow_after_first_pass(*args: Any) -> Any:
        nonlocal calls
        result = assess_all(*args)
        calls += 1
        if calls == 1:
            resources.intents.register(make_original(runtime_id=RUNTIME).intent)
        return result

    monkeypatch.setattr(restart_module, "_assess_all", grow_after_first_pass)
    lease = LocalOwnerLock(rt.root).acquire()
    try:
        with pytest.raises(FixtureRestartConflict, match="inventory changed"):
            assess_fixture_restart(resources, lease, fixture_test_only=True)
    finally:
        lease.close()
    assert calls == 2


def test_assessment_detects_selected_revision_change_between_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = build_runtime(tmp_path)
    rt.submit("settled", 1)
    controller = rt.controller()
    started = controller.start(command("command.revision.start", "START", 0, seconds=10.0))
    assert started.command.outcome == "SUCCEEDED"
    resources = controller._resources
    _wait_until(lambda: len(resources.observations.list_observations().summaries) == 1)
    stopped = controller.stop(command("command.revision.stop", "STOP", 1, seconds=20.0))
    assert stopped.command.outcome == "SUCCEEDED"
    assess_all = restart_module._assess_all
    calls = 0

    def change_second_pass(*args: Any) -> Any:
        nonlocal calls
        calls += 1
        result, identities = assess_all(*args)
        if calls == 1:
            selected_resources = args[0]
            selected_original = args[2][0]
            with selected_resources.binder.bind(
                selected_original.intent, fixture_test_only=True
            ) as bound:
                task_resources = open_existing_fixture_task_resources(
                    bound.preparation, fixture_test_only=True
                )
                current = task_resources.runs.get_run_bundle(bound.preparation.spec.scope)
                assert current is not None
                task_resources.runs.write_run_bundle(
                    ExecutionWriteRequest(
                        write_id="write.restart.race.selected-head",
                        bundle=current.bundle,
                        expected_revision=current.storage_revision,
                    )
                )
        return result, identities

    monkeypatch.setattr(restart_module, "_assess_all", change_second_pass)
    lease = LocalOwnerLock(rt.root).acquire()
    try:
        with pytest.raises((FixtureRestartConflict, FixtureRestartUnresolved)):
            assess_fixture_restart(resources, lease, fixture_test_only=True)
    finally:
        lease.close()
    assert calls == 2


def test_signal_after_assessment_leaves_start_pending_without_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = build_runtime(tmp_path)
    controller = rt.controller()
    resources = controller._resources
    start = command("command.signal.after-assessment", "START", 0, seconds=20.0)
    register(resources.control, start)
    interrupted = threading.Event()
    original = restart_module.assess_fixture_restart

    def signal_after(*args: Any, **kwargs: Any) -> Any:
        result = original(*args, **kwargs)
        interrupted.set()
        return result

    monkeypatch.setattr("agent_harness.runtime.fixture_owner.assess_fixture_restart", signal_after)
    status = _OwnerCandidate(resources, interrupted.is_set, None).run(start.command_id)
    head = resources.control.get_head()
    retained = resources.control.get_command(start.command_id)
    assert status == 2
    assert head.owner is None
    assert retained is not None and retained.outcome == "PENDING"


@pytest.mark.parametrize("stage", ["RECOVER_ABANDONED", "CLAIM_START"])
def test_signal_during_mutation_guard_prevents_recovery_or_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    rt = build_runtime(tmp_path)
    controller = rt.controller()
    resources = controller._resources
    previous = None
    generation = 0
    if stage == "RECOVER_ABANDONED":
        old_start = command("command.signal.guard.old", "START", 0, seconds=30.0)
        register(resources.control, old_start)
        child = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-c",
                _CRASH_AFTER_CLAIM,
                str(rt.root),
                RUNTIME,
                old_start.command_id,
            ],
            env={},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        assert child.wait(20.0) == -signal.SIGKILL
        previous = resources.control.get_head().owner
        assert previous is not None
        generation = 1
    start = command(
        f"command.signal.guard.{stage.lower().replace('_', '-')}",
        "START",
        generation,
        seconds=20.0,
    )
    register(resources.control, start)
    interrupted = threading.Event()
    original = restart_module.assess_fixture_restart
    calls = 0

    def signal_during_guard(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        result = original(*args, **kwargs)
        calls += 1
        if calls == 2:
            interrupted.set()
        return result

    monkeypatch.setattr(
        "agent_harness.runtime.fixture_owner.assess_fixture_restart", signal_during_guard
    )
    status = _OwnerCandidate(resources, interrupted.is_set, None).run(start.command_id)
    head = resources.control.get_head()
    retained = resources.control.get_command(start.command_id)
    assert status == 2
    assert head.last_generation == generation
    assert head.owner == previous
    assert retained is not None and retained.outcome == "PENDING"
    assert calls == 2


def test_busy_ready_assessment_after_claim_requires_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = build_runtime(tmp_path)
    controller = rt.controller()
    resources = controller._resources
    start = command("command.busy.ready-assessment", "START", 0, seconds=20.0)
    register(resources.control, start)
    original = restart_module.assess_fixture_restart
    calls = 0

    def busy_ready(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 3:
            raise FixturePreparationBusy("injected READY assessment lock contention")
        return original(*args, **kwargs)

    monkeypatch.setattr("agent_harness.runtime.fixture_owner.assess_fixture_restart", busy_ready)
    status = _OwnerCandidate(resources, lambda: False, None).run(start.command_id)
    head = resources.control.get_head()
    retained = resources.control.get_command(start.command_id)
    assert status == 2
    assert head.last_generation == 1
    assert head.owner is not None and head.owner.state == "RECOVERY_REQUIRED"
    assert retained is not None and retained.outcome == "UNKNOWN"
    assert calls >= 3


def test_deadline_after_assessment_expires_start_without_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = build_runtime(tmp_path)
    controller = rt.controller()
    resources = controller._resources
    old_start = command("command.deadline.old-start", "START", 0, seconds=30.0)
    register(resources.control, old_start)
    child = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-c",
            _CRASH_AFTER_CLAIM,
            str(rt.root),
            RUNTIME,
            old_start.command_id,
        ],
        env={},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    assert child.wait(20.0) == -signal.SIGKILL
    old_head = resources.control.get_head()
    assert old_head.owner is not None and old_head.owner.state == "STARTING"
    start = command("command.deadline.after-assessment", "START", 1, seconds=0.05)
    register(resources.control, start)
    original = restart_module.assess_fixture_restart

    def expire_after(*args: Any, **kwargs: Any) -> Any:
        result = original(*args, **kwargs)
        time.sleep(0.1)
        return result

    monkeypatch.setattr("agent_harness.runtime.fixture_owner.assess_fixture_restart", expire_after)
    status = _OwnerCandidate(resources, lambda: False, None).run(start.command_id)
    head = resources.control.get_head()
    retained = resources.control.get_command(start.command_id)
    assert status == 0
    assert head.owner == old_head.owner
    assert head.last_generation == 1
    assert retained is not None and retained.outcome == "REJECTED"


def test_crash_between_recovery_and_claim_is_safe_to_retry(tmp_path: Path) -> None:
    rt = build_runtime(tmp_path)
    controller = rt.controller()
    resources = controller._resources
    old_start = command("command.recovery.crashed.start", "START", 0, seconds=30.0)
    register(resources.control, old_start)
    first = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-c",
            _CRASH_AFTER_CLAIM,
            str(rt.root),
            RUNTIME,
            old_start.command_id,
        ],
        env={},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    assert first.wait(20.0) == -signal.SIGKILL
    new_start = command("command.recovery.retry", "START", 1, seconds=30.0)
    register(resources.control, new_start)
    second = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-c",
            _CRASH_AFTER_RECOVERY,
            str(rt.root),
            RUNTIME,
            new_start.command_id,
        ],
        env={},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    assert second.wait(20.0) == -signal.SIGKILL
    recovered = resources.control.get_head()
    assert recovered.owner is not None
    assert recovered.owner.state == "FAILED" and recovered.recovery_only
    pending = resources.control.get_command(new_start.command_id)
    assert pending is not None and pending.outcome == "PENDING"

    try:
        retried = controller.start(new_start)
        assert retried.command.outcome == "SUCCEEDED"
        assert retried.inspection.head.owner is not None
        assert retried.inspection.head.owner.identity.generation == 2
        old = resources.control.get_command(old_start.command_id)
        assert old is not None and old.outcome == "UNKNOWN"
        stopped = controller.stop(command("command.recovery.retry.stop", "STOP", 2, seconds=20.0))
        assert stopped.command.outcome == "SUCCEEDED"
    finally:
        _stop_generation_if_active(controller, 2, "command.recovery.retry.stop.cleanup")


def test_orphan_observation_outside_intent_inventory_refuses_restart(tmp_path: Path) -> None:
    rt = build_runtime(tmp_path)
    resources = rt.controller()._resources
    orphan = make_observation(make_original(runtime_id=RUNTIME))
    resources.observations.register(orphan)
    lease = LocalOwnerLock(rt.root).acquire()
    try:
        with pytest.raises(FixtureRestartConflict, match="orphaned or inconsistent"):
            assess_fixture_restart(resources, lease, fixture_test_only=True)
    finally:
        lease.close()
