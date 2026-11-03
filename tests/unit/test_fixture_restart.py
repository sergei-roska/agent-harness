from __future__ import annotations

import hashlib
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from test_dispatch_observations import make_observation, make_original
from test_fixture_dispatch_lane import (
    RUNTIME,
    _wait_command_settled,
    _wait_until,
    build_runtime,
    command,
    register,
)

import agent_harness.runtime.fixture_restart as restart_module
from agent_harness.contracts import ArtifactRecord, ArtifactReference
from agent_harness.contracts.evaluation import (
    ArtifactCriterionResult,
    TaskEvaluationReport,
    encode_evaluation_report,
)
from agent_harness.contracts.execution import RunScope
from agent_harness.control_plane.fixture_preparation import FixturePreparationBusy
from agent_harness.core.evaluation import evaluate_fixture_task
from agent_harness.providers.fake import FakeProviderAdapter
from agent_harness.runtime.fixture_owner import FixtureOwnerController, _OwnerCandidate
from agent_harness.runtime.fixture_restart import (
    FixtureRestartAssessment,
    FixtureRestartConflict,
    FixtureRestartInvalidInput,
    assess_fixture_restart,
)
from agent_harness.runtime.fixture_task_resources import open_existing_fixture_task_resources
from agent_harness.runtime.local import (
    LocalOwnerLock,
    ProcessObservation,
    observe_process,
    read_current_process_identity,
)
from agent_harness.state.artifacts import artifact_locator
from agent_harness.state.dispatch_observations import (
    FixtureDispatchObservation,
    FixtureRunnerObservationClaim,
)
from agent_harness.state.execution import ExecutionWriteReceipt, ExecutionWriteRequest
from agent_harness.state.sqlite_artifacts import SQLiteArtifactContentStore
from agent_harness.state.sqlite_dispatch_intents import SQLiteFixtureDispatchIntentStore
from agent_harness.state.sqlite_dispatch_observations import (
    SQLiteFixtureDispatchObservationStore,
)
from agent_harness.state.sqlite_execution import SQLiteExecutionStore
from agent_harness.state.sqlite_invocations import SQLiteProviderInvocationStore
from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore
from agent_harness.state.sqlite_tasks import SQLiteTaskStore
from agent_harness.state.tasks import TaskKey, TaskWriteRequest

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
        unresolved_submission_ids=(),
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
    # The synchronous wait is bounded (5 s) and the child repeats the assessment at several
    # guards, so the immediate result may be PENDING; the durable outcome is asserted strictly.
    restarted = controller.start(command("command.start2", "START", 1, seconds=60.0))
    assert restarted.command.outcome in ("PENDING", "SUCCEEDED")
    _wait_command_settled(resources, "command.start2")
    durable = resources.control.get_command("command.start2")
    assert durable is not None and durable.outcome == "SUCCEEDED"
    head = resources.control.get_head()
    assert head.owner is not None
    assert head.owner.identity.generation == 2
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


def test_missing_task_database_under_a_retained_observation_is_a_conflict_and_not_created(
    tmp_path: Path,
) -> None:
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
        with pytest.raises(FixtureRestartConflict, match="incomplete or unsupported"):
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
        with pytest.raises(FixtureRestartConflict):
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


def _settled_history(
    tmp_path: Path, names: tuple[str, ...] = ("settled",)
) -> tuple[Any, FixtureOwnerController, Any]:
    rt = build_runtime(tmp_path)
    for name in names:
        rt.submit(name, 1)
    controller = rt.controller()
    started = controller.start(command("command.hist.start", "START", 0, seconds=30.0))
    assert started.command.outcome in ("PENDING", "SUCCEEDED")
    resources = controller._resources
    _wait_until(
        lambda: len(resources.observations.list_observations().summaries) == len(names),
        seconds=90,
    )
    stopped = controller.stop(command("command.hist.stop", "STOP", 1, seconds=30.0))
    assert stopped.command.outcome == "SUCCEEDED"
    _wait_until(
        lambda: (
            (inspection := controller.inspect()).lock_status == "AVAILABLE"
            and inspection.process is not None
            and inspection.process.status in ("ABSENT", "DIFFERENT_IDENTITY")
        ),
        seconds=20.0,
    )
    return rt, controller, resources


def _assess(rt: Any, resources: Any) -> FixtureRestartAssessment:
    lease = LocalOwnerLock(rt.root).acquire()
    try:
        return assess_fixture_restart(resources, lease, fixture_test_only=True)
    finally:
        lease.close()


def _store_facts(rt: Any, resources: Any, submission_ids: tuple[str, ...]) -> list[Any]:
    facts: list[Any] = [
        resources.intents.list_intents().summaries,
        resources.observations.list_observations().summaries,
        resources.control.get_head(),
        resources.control.list_commands(limit=64).records,
    ]
    for submission_id in submission_ids:
        with resources.preparer.prepare(submission_id) as prepared:
            spec = prepared.spec
            task_resources = open_existing_fixture_task_resources(prepared, fixture_test_only=True)
            facts.append(
                task_resources.tasks.get_task(
                    TaskKey(project_id=spec.task.project_id, task_id=spec.task.task_id)
                )
            )
            facts.append(task_resources.runs.get_run_bundle(spec.scope))
            facts.append(
                task_resources.invocations.get_invocation_for_attempt(
                    spec.scope, spec.run.attempts[0].attempt_id
                )
            )
    return facts


def _tree(root: Path) -> list[tuple[str, int]]:
    return sorted(
        (str(path.relative_to(root)), path.stat().st_size)
        for path in root.rglob("*")
        if path.is_file() and not path.name.endswith(("-wal", "-shm", "-journal"))
    )


def test_assessment_performs_no_runner_adapter_task_run_or_observation_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt, _controller, resources = _settled_history(tmp_path, ("alpha", "beta"))
    submissions = ("submission.alpha", "submission.beta")
    facts_before = _store_facts(rt, resources, submissions)
    tree_before = _tree(rt.root)

    def refuse(name: str) -> Any:
        def forbidden(*args: Any, **kwargs: Any) -> Any:
            raise AssertionError(f"assessment attempted a write through {name}")

        return forbidden

    for owner, method in (
        (SQLiteExecutionStore, "write_run_bundle"),
        (SQLiteTaskStore, "write_task"),
        (SQLiteProviderInvocationStore, "register_invocation"),
        (SQLiteProviderInvocationStore, "mark_dispatched"),
        (SQLiteProviderInvocationStore, "record_response"),
        (SQLiteArtifactContentStore, "save_artifact"),
        (SQLiteFixtureDispatchObservationStore, "register"),
        (SQLiteRuntimeControlStore, "apply"),
        (FakeProviderAdapter, "execute"),
    ):
        monkeypatch.setattr(owner, method, refuse(f"{owner.__name__}.{method}"))
    # The accepted binder idempotently re-registers the exact retained original; it must
    # return the same stored receipt and add nothing (the fact comparison below proves it).
    register_intent = SQLiteFixtureDispatchIntentStore.register
    intent_receipts: list[Any] = []

    def idempotent_register(store: SQLiteFixtureDispatchIntentStore, intent: Any) -> Any:
        stored = register_intent(store, intent)
        intent_receipts.append(stored.receipt)
        return stored

    monkeypatch.setattr(SQLiteFixtureDispatchIntentStore, "register", idempotent_register)

    assessment = _assess(rt, resources)

    assert assessment.settled_submission_ids == submissions
    retained = {item.receipt for item in resources.intents.list_intents().summaries}
    assert intent_receipts and set(intent_receipts) <= retained
    monkeypatch.undo()
    assert _store_facts(rt, resources, submissions) == facts_before
    assert _tree(rt.root) == tree_before


_PARKING_CRASH = """
import os
import signal
import sys
from pathlib import Path

import agent_harness.core.fixture_task as fixture_task
import agent_harness.core.offline_run as offline_run
import agent_harness.runtime.fixture_dispatch_lane as lane
from agent_harness.providers.fake import FakeProviderAdapter
from agent_harness.runtime.fixture_owner import _OwnerCandidate
from agent_harness.runtime.fixture_resources import open_fixture_runtime_resources
from agent_harness.state.sqlite_invocations import SQLiteProviderInvocationStore

root, runtime_id, command_id, window = sys.argv[1:5]
resources = open_fixture_runtime_resources(Path(root), runtime_id, fixture_test_only=True)


def die(*args, **keywords):
    os.kill(os.getpid(), signal.SIGKILL)


if window == "after_intent":
    lane.visit_bound_fixture_dispatch = die
elif window == "before_mark":
    SQLiteProviderInvocationStore.mark_dispatched = die
elif window == "in_adapter":
    FakeProviderAdapter.execute = die
elif window == "after_receipt":
    record_response = SQLiteProviderInvocationStore.record_response

    def recorded(self, key, response):
        record_response(self, key, response)
        die()

    SQLiteProviderInvocationStore.record_response = recorded
elif window == "before_closure":
    fixture_task.close_task = die
elif window == "report_run_before_task_ref":
    from agent_harness.state.sqlite_tasks import SQLiteTaskStore

    write_task = SQLiteTaskStore.write_task

    def write_report_ref(self, request):
        if request.task.validation_artifact_refs:
            die()
        return write_task(self, request)

    SQLiteTaskStore.write_task = write_report_ref
elif window.startswith("zero_length_"):

    def create_empty(path, *arguments, **keywords):
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
        die()

    if window == "zero_length_task_database":
        fixture_task.SQLiteTaskStore = create_empty
    elif window == "zero_length_artifact_database":
        fixture_task.SQLiteArtifactContentStore = create_empty
    elif window == "zero_length_invocation_database":
        offline_run.SQLiteProviderInvocationStore = create_empty
    elif window == "zero_length_execution_database":
        offline_run.SQLiteExecutionStore = create_empty
    else:
        raise SystemExit(3)
else:
    raise SystemExit(3)
raise SystemExit(_OwnerCandidate(resources, lambda: False, None).run(command_id))
"""

# window -> (invocation phase or None, Task state or None)
_PARKING_WINDOWS = {
    "after_intent": (None, None),
    "before_mark": ("PLANNED", "RUNNING"),
    "in_adapter": ("DISPATCHED", "RUNNING"),
    "after_receipt": ("RECEIVED", "RUNNING"),
    "report_run_before_task_ref": ("RECEIVED", "RUNNING"),
    "before_closure": ("RECEIVED", "RUNNING"),
    "zero_length_task_database": (None, None),
    "zero_length_artifact_database": (None, None),
    "zero_length_invocation_database": (None, None),
    "zero_length_execution_database": (None, None),
}
# Zero-length window -> (the zero-length store, the stores that must be absent behind it).
_ZERO_LENGTH_WINDOWS = {
    "zero_length_task_database": ("tasks.sqlite", ()),
    "zero_length_artifact_database": ("artifacts.sqlite", ("tasks.sqlite",)),
    "zero_length_invocation_database": (
        "invocations.sqlite",
        ("artifacts.sqlite", "tasks.sqlite"),
    ),
    "zero_length_execution_database": (
        "execution.sqlite",
        ("invocations.sqlite", "artifacts.sqlite", "tasks.sqlite"),
    ),
}


def _read_old_facts(resources: Any, submission_id: str) -> tuple[Any, Any, Any, Any]:
    """Task, Run, invocation and the Task-root file sizes of one retained original."""
    with resources.preparer.prepare(submission_id) as prepared:
        spec = prepared.spec
        sizes = sorted(
            (path.name, path.stat().st_size)
            for path in prepared.state_directory.iterdir()
            if not path.name.endswith(("-wal", "-shm", "-journal"))
        )
        try:
            task_resources = open_existing_fixture_task_resources(prepared, fixture_test_only=True)
        except Exception:
            return None, None, None, sizes
        key = TaskKey(project_id=spec.task.project_id, task_id=spec.task.task_id)
        return (
            task_resources.tasks.get_task(key),
            task_resources.runs.get_run_bundle(spec.scope),
            task_resources.invocations.get_invocation_for_attempt(
                spec.scope, spec.run.attempts[0].attempt_id
            ),
            sizes,
        )


def _crash_owner(rt: Any, window: str) -> None:
    resources = rt.controller()._resources
    register(resources.control, command("command.crash.start", "START", 0, seconds=60.0))
    process = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-c",
            _PARKING_CRASH,
            str(rt.root),
            RUNTIME,
            "command.crash.start",
            window,
        ],
        env={},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        assert process.wait(60.0) == -signal.SIGKILL
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def _restart_and_dispatch_new_work(
    rt: Any,
    controller: FixtureOwnerController,
    resources: Any,
    old_submission: str,
    *,
    old_observations: int,
) -> None:
    """START generation 2 over a parked original, run one new Task, STOP, and assess."""
    old_intents = resources.intents.list_intents().summaries
    old_observation_summaries = resources.observations.list_observations().summaries
    assert len(old_observation_summaries) == old_observations
    facts_before = _read_old_facts(resources, old_submission)
    new_submission = rt.submit("new", 2)
    try:
        restarted = controller.start(command("command.start2", "START", 1, seconds=120.0))
        assert restarted.command.outcome in ("PENDING", "SUCCEEDED")
        _wait_command_settled(resources, "command.start2")
        durable = resources.control.get_command("command.start2")
        assert durable is not None and durable.outcome == "SUCCEEDED"
        assert durable.acknowledged_by is not None and durable.acknowledged_by.generation == 2
        head = resources.control.get_head()
        assert head.owner is not None and head.owner.identity.generation == 2
        _wait_until(
            lambda: (
                len(resources.observations.list_observations().summaries) == old_observations + 1
            ),
            seconds=90,
        )
        stopped = controller.stop(command("command.stop2", "STOP", 2, seconds=60.0))
        assert stopped.command.outcome == "SUCCEEDED"
    finally:
        _stop_generation_if_active(controller, 2, "command.stop2.cleanup")
    # Old facts are untouched: an adapter call would have changed the invocation record.
    assert resources.intents.list_intents().summaries[: len(old_intents)] == old_intents
    current = resources.observations.list_observations().summaries
    assert current[:old_observations] == old_observation_summaries
    assert _read_old_facts(resources, old_submission) == facts_before
    newest = current[-1]
    assert newest.receipt.intent_receipt.submission_id == new_submission
    assert newest.observer_generation == 2
    assert newest.runner_observation.status == "CLOSED"

    _wait_until(lambda: _released(controller), seconds=20.0)
    assessment = _assess(rt, resources)
    assert assessment.unresolved_submission_ids == (old_submission,)
    assert assessment.settled_submission_ids == (new_submission,)


def _released(controller: FixtureOwnerController) -> bool:
    inspection = controller.inspect()
    return (
        inspection.lock_status == "AVAILABLE"
        and inspection.process is not None
        and inspection.process.status in ("ABSENT", "DIFFERENT_IDENTITY")
    )


@pytest.mark.parametrize("window", list(_PARKING_WINDOWS))
def test_real_crash_parks_the_unresolved_original_and_the_next_start_runs_new_work(
    tmp_path: Path, window: str
) -> None:
    rt = build_runtime(tmp_path)
    old_submission = rt.submit("crashed", 1)
    controller = rt.controller()
    resources = controller._resources
    _crash_owner(rt, window)

    head = resources.control.get_head()
    assert head.owner is not None and head.owner.state == "RUNNING"
    assert observe_process(head.owner.process).status == "ABSENT"
    assert len(resources.intents.list_intents().summaries) == 1
    phase, task_state = _PARKING_WINDOWS[window]
    task, run, invocation, sizes = _read_old_facts(resources, old_submission)
    assert (None if task is None else task.task.state) == (
        task_state if window != "after_intent" else None
    )
    assert (None if invocation is None else invocation.phase) == phase
    if window in _ZERO_LENGTH_WINDOWS:
        zero_store, absent_stores = _ZERO_LENGTH_WINDOWS[window]
        assert (zero_store, 0) in sizes
        assert not {name for name, _size in sizes} & set(absent_stores)
        assert [name for name, size in sizes if size == 0 and name.endswith(".sqlite")] == [
            zero_store
        ]
    if window == "before_closure":
        assert run is not None and run.bundle.run.state == "COMPLETED"
        assert task is not None and task.closure is None
    if window == "report_run_before_task_ref":
        assert run is not None and task is not None and invocation is not None
        assert invocation.phase == "RECEIVED"
        with resources.preparer.prepare(old_submission) as prepared:
            output_count = len(prepared.spec.outputs)
        assert len(task.task.result_artifact_refs) == output_count
        assert task.task.validation_artifact_refs == ()
        assert len(run.bundle.artifacts) == output_count + 1

    # The assessment itself classifies the original as parked and writes nothing.
    assessment = _assess(rt, resources)
    assert assessment.unresolved_submission_ids == (old_submission,)
    assert assessment.settled_submission_ids == ()
    assert _read_old_facts(resources, old_submission) == (task, run, invocation, sizes)

    _restart_and_dispatch_new_work(rt, controller, resources, old_submission, old_observations=0)


_STOP_BEFORE_MARK = """
import sys
import time
from pathlib import Path

from agent_harness.runtime.fixture_owner import _OwnerCandidate
from agent_harness.runtime.fixture_resources import open_fixture_runtime_resources
from agent_harness.runtime.fixture_visit import FixtureDispatchAdmission

root, runtime_id, command_id = sys.argv[1:4]
resources = open_fixture_runtime_resources(Path(root), runtime_id, fixture_test_only=True)
admits = FixtureDispatchAdmission.start_history_admits
calls = []


def held(self, head, start_command_id):
    calls.append(1)
    if len(calls) == 2:
        end = time.monotonic() + 60.0
        while not self.closed and time.monotonic() < end:
            time.sleep(0.01)
    return admits(self, head, start_command_id)


FixtureDispatchAdmission.start_history_admits = held
raise SystemExit(_OwnerCandidate(resources, lambda: False, None).run(command_id))
"""


def test_stop_before_the_dispatch_mark_leaves_a_parked_original_that_does_not_block_start(
    tmp_path: Path,
) -> None:
    rt = build_runtime(tmp_path)
    old_submission = rt.submit("cancelled", 1)
    controller = rt.controller()
    resources = controller._resources
    register(resources.control, command("command.stop.start", "START", 0, seconds=60.0))
    child = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-c",
            _STOP_BEFORE_MARK,
            str(rt.root),
            RUNTIME,
            "command.stop.start",
        ],
        env={},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        _wait_until(
            lambda: (
                (owner := resources.control.get_head().owner) is not None
                and owner.state == "RUNNING"
            ),
            seconds=60,
        )
        _wait_until(lambda: len(resources.intents.list_intents().summaries) == 1, seconds=60)
        register(resources.control, command("command.stop1", "STOP", 1, seconds=60.0))
        assert child.wait(60.0) == 0
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()

    stored = resources.observations.list_observations().summaries
    assert [item.runner_observation.status for item in stored] == ["CANCELLED_BEFORE_DISPATCH"]
    task, _run, invocation, _sizes = _read_old_facts(resources, old_submission)
    assert task is not None and task.task.state == "RUNNING"
    assert invocation is not None and invocation.phase == "PLANNED"
    head = resources.control.get_head()
    assert head.owner is not None and head.owner.state == "STOPPED"

    assessment = _assess(rt, resources)
    assert assessment.unresolved_submission_ids == (old_submission,)
    _restart_and_dispatch_new_work(rt, controller, resources, old_submission, old_observations=1)


def test_slow_guarded_assessments_are_bounded_by_the_start_deadline_not_the_error_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A dead RUNNING owner with slow real retained history must recover past old budgets."""
    rt = build_runtime(tmp_path)
    old_submissions = tuple(rt.submit(f"old-{index}", index + 1) for index in range(10))
    controller = rt.controller()
    started = controller.start(command("command.hist.start", "START", 0, seconds=30.0))
    assert started.command.outcome in ("PENDING", "SUCCEEDED")
    resources = controller._resources
    _wait_until(
        lambda: len(resources.observations.list_observations().summaries) == len(old_submissions),
        seconds=180,
    )
    child = controller._children[-1]
    child.kill()
    child.wait(20.0)
    head = resources.control.get_head()
    assert head.owner is not None and head.owner.state == "RUNNING"
    assert observe_process(head.owner.process).status == "ABSENT"
    facts_before = _store_facts(rt, resources, old_submissions)
    observations_before = resources.observations.list_observations().summaries

    calls = 0
    elapsed: list[float] = []

    original = restart_module.assess_fixture_restart

    def measure_guarded(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        begun = time.monotonic()
        result = original(*args, **kwargs)
        elapsed.append(time.monotonic() - begun)
        return result

    monkeypatch.setattr(
        "agent_harness.runtime.fixture_owner.assess_fixture_restart", measure_guarded
    )
    stop_signal = threading.Event()
    candidate = _OwnerCandidate(resources, stop_signal.is_set, None)
    start = command("command.slow.restart", "START", 1, seconds=300.0)
    register(resources.control, start)
    outcome: list[int] = []
    runner = threading.Thread(target=lambda: outcome.append(candidate.run(start.command_id)))
    runner.start()
    try:
        _wait_command_settled(resources, start.command_id)
        record = resources.control.get_command(start.command_id)
        assert record is not None and record.outcome == "SUCCEEDED"
        assert record.acknowledged_by is not None and record.acknowledged_by.generation == 2
        assert calls == 4 and elapsed[1] > 2.0
        register(resources.control, command("command.slow.stop", "STOP", 2, seconds=60.0))
    finally:
        runner.join(90.0)
        stop_signal.set()
    assert not runner.is_alive() and outcome == [0]
    assert resources.observations.list_observations().summaries == observations_before
    assert _store_facts(rt, resources, old_submissions)[4:] == facts_before[4:]
    prior = resources.control.get_command("command.hist.start")
    assert prior is not None
    previous = resources.control.get_owner_revision(1, 3)
    assert previous is not None and previous.state == "FAILED"


def _unknown_observation(identity: Any) -> Any:
    return ProcessObservation(
        requested_identity=identity,
        observed_at=datetime.now(UTC),
        status="UNKNOWN",
        diagnostic="process observation is unavailable",
    )


def _match_observation(identity: Any) -> Any:
    return ProcessObservation(
        requested_identity=identity,
        observed_at=datetime.now(UTC),
        status="MATCH",
        observed_identity=identity,
        process_state="S",
    )


def _crashed(tmp_path: Path, window: str) -> tuple[Any, Any, str]:
    rt = build_runtime(tmp_path)
    submission = rt.submit("crashed", 1)
    resources = rt.controller()._resources
    _crash_owner(rt, window)
    return rt, resources, submission


def test_unresolved_original_with_a_mismatched_invocation_plan_is_a_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt, resources, submission = _crashed(tmp_path, "in_adapter")
    with resources.preparer.prepare(submission) as prepared:
        scope = prepared.spec.scope
    original = SQLiteProviderInvocationStore.get_invocation_for_attempt

    def alter_plan(
        store: SQLiteProviderInvocationStore, selected: RunScope, attempt_id: str
    ) -> Any:
        record = original(store, selected, attempt_id)
        if record is None or selected != scope:
            return record
        request = record.plan.request.model_copy(
            update={"timeout_seconds": record.plan.request.timeout_seconds + 1}
        )
        return record.model_copy(
            update={"plan": record.plan.model_copy(update={"request": request})}
        )

    monkeypatch.setattr(SQLiteProviderInvocationStore, "get_invocation_for_attempt", alter_plan)
    with pytest.raises(FixtureRestartConflict, match="does not match the spec"):
        _assess(rt, resources)


def test_settled_receipt_with_a_foreign_published_reference_is_a_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt, resources, _submission = _crashed(tmp_path, "before_closure")
    assert _assess(rt, resources).unresolved_submission_ids == ("submission.crashed",)

    def mutate(stored: Any) -> Any:
        if stored.storage_revision == 1:
            return stored
        foreign = ArtifactReference(artifact_id="artifact.foreign", scope=stored.current_run)
        return stored.model_copy(
            update={"task": stored.task.model_copy(update={"validation_artifact_refs": (foreign,)})}
        )

    _mutate_task_facts(monkeypatch, mutate)
    with pytest.raises(FixtureRestartConflict, match="published artifacts"):
        _assess(rt, resources)


def test_zero_length_task_database_with_garbage_or_unsafe_companion_is_a_conflict(
    tmp_path: Path,
) -> None:
    rt, resources, submission = _crashed(tmp_path, "zero_length_task_database")
    assert _assess(rt, resources).unresolved_submission_ids == (submission,)
    root = rt.task_root(submission)
    companion = root / "tasks.sqlite-journal"
    companion.write_bytes(b"")
    companion.chmod(0o666)
    with pytest.raises(FixtureRestartConflict, match="preparation is inconsistent"):
        _assess(rt, resources)
    companion.unlink()
    assert _assess(rt, resources).unresolved_submission_ids == (submission,)
    with (root / "tasks.sqlite").open("r+b") as handle:
        handle.write(b"not a sqlite database header, deliberately corrupted!!")
    with pytest.raises(FixtureRestartConflict, match="incomplete or unsupported"):
        _assess(rt, resources)


_GARBAGE = b"not a sqlite database header, deliberately corrupted!!"


def _reshape_task_root(
    root: Path,
    *,
    zero: tuple[str, ...] = (),
    garbage: tuple[str, ...] = (),
    remove: tuple[str, ...] = (),
) -> None:
    for name in remove:
        (root / name).unlink()
    for name in zero:
        (root / name).write_bytes(b"")
    for name in garbage:
        (root / name).write_bytes(_GARBAGE)


@pytest.mark.parametrize(
    ("zero", "remove"),
    [
        (("artifacts.sqlite",), ("tasks.sqlite",)),
        (("invocations.sqlite",), ("artifacts.sqlite", "tasks.sqlite")),
        (("execution.sqlite",), ("invocations.sqlite", "artifacts.sqlite", "tasks.sqlite")),
    ],
    ids=["artifacts", "invocations", "execution"],
)
def test_zero_length_predecessor_store_with_a_safe_companion_is_unresolved(
    tmp_path: Path, zero: tuple[str, ...], remove: tuple[str, ...]
) -> None:
    rt, resources, submission = _crashed(tmp_path, "zero_length_task_database")
    root = rt.task_root(submission)
    _reshape_task_root(root, zero=zero, remove=remove)
    assert _assess(rt, resources).unresolved_submission_ids == (submission,)
    journal = root / f"{zero[0]}-journal"
    journal.write_bytes(b"")
    journal.chmod(0o600)
    sizes = _tree(root)
    assert _assess(rt, resources).unresolved_submission_ids == (submission,)
    assert _tree(root) == sizes


@pytest.mark.parametrize(
    ("zero", "garbage", "remove"),
    [
        # a later store (here invocations is zero-length but artifacts is initialized)
        (("invocations.sqlite",), (), ("tasks.sqlite",)),
        (("execution.sqlite",), (), ("tasks.sqlite",)),
        # more than one zero-length file
        (("invocations.sqlite", "artifacts.sqlite"), (), ("tasks.sqlite",)),
        (("artifacts.sqlite",), (), ()),
        (("execution.sqlite", "tasks.sqlite"), (), ("invocations.sqlite", "artifacts.sqlite")),
        # a gap in the creation order
        (("artifacts.sqlite",), (), ("invocations.sqlite", "tasks.sqlite")),
        ((), (), ("execution.sqlite", "tasks.sqlite")),
        # non-empty garbage instead of a zero-length file
        ((), ("artifacts.sqlite",), ("tasks.sqlite",)),
        ((), ("execution.sqlite",), ("invocations.sqlite", "artifacts.sqlite", "tasks.sqlite")),
        # configuration is never a legal zero-length predecessor
        (
            ("configuration.sqlite",),
            (),
            ("execution.sqlite", "invocations.sqlite", "artifacts.sqlite", "tasks.sqlite"),
        ),
    ],
    ids=[
        "invocations-with-later-store",
        "execution-with-later-stores",
        "two-zero-predecessors",
        "zero-predecessor-and-zero-task",
        "zero-execution-and-zero-task-with-gap",
        "zero-artifacts-after-gap",
        "missing-execution-with-later-stores",
        "garbage-artifacts",
        "garbage-execution",
        "zero-configuration",
    ],
)
def test_other_zero_length_store_placements_are_conflicts_and_change_nothing(
    tmp_path: Path, zero: tuple[str, ...], garbage: tuple[str, ...], remove: tuple[str, ...]
) -> None:
    rt, resources, submission = _crashed(tmp_path, "zero_length_task_database")
    root = rt.task_root(submission)
    _reshape_task_root(root, zero=zero, garbage=garbage, remove=remove)
    before = _tree(root)
    with pytest.raises(FixtureRestartConflict):
        _assess(rt, resources)
    assert _tree(root) == before


def test_zero_length_predecessor_with_an_unsafe_companion_is_a_conflict(tmp_path: Path) -> None:
    rt, resources, submission = _crashed(tmp_path, "zero_length_task_database")
    root = rt.task_root(submission)
    _reshape_task_root(root, zero=("artifacts.sqlite",), remove=("tasks.sqlite",))
    companion = root / "artifacts.sqlite-journal"
    companion.write_bytes(b"")
    companion.chmod(0o666)
    with pytest.raises(FixtureRestartConflict):
        _assess(rt, resources)
    companion.chmod(0o600)
    assert _assess(rt, resources).unresolved_submission_ids == (submission,)


def test_zero_length_predecessor_after_retained_run_facts_is_a_conflict(tmp_path: Path) -> None:
    rt, resources, submission = _crashed(tmp_path, "in_adapter")
    root = rt.task_root(submission)
    _reshape_task_root(root, zero=("artifacts.sqlite",), remove=("tasks.sqlite",))
    before = _tree(root)
    with pytest.raises(FixtureRestartConflict, match="incomplete or unsupported"):
        _assess(rt, resources)
    assert _tree(root) == before


@pytest.mark.parametrize("task_database", ["missing", "zero"])
@pytest.mark.parametrize("corrupt_execution_metadata", [False, True])
def test_missing_or_zero_task_database_validates_retained_predecessor_stores(
    tmp_path: Path, task_database: str, corrupt_execution_metadata: bool
) -> None:
    rt, resources, submission = _crashed(tmp_path, "in_adapter")
    task_root = rt.task_root(submission)
    tasks_path = task_root / "tasks.sqlite"
    if task_database == "missing":
        tasks_path.unlink()
    else:
        tasks_path.write_bytes(b"")
    if corrupt_execution_metadata:
        with sqlite3.connect(task_root / "execution.sqlite") as database:
            database.execute("UPDATE metadata SET value=? WHERE key='format_id'", ("wrong-format",))

    with pytest.raises(FixtureRestartConflict):
        _assess(rt, resources)


def test_missing_task_database_detects_present_store_replacement_between_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt, resources, submission = _crashed(tmp_path, "zero_length_task_database")
    task_root = rt.task_root(submission)
    tasks_path = task_root / "tasks.sqlite"
    tasks_path.unlink()
    execution_path = task_root / "execution.sqlite"
    assess_all = restart_module._assess_all
    calls = 0

    def replace_after_first_pass(*args: Any) -> Any:
        nonlocal calls
        result = assess_all(*args)
        calls += 1
        if calls == 1:
            replacement = task_root / "execution.sqlite.replacement"
            shutil.copyfile(execution_path, replacement)
            replacement.chmod(execution_path.stat().st_mode & 0o777)
            os.replace(replacement, execution_path)
        return result

    monkeypatch.setattr(restart_module, "_assess_all", replace_after_first_pass)
    with pytest.raises(FixtureRestartConflict, match="selected Task or Run heads changed"):
        _assess(rt, resources)
    assert calls == 2


def _register_busy_report(resources: Any, submission_id: str) -> None:
    original = resources.intents.get_submission_intent(submission_id)
    assert original is not None
    intent = original.intent
    resources.observations.register(
        FixtureDispatchObservation(
            test_only=True,
            observation_id="observation.busy",
            original=original,
            observer_identity=intent.owner_identity,
            control_revision=intent.control_revision,
            start_command_id=intent.start_command_id,
            observed_at=datetime.now(UTC),
            runner_observation=FixtureRunnerObservationClaim(
                spec_digest=intent.spec_sha256, status="BUSY"
            ),
        )
    )


def test_audited_busy_report_does_not_hide_missing_task_execution_facts(
    tmp_path: Path,
) -> None:
    rt, resources, submission = _crashed(tmp_path, "in_adapter")
    (rt.task_root(submission) / "tasks.sqlite").unlink()
    _register_busy_report(resources, submission)

    with pytest.raises(FixtureRestartConflict, match="incomplete or unsupported"):
        _assess(rt, resources)


def test_audited_busy_report_does_not_change_consistent_no_task_classification(
    tmp_path: Path,
) -> None:
    rt, resources, submission = _crashed(tmp_path, "after_intent")
    _register_busy_report(resources, submission)

    assessment = _assess(rt, resources)
    assert assessment.unresolved_submission_ids == (submission,)


def test_zero_length_task_initialization_accepts_bound_project_revision_history(
    tmp_path: Path,
) -> None:
    rt = build_runtime(tmp_path)
    submission = rt.submit("revision-two", 2)
    resources = rt.controller()._resources
    _crash_owner(rt, "zero_length_task_database")

    assessment = _assess(rt, resources)
    assert assessment.unresolved_submission_ids == (submission,)


def _report_record(spec: Any, content: bytes) -> ArtifactRecord:
    digest = hashlib.sha256(content).hexdigest()
    return ArtifactRecord(
        artifact_id=spec.report_artifact_id,
        scope=spec.scope,
        locator=artifact_locator(digest),
        content_sha256=digest,
        byte_count=len(content),
        media_type="application/json",
        created_at=spec.report_created_at,
    )


def _retain_result(
    spec: Any,
    task_resources: Any,
    record: ArtifactRecord,
    content: bytes,
    *,
    declare: bool = True,
) -> None:
    task_resources.content.save_artifact(record, content)
    current_run = task_resources.runs.get_run_bundle(spec.scope)
    assert current_run is not None
    updated_at = max(current_run.bundle.run.updated_at, record.created_at)
    bundle = current_run.bundle.model_copy(
        update={
            "artifacts": (*current_run.bundle.artifacts, record),
            "run": current_run.bundle.run.model_copy(update={"updated_at": updated_at}),
            "task": current_run.bundle.task.model_copy(update={"updated_at": updated_at}),
        }
    )
    task_resources.runs.write_run_bundle(
        ExecutionWriteRequest(
            write_id=f"write.test.result.{record.artifact_id}",
            expected_revision=current_run.storage_revision,
            bundle=bundle,
        )
    )
    if declare:
        _declare_result(spec, task_resources, record)


def _declare_result(spec: Any, task_resources: Any, record: ArtifactRecord) -> None:
    key = TaskKey(project_id=spec.task.project_id, task_id=spec.task.task_id)
    task_head = task_resources.tasks.get_task(key)
    assert task_head is not None
    reference = ArtifactReference(artifact_id=record.artifact_id, scope=spec.scope)
    task = task_head.task.model_copy(
        update={
            "result_artifact_refs": (*task_head.task.result_artifact_refs, reference),
            "updated_at": max(task_head.task.updated_at, record.created_at),
        }
    )
    task_resources.tasks.write_task(
        TaskWriteRequest(
            write_id=f"write.test.result.task.{record.artifact_id}",
            task=task,
            current_run=task_head.current_run,
            evaluation_plan_sha256=task_head.evaluation_plan_sha256,
            reason="Test result publication.",
            expected_revision=task_head.storage_revision,
        )
    )


def _retain_report(
    spec: Any, task_resources: Any, report: TaskEvaluationReport, *, declare: bool
) -> None:
    content = encode_evaluation_report(report)
    record = _report_record(spec, content)
    task_resources.content.save_artifact(record, content)
    current_run = task_resources.runs.get_run_bundle(spec.scope)
    assert current_run is not None
    updated_at = max(current_run.bundle.run.updated_at, record.created_at)
    bundle = current_run.bundle.model_copy(
        update={
            "artifacts": (*current_run.bundle.artifacts, record),
            "run": current_run.bundle.run.model_copy(update={"updated_at": updated_at}),
            "task": current_run.bundle.task.model_copy(update={"updated_at": updated_at}),
        }
    )
    task_resources.runs.write_run_bundle(
        ExecutionWriteRequest(
            write_id="write.test.report.run",
            expected_revision=current_run.storage_revision,
            bundle=bundle,
        )
    )
    if not declare:
        return
    key = TaskKey(project_id=spec.task.project_id, task_id=spec.task.task_id)
    task_head = task_resources.tasks.get_task(key)
    assert task_head is not None
    reference = ArtifactReference(artifact_id=record.artifact_id, scope=spec.scope)
    task = task_head.task.model_copy(
        update={
            "validation_artifact_refs": (reference,),
            "updated_at": max(task_head.task.updated_at, record.created_at),
        }
    )
    task_resources.tasks.write_task(
        TaskWriteRequest(
            write_id="write.test.report.task",
            task=task,
            current_run=task_head.current_run,
            evaluation_plan_sha256=task_head.evaluation_plan_sha256,
            reason="Test report publication.",
            expected_revision=task_head.storage_revision,
        )
    )


def test_orphan_evaluation_report_before_task_closure_is_a_conflict(tmp_path: Path) -> None:
    rt, resources, submission = _crashed(tmp_path, "after_receipt")
    with resources.preparer.prepare(submission) as prepared:
        task_resources = open_existing_fixture_task_resources(prepared, fixture_test_only=True)
        spec = prepared.spec
        report = TaskEvaluationReport(
            project_id=spec.task.project_id,
            task_id=spec.task.task_id,
            snapshot_id=spec.snapshot.snapshot_id,
            task_input_sha256=spec.evaluation_plan.task_input_sha256,
            plan=spec.evaluation_plan,
            results=tuple(
                ArtifactCriterionResult(
                    expectation=item,
                    actual_sha256="0" * 64,
                    actual_byte_count=0,
                )
                for item in spec.evaluation_plan.expectations
            ),
            evaluated_at=spec.evaluated_at,
        )
        _retain_report(spec, task_resources, report, declare=False)

    with pytest.raises(FixtureRestartConflict, match="published artifacts"):
        _assess(rt, resources)


def test_forged_report_with_complete_results_is_a_conflict(tmp_path: Path) -> None:
    rt, resources, submission = _crashed(tmp_path, "after_receipt")
    with resources.preparer.prepare(submission) as prepared:
        task_resources = open_existing_fixture_task_resources(prepared, fixture_test_only=True)
        spec = prepared.spec
        key = TaskKey(project_id=spec.task.project_id, task_id=spec.task.task_id)
        for output in spec.outputs:
            _retain_result(spec, task_resources, output.record, output.content)
        task_head = task_resources.tasks.get_task(key)
        assert task_head is not None
        valid_report = evaluate_fixture_task(
            task_head.task,
            spec.evaluation_plan,
            task_resources.runs,
            task_resources.content,
            evaluated_at=spec.evaluated_at,
            fixture_test_only=True,
        )
        forged_report = valid_report.model_copy(
            update={
                "results": tuple(
                    item.model_copy(update={"actual_sha256": "0" * 64, "actual_byte_count": 0})
                    for item in valid_report.results
                )
            }
        )
        _retain_report(spec, task_resources, forged_report, declare=True)

    with pytest.raises(FixtureRestartConflict, match="does not match verified results"):
        _assess(rt, resources)


def test_partial_result_publication_prefixes_after_receipt_remain_unresolved(
    tmp_path: Path,
) -> None:
    rt, resources, submission = _crashed(tmp_path, "after_receipt")

    def apply(step: Callable[[Any, Any, Any], None]) -> None:
        # The assessment needs the preparation lock, so each step releases it first.
        with resources.preparer.prepare(submission) as prepared:
            task_resources = open_existing_fixture_task_resources(prepared, fixture_test_only=True)
            for output in prepared.spec.outputs:
                step(prepared.spec, task_resources, output)
        assert _assess(rt, resources).unresolved_submission_ids == (submission,)

    assert _assess(rt, resources).unresolved_submission_ids == (submission,)
    # Content bytes only, then the Run artifact without its Task reference, then the reference.
    apply(lambda spec, tr, output: tr.content.save_artifact(output.record, output.content))
    apply(
        lambda spec, tr, output: _retain_result(
            spec, tr, output.record, output.content, declare=False
        )
    )
    apply(lambda spec, tr, output: _declare_result(spec, tr, output.record))
    with resources.preparer.prepare(submission) as prepared:
        spec = prepared.spec
        task_head = open_existing_fixture_task_resources(
            prepared, fixture_test_only=True
        ).tasks.get_task(TaskKey(project_id=spec.task.project_id, task_id=spec.task.task_id))
        assert task_head is not None
        assert len(task_head.task.result_artifact_refs) == len(spec.outputs)
        assert task_head.task.validation_artifact_refs == ()


def test_validation_reference_committed_while_the_run_is_nonterminal_is_unresolved(
    tmp_path: Path,
) -> None:
    rt, resources, submission = _crashed(tmp_path, "after_receipt")
    with resources.preparer.prepare(submission) as prepared:
        task_resources = open_existing_fixture_task_resources(prepared, fixture_test_only=True)
        spec = prepared.spec
        key = TaskKey(project_id=spec.task.project_id, task_id=spec.task.task_id)
        for output in spec.outputs:
            _retain_result(spec, task_resources, output.record, output.content)
        task_head = task_resources.tasks.get_task(key)
        assert task_head is not None
        report = evaluate_fixture_task(
            task_head.task,
            spec.evaluation_plan,
            task_resources.runs,
            task_resources.content,
            evaluated_at=spec.evaluated_at,
            fixture_test_only=True,
        )
        _retain_report(spec, task_resources, report, declare=True)
        run = task_resources.runs.get_run_bundle(spec.scope)
        task_head = task_resources.tasks.get_task(key)
        assert run is not None and task_head is not None
        assert run.bundle.run.state not in ("COMPLETED", "FAILED", "CANCELLED")
        assert task_head.task.validation_artifact_refs == (
            ArtifactReference(artifact_id=spec.report_artifact_id, scope=spec.scope),
        )
        assert task_head.closure is None

    assessment = _assess(rt, resources)
    assert assessment.unresolved_submission_ids == (submission,)
    assert assessment.settled_submission_ids == ()


def test_valid_complete_publication_after_receipt_remains_unresolved(tmp_path: Path) -> None:
    rt, resources, submission = _crashed(tmp_path, "before_closure")
    with resources.preparer.prepare(submission) as prepared:
        spec = prepared.spec
        task_resources = open_existing_fixture_task_resources(prepared, fixture_test_only=True)
        task_key = TaskKey(project_id=spec.task.project_id, task_id=spec.task.task_id)
        task = task_resources.tasks.get_task(task_key)
        run = task_resources.runs.get_run_bundle(spec.scope)
        assert task is not None and task.closure is None
        assert task.task.result_artifact_refs == tuple(
            ArtifactReference(artifact_id=item.record.artifact_id, scope=spec.scope)
            for item in spec.outputs
        )
        assert task.task.validation_artifact_refs == (
            ArtifactReference(artifact_id=spec.report_artifact_id, scope=spec.scope),
        )
        assert run is not None and len(run.bundle.artifacts) == len(spec.outputs) + 1

    assessment = _assess(rt, resources)
    assert assessment.unresolved_submission_ids == (submission,)


def test_conflicting_original_still_rejects_start_and_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt, resources, submission = _crashed(tmp_path, "in_adapter")
    root = rt.task_root(submission)
    with (root / "tasks.sqlite").open("r+b") as handle:
        handle.write(b"not a sqlite database header, deliberately corrupted!!")
    before = resources.control.get_head()
    start = command("command.conflict.start", "START", 1, seconds=60.0)
    register(resources.control, start)

    status = _OwnerCandidate(resources, lambda: False, None).run(start.command_id)

    retained = resources.control.get_command(start.command_id)
    assert status == 0
    assert retained is not None and retained.outcome == "REJECTED"
    assert retained.reason == "retained fixture work is inconsistent"
    after = resources.control.get_head()
    assert after.owner == before.owner and after.last_generation == before.last_generation


@pytest.mark.parametrize("make_observation_status", [_unknown_observation, _match_observation])
def test_unresolved_original_does_not_override_a_present_or_unknown_previous_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_observation_status: Any
) -> None:
    rt, resources, _submission = _crashed(tmp_path, "in_adapter")
    before = resources.control.get_head()
    start = command("command.process.start", "START", 1, seconds=60.0)
    register(resources.control, start)
    monkeypatch.setattr(
        "agent_harness.runtime.fixture_owner.observe_process", make_observation_status
    )

    status = _OwnerCandidate(resources, lambda: False, None).run(start.command_id)

    retained = resources.control.get_command(start.command_id)
    assert status == 0
    assert retained is not None and retained.outcome == "REJECTED"
    assert retained.reason == "prior owner process is present or unknown"
    after = resources.control.get_head()
    assert after.owner == before.owner and after.last_generation == before.last_generation


def _mutate_task_facts(
    monkeypatch: pytest.MonkeyPatch, mutate: Callable[[Any], Any], *, head_only: bool = False
) -> None:
    """Present mutated current Task facts through the head read and the receipt read alike."""
    original_head = SQLiteTaskStore.get_task
    original_revision = SQLiteTaskStore.get_task_revision

    def head(store: SQLiteTaskStore, key: TaskKey) -> Any:
        stored = original_head(store, key)
        return None if stored is None else mutate(stored)

    def revision(store: SQLiteTaskStore, key: TaskKey, number: int) -> Any:
        receipt = original_revision(store, key, number)
        if receipt is None or head_only:
            return receipt
        return receipt.model_copy(update={"stored": mutate(receipt.stored)})

    monkeypatch.setattr(SQLiteTaskStore, "get_task", head)
    monkeypatch.setattr(SQLiteTaskStore, "get_task_revision", revision)


def _with_closure(stored: Any, **changes: Any) -> Any:
    if stored.closure is None:
        return stored
    return stored.model_copy(update={"closure": stored.closure.model_copy(update=changes)})


@pytest.mark.parametrize(
    "pin",
    ["task_state", "evaluation_plan", "closure_fingerprint", "closure_run_revision"],
)
def test_nonterminal_task_with_closure_and_mutated_pins_are_conflicts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pin: str
) -> None:
    rt, _controller, resources = _settled_history(tmp_path)

    def mutate(stored: Any) -> Any:
        if stored.closure is None:
            return stored
        if pin == "task_state":
            return stored.model_copy(
                update={"task": stored.task.model_copy(update={"state": "RUNNING"})}
            )
        if pin == "evaluation_plan":
            return stored.model_copy(update={"evaluation_plan_sha256": "0" * 64})
        if pin == "closure_fingerprint":
            return _with_closure(stored, invocation_fingerprint="f" * 64)
        return _with_closure(stored, run_storage_revision=stored.closure.run_storage_revision + 1)

    _mutate_task_facts(monkeypatch, mutate)
    with pytest.raises(FixtureRestartConflict):
        _assess(rt, resources)


def test_forged_closed_head_that_disagrees_with_its_receipt_is_a_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt, _controller, resources = _settled_history(tmp_path)
    _mutate_task_facts(
        monkeypatch,
        lambda stored: _with_closure(stored, invocation_fingerprint="f" * 64),
        head_only=True,
    )
    with pytest.raises(FixtureRestartConflict, match="disagrees with its receipt"):
        _assess(rt, resources)


def test_corrupt_task_store_refuses_restart(tmp_path: Path) -> None:
    rt, _controller, resources = _settled_history(tmp_path)
    database = rt.task_root("submission.settled") / "tasks.sqlite"
    with database.open("r+b") as handle:
        handle.write(b"not a sqlite database header, deliberately corrupted!!")

    with pytest.raises(FixtureRestartConflict, match="incomplete or unsupported"):
        _assess(rt, resources)


def test_wrong_spec_task_store_refuses_restart(tmp_path: Path) -> None:
    rt, _controller, resources = _settled_history(tmp_path, ("alpha", "beta"))
    alpha = rt.task_root("submission.alpha")
    beta = rt.task_root("submission.beta")
    for name in ("tasks.sqlite", "execution.sqlite", "invocations.sqlite"):
        shutil.copyfile(beta / name, alpha / name)
        (alpha / name).chmod((beta / name).stat().st_mode & 0o777)

    with pytest.raises(FixtureRestartConflict, match="conflicts with retained facts"):
        _assess(rt, resources)


def _spawn_crash(rt: Any, script: str, command_id: str) -> None:
    child = subprocess.Popen(
        [sys.executable, "-I", "-c", script, str(rt.root), RUNTIME, command_id],
        env={},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        assert child.wait(30.0) == -signal.SIGKILL
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()


def _dead_starting_owner(rt: Any, resources: Any) -> tuple[Any, Any]:
    old_start = command("command.dead.old-start", "START", 0, seconds=60.0)
    register(resources.control, old_start)
    _spawn_crash(rt, _CRASH_AFTER_CLAIM, old_start.command_id)
    head = resources.control.get_head()
    assert head.owner is not None and head.owner.state == "STARTING"
    assert observe_process(head.owner.process).status == "ABSENT"
    return old_start, head


def test_unknown_previous_process_refuses_recovery_of_a_nonterminal_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = build_runtime(tmp_path)
    resources = rt.controller()._resources
    old_start, old_head = _dead_starting_owner(rt, resources)
    start = command("command.unknown.next", "START", 1, seconds=60.0)
    register(resources.control, start)
    monkeypatch.setattr("agent_harness.runtime.fixture_owner.observe_process", _unknown_observation)

    status = _OwnerCandidate(resources, lambda: False, None).run(start.command_id)

    retained = resources.control.get_command(start.command_id)
    assert status == 0
    assert retained is not None and retained.outcome == "REJECTED"
    assert retained.reason == "prior owner process is present or unknown"
    head = resources.control.get_head()
    assert head.owner == old_head.owner and head.last_generation == 1
    prior = resources.control.get_command(old_start.command_id)
    assert prior is not None and prior.outcome == "PENDING"


def test_held_runtime_lease_makes_the_candidate_exit_without_changes(tmp_path: Path) -> None:
    rt = build_runtime(tmp_path)
    resources = rt.controller()._resources
    old_start, old_head = _dead_starting_owner(rt, resources)
    start = command("command.lease.next", "START", 1, seconds=60.0)
    register(resources.control, start)
    before = resources.control.get_head()

    lease = LocalOwnerLock(rt.root).acquire()
    try:
        status = _OwnerCandidate(resources, lambda: False, None).run(start.command_id)
    finally:
        lease.close()

    assert status == 0
    assert resources.control.get_head() == before
    for command_id in (start.command_id, old_start.command_id):
        retained = resources.control.get_command(command_id)
        assert retained is not None and retained.outcome == "PENDING"
    assert before.owner == old_head.owner


def test_stale_start_target_is_rejected_without_recovery_or_claim(tmp_path: Path) -> None:
    rt = build_runtime(tmp_path)
    resources = rt.controller()._resources
    old_start, old_head = _dead_starting_owner(rt, resources)
    stale = command("command.stale.start", "START", 0, seconds=60.0)
    register(resources.control, stale)

    status = _OwnerCandidate(resources, lambda: False, None).run(stale.command_id)

    retained = resources.control.get_command(stale.command_id)
    assert status == 0
    assert retained is not None and retained.outcome == "REJECTED"
    assert retained.reason == "START targets a different generation"
    head = resources.control.get_head()
    assert head.owner == old_head.owner and head.last_generation == 1
    prior = resources.control.get_command(old_start.command_id)
    assert prior is not None and prior.outcome == "PENDING"


_BOUNDARIES = [
    ("recover", "process_match"),
    ("recover", "candidate_identity"),
    ("recover", "deadline"),
    ("claim_fresh", "candidate_identity"),
    ("claim_fresh", "deadline"),
    ("claim_after_recovery", "process_match"),
    ("claim_after_recovery", "candidate_identity"),
    ("claim_after_recovery", "deadline"),
]


@pytest.mark.parametrize(("stage", "change"), _BOUNDARIES)
def test_identity_or_deadline_change_at_recovery_and_claim_boundaries_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str, change: str
) -> None:
    rt = build_runtime(tmp_path)
    resources = rt.controller()._resources
    old_start = None
    previous = None
    generation = 0
    if stage == "recover":
        old_start, old_head = _dead_starting_owner(rt, resources)
        previous, generation = old_head.owner, 1
        start = command("command.boundary.next", "START", 1, seconds=2.0)
        register(resources.control, start)
    elif stage == "claim_fresh":
        start = command("command.boundary.next", "START", 0, seconds=2.0)
        register(resources.control, start)
    else:
        old_start, _ = _dead_starting_owner(rt, resources)
        # The setup child must reach RECOVER_ABANDONED before this START expires, even under
        # heavy load; only the deadline case below then waits for the expiry.
        start = command("command.boundary.next", "START", 1, seconds=15.0)
        register(resources.control, start)
        _spawn_crash(rt, _CRASH_AFTER_RECOVERY, start.command_id)
        fenced = resources.control.get_head()
        assert fenced.owner is not None and fenced.owner.state == "FAILED"
        assert fenced.recovery_only
        previous, generation = fenced.owner, 1

    state = {"changed": False, "calls": 0}
    original_assess = restart_module.assess_fixture_restart

    def change_after_guard_assessment(*args: Any, **kwargs: Any) -> Any:
        result = original_assess(*args, **kwargs)
        state["calls"] += 1
        if state["calls"] == 2:
            state["changed"] = True
            if change == "deadline":
                remaining = (start.deadline - datetime.now(UTC)).total_seconds()
                time.sleep(max(0.0, remaining) + 0.05)
        return result

    real_observe = observe_process
    real_identity = read_current_process_identity

    def observe(identity: Any) -> Any:
        if state["changed"] and change == "process_match":
            return _match_observation(identity)
        return real_observe(identity)

    def current_identity() -> Any:
        identity = real_identity()
        if state["changed"] and change == "candidate_identity":
            return identity.model_copy(update={"pid": identity.pid + 1})
        return identity

    monkeypatch.setattr(
        "agent_harness.runtime.fixture_owner.assess_fixture_restart", change_after_guard_assessment
    )
    monkeypatch.setattr("agent_harness.runtime.fixture_owner.observe_process", observe)
    monkeypatch.setattr(
        "agent_harness.runtime.fixture_owner.read_current_process_identity", current_identity
    )

    status = _OwnerCandidate(resources, lambda: False, None).run(start.command_id)

    head = resources.control.get_head()
    retained = resources.control.get_command(start.command_id)
    assert head.last_generation == generation
    assert head.owner == previous
    assert retained is not None and retained.outcome in ("PENDING", "REJECTED")
    if change == "deadline":
        # Normally the expiry is caught by the guard (status 2); under heavy load the
        # candidate may already have expired the START earlier (status 0). Never a claim.
        assert (status, state["calls"] == 2) in ((2, True), (0, False))
    else:
        assert state["calls"] == 2
        assert status == 2
        assert retained.outcome == "PENDING"
    if old_start is not None:
        prior = resources.control.get_command(old_start.command_id)
        expected = "UNKNOWN" if stage == "claim_after_recovery" else "PENDING"
        assert prior is not None and prior.outcome == expected


@pytest.mark.parametrize("change", ["signal", "candidate_identity"])
def test_signal_or_identity_change_at_ready_never_acknowledges_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    rt = build_runtime(tmp_path)
    resources = rt.controller()._resources
    start = command("command.ready.boundary", "START", 0, seconds=60.0)
    register(resources.control, start)
    interrupted = threading.Event()
    state = {"changed": False, "calls": 0}
    original_assess = restart_module.assess_fixture_restart

    def change_after_ready_assessment(*args: Any, **kwargs: Any) -> Any:
        result = original_assess(*args, **kwargs)
        state["calls"] += 1
        if state["calls"] == 3:
            state["changed"] = True
            interrupted.set() if change == "signal" else None
        return result

    real_identity = read_current_process_identity

    def current_identity() -> Any:
        identity = real_identity()
        if state["changed"] and change == "candidate_identity":
            return identity.model_copy(update={"pid": identity.pid + 1})
        return identity

    monkeypatch.setattr(
        "agent_harness.runtime.fixture_owner.assess_fixture_restart", change_after_ready_assessment
    )
    monkeypatch.setattr(
        "agent_harness.runtime.fixture_owner.read_current_process_identity", current_identity
    )

    status = _OwnerCandidate(resources, interrupted.is_set, None).run(start.command_id)

    head = resources.control.get_head()
    retained = resources.control.get_command(start.command_id)
    assert status == 2 and state["calls"] == 3
    assert head.last_generation == 1
    assert head.owner is not None and head.owner.state != "RUNNING"
    assert retained is not None and retained.outcome != "SUCCEEDED"
    if change == "signal":
        assert head.owner.state == "RECOVERY_REQUIRED"
        assert retained.outcome == "UNKNOWN"
