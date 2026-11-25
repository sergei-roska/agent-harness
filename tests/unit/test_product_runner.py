"""PRODUCT runner (M2-03d3a): explicit-call flow over real stores, git workspace and fakes."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

import pytest
from product_runner_support import (
    PROJECT,
    NotStartedError,
    RunnerEnv,
    after_quota_backoff,
    fast_quota_settings,
    later,
    make_env,
    raw_git,
    reading,
    submit,
)

from agent_harness.core.product_runner_types import RunnerBusy, RunnerConflict, RunnerRefused

pytestmark = pytest.mark.filterwarnings("ignore")


async def to_review(env: RunnerEnv) -> Any:
    """Submit, run one successful scripted Attempt, return the outcome (waiting for review)."""
    await submit(env)
    env.factory_queue.append(env.scripted(write={"greeting.txt": "hello\n"}, message="All done."))
    return await env.runner.run(env.key())


async def test_happy_path_approve_completes_the_task(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    outcome = await to_review(env)
    assert outcome.status == "WAITING_FOR_APPROVAL"
    head = env.head()
    assert head.task.state == "WAITING_FOR_APPROVAL" and head.review is None
    assert head.task.runner_kind == "PRODUCT"
    bundle = env.bundle()
    assert [s.state for s in bundle.steps] == ["COMPLETED"]
    assert [a.outcome for a in bundle.attempts] == ["SUCCEEDED"]
    assert [a.attempt_id for a in bundle.attempts] == ["attempt.1.1"]
    # the workspace holds a checkpoint commit with the file the adapter wrote
    workspace = env.workspaces.resolve("task-workspace:task.one")
    assert (workspace / "greeting.txt").read_text() == "hello\n"
    branch_files = raw_git(env.repository, "ls-tree", "-r", "--name-only", "harness/task.one")
    assert "greeting.txt" in branch_files.split()

    closed = await env.runner.record_review(env.key(), decision="APPROVED", actor_id="user.owner")
    assert closed.status == "CLOSED" and closed.task_state == "COMPLETED"
    final = env.head()
    assert final.task.state == "COMPLETED" and final.review is not None
    assert final.review.decision == "APPROVED"
    assert final.closure is not None and final.closure.evaluation is not None
    assert final.closure.evaluation.outcome == "PASSED"
    assert env.bundle().run.state == "COMPLETED"
    # a closed Task stays closed; repeating the calls is harmless
    again = await env.runner.run(env.key())
    assert again.status == "CLOSED"
    repeat = await env.runner.record_review(env.key(), decision="APPROVED", actor_id="user.owner")
    assert repeat.status == "CLOSED"


async def test_review_binds_initial_decision_and_replay_to_exact_result_identity(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    await to_review(env)
    result_reference = env.head().task.result_artifact_refs[-1]
    result_record = env.execution_store.get_artifact(result_reference)
    assert result_record is not None

    with pytest.raises(RunnerConflict):
        await env.runner.record_review(
            env.key(),
            decision="APPROVED",
            actor_id="user.owner",
            expected_result_artifact_id="artifact.changed",
            expected_result_artifact_sha256=result_record.content_sha256,
        )
    with pytest.raises(RunnerConflict):
        await env.runner.record_review(
            env.key(),
            decision="APPROVED",
            actor_id="user.owner",
            expected_result_artifact_id=result_reference.artifact_id,
            expected_result_artifact_sha256="0" * 64,
        )
    assert env.head().task.state == "WAITING_FOR_APPROVAL"
    assert env.head().review is None

    closed = await env.runner.record_review(
        env.key(),
        decision="APPROVED",
        actor_id="user.owner",
        expected_result_artifact_id=result_reference.artifact_id,
        expected_result_artifact_sha256=result_record.content_sha256,
    )
    replay = await env.runner.record_review(
        env.key(),
        decision="APPROVED",
        actor_id="user.owner",
        expected_result_artifact_id=result_reference.artifact_id,
        expected_result_artifact_sha256=result_record.content_sha256,
    )
    assert closed.status == replay.status == "CLOSED"
    with pytest.raises(RunnerConflict):
        await env.runner.record_review(
            env.key(),
            decision="APPROVED",
            actor_id="user.owner",
            expected_result_artifact_id=result_reference.artifact_id,
            expected_result_artifact_sha256="1" * 64,
        )


async def test_reject_fails_the_task_with_a_failed_report(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    await to_review(env)
    closed = await env.runner.record_review(env.key(), decision="REJECTED", actor_id="user.owner")
    assert closed.task_state == "FAILED"
    final = env.head()
    assert final.closure is not None and final.closure.evaluation is not None
    assert final.closure.evaluation.outcome == "FAILED"
    assert env.bundle().run.state == "COMPLETED"


async def test_a_different_decision_after_the_stored_one_is_refused(tmp_path: Path) -> None:
    from agent_harness.core.product_runner_types import RunnerOutcome  # noqa: F401
    from agent_harness.core.task_closure import TaskClosureConflict

    env = make_env(tmp_path)
    await to_review(env)
    await env.runner.record_review(env.key(), decision="APPROVED", actor_id="user.owner")
    with pytest.raises((TaskClosureConflict, RunnerRefused)):
        await env.runner.record_review(env.key(), decision="REJECTED", actor_id="user.owner")


async def test_existing_only_runner_lock_directories_are_not_created(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    project_lock_dir = env.state_root / "runner-locks" / PROJECT
    project_lock_dir.mkdir(mode=0o700, parents=True)
    project_lock_dir.rmdir()
    runner = env.new_runner(existing_only_directories=True)
    with pytest.raises(RunnerRefused, match="required Product Runtime directory"):
        await runner.run(env.key())
    assert not project_lock_dir.exists()

    global_lock_dir = env.state_root / "runner-locks"
    project_lock_dir.mkdir(mode=0o700)
    project_lock_dir.chmod(0o700)
    shutil.rmtree(global_lock_dir)
    with pytest.raises(RunnerRefused, match="required Product Runtime directory"):
        env.new_runner(existing_only_directories=True)
    assert not global_lock_dir.exists()


async def test_default_runner_creates_its_lock_directories(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    global_lock_dir = env.state_root / "runner-locks"
    shutil.rmtree(global_lock_dir)
    assert not global_lock_dir.exists()
    env.runner = env.new_runner()
    assert global_lock_dir.is_dir()
    await to_review(env)
    assert (global_lock_dir / PROJECT).is_dir()


async def test_submission_requires_an_acceptance_criterion(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    with pytest.raises(RunnerRefused, match="acceptance criterion"):
        await submit(env, acceptance_criteria=())
    with pytest.raises(RunnerRefused, match="acceptance criterion"):
        await submit(env, acceptance_criteria=("  ",))
    assert env.task_store.get_task(env.key()) is None


async def test_submission_pins_the_review_plan_and_is_repeatable(tmp_path: Path) -> None:
    from agent_harness.contracts.evaluation import UserReviewPlan, product_task_input_sha256

    env = make_env(tmp_path)
    key = await submit(env)
    head = env.head()
    assert head.task.state == "RUNNING" and head.current_run is not None
    pending = head.task.model_copy(update={"state": "PENDING"})
    expected = UserReviewPlan(task_input_sha256=product_task_input_sha256(pending)).plan_sha256
    assert head.evaluation_plan_sha256 == expected
    assert await submit(env) == key  # an exact repeat changes nothing
    assert env.head().storage_revision == head.storage_revision
    with pytest.raises(RunnerRefused, match="different inputs"):
        await submit(env, goal="Another goal.")


async def test_the_runner_lock_refuses_a_second_concurrent_call(tmp_path: Path) -> None:
    import asyncio

    env = make_env(tmp_path)
    await submit(env)
    gate = asyncio.Event()
    env.factory_queue.append(env.scripted(gate=gate))
    first = asyncio.create_task(env.runner.run(env.key()))
    for _ in range(200):
        await asyncio.sleep(0.01)
        if env.contexts:
            break
    with pytest.raises(RunnerBusy):
        await env.runner.run(env.key())
    gate.set()
    outcome = await first
    assert outcome.status == "WAITING_FOR_APPROVAL"


async def test_runner_coholds_task_lock_and_generation_lease_until_fake_visit_settles(
    tmp_path: Path,
) -> None:
    import asyncio

    import agent_harness.core.product_runner as product_runner_module
    from agent_harness.runtime.product_process_use_gate import (
        ProductProcessUseGate,
        ProductProcessUseGateError,
    )

    env = make_env(tmp_path)
    key = await submit(env)
    release_fake = asyncio.Event()
    adapters: list[Any] = []

    def build_blocked_adapter(context: Any) -> Any:
        adapter = env.scripted(gate=release_fake)(context)
        adapters.append(adapter)
        return adapter

    env.factory_queue.append(build_blocked_adapter)
    gate = ProductProcessUseGate("generation.test")
    env.runner = env.new_runner(process_use_gate=gate, process_use_generation="generation.test")

    visit = asyncio.create_task(env.runner.run(key))
    for _ in range(200):
        if adapters and adapters[0].executed:
            break
        await asyncio.sleep(0.01)
    assert adapters and adapters[0].executed
    lease = gate._active_lease
    assert lease is not None
    assert lease._owner_task is visit
    active_task_locks = [
        state
        for state in product_runner_module._PRODUCT_TASK_LOCK_CAPABILITIES.values()
        if state.key == key
    ]
    assert len(active_task_locks) == 1
    assert active_task_locks[0].owner_task is visit

    async def foreign_release() -> None:
        with pytest.raises(ProductProcessUseGateError, match="another task"):
            gate.release(lease)

    await asyncio.create_task(foreign_release())
    assert gate._active_lease is lease
    assert not visit.done()
    release_fake.set()
    assert (await visit).status == "WAITING_FOR_APPROVAL"
    assert gate._active_lease is None


async def test_due_quota_visit_holds_generation_lease_while_observer_settles(
    tmp_path: Path,
) -> None:
    import asyncio
    from datetime import timedelta

    from agent_harness.core.product_runner_types import ProductRunnerSettings
    from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate

    settings = ProductRunnerSettings(quota_backoff_seconds=1, quota_backoff_max_seconds=1)
    env = make_env(tmp_path, default_reading=reading("EXHAUSTED"), settings=settings)
    key = await submit(env)
    assert (await env.runner.run(key)).status == "WAITING_FOR_QUOTA"
    wait = await env.runner.quota_wait(key)
    assert wait is not None
    observer_started = asyncio.Event()
    release_observer = asyncio.Event()

    async def blocking_observer(_profile_id: str) -> Any:
        observer_started.set()
        await release_observer.wait()
        return reading("EXHAUSTED")

    gate = ProductProcessUseGate("generation.test")
    env.runner = env.new_runner(
        quota_observer=blocking_observer,
        clock=lambda: wait.next_check_at + timedelta(seconds=1),
        process_use_gate=gate,
        process_use_generation="generation.test",
    )
    visit = asyncio.create_task(env.runner.visit_due_quota_wait(key))
    await asyncio.wait_for(observer_started.wait(), timeout=1)
    lease = gate._active_lease
    assert lease is not None and lease._owner_task is visit
    assert not visit.done()
    release_observer.set()
    outcome = await visit
    assert outcome is not None and outcome.status == "WAITING_FOR_QUOTA"
    assert gate._active_lease is None


async def test_task_lock_capability_revalidates_only_its_bound_task(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    key = env.key()

    with env.runner._lock(key) as capability:
        assert capability.task_key == key
        assert not hasattr(capability, "fd")
        assert not hasattr(capability, "_state_for")
        capability.revalidate(key)
        with pytest.raises(RunnerRefused, match="different Task"):
            capability.revalidate(env.key(task_id="task.other"))


async def test_task_lock_capability_cannot_be_forged_by_direct_construction(
    tmp_path: Path,
) -> None:
    import asyncio

    from agent_harness.core.product_runner import _ProductTaskLockCapability

    env = make_env(tmp_path)
    owner = asyncio.current_task()
    assert owner is not None
    with pytest.raises(RunnerRefused, match="issued only by ProductRunner._lock"):
        _ProductTaskLockCapability(env.key(), owner, -1, tmp_path / "fake.lock", 1, 2)
    forged = object.__new__(_ProductTaskLockCapability)
    with pytest.raises(RunnerRefused, match="no longer held"):
        forged.revalidate()


async def test_task_lock_capability_rejects_foreign_task_use(tmp_path: Path) -> None:
    import asyncio

    env = make_env(tmp_path)
    with env.runner._lock(env.key()) as capability:

        async def foreign_use() -> None:
            with pytest.raises(RunnerRefused, match="another asyncio task"):
                capability.revalidate()
            with pytest.raises(RunnerRefused, match="another asyncio task"):
                _ = capability.task_key

        await asyncio.create_task(foreign_use())


async def test_task_lock_capability_expires_when_its_context_releases(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    with env.runner._lock(env.key()) as capability:
        capability.revalidate()

    with pytest.raises(RunnerRefused, match="no longer held"):
        capability.revalidate()
    with pytest.raises(RunnerRefused, match="no longer held"):
        _ = capability.task_key


async def test_task_lock_capability_rejects_replaced_lock_path(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    key = env.key()
    lock_path = env.state_root / "runner-locks" / key.project_id / f"{key.task_id}.lock"

    with env.runner._lock(key) as capability:
        lock_path.unlink()
        lock_path.write_bytes(b"replacement")
        with pytest.raises(RunnerRefused, match="path identity changed"):
            capability.revalidate()


async def test_task_lock_capability_rejects_a_competing_flock_holder(tmp_path: Path) -> None:
    import fcntl
    import os

    import agent_harness.core.product_runner as product_runner_module

    env = make_env(tmp_path)
    key = env.key()
    lock_path = env.state_root / "runner-locks" / key.project_id / f"{key.task_id}.lock"

    with env.runner._lock(key) as capability:
        state = product_runner_module._PRODUCT_TASK_LOCK_CAPABILITIES[capability]
        fcntl.flock(state.descriptor, fcntl.LOCK_UN)
        competing_descriptor = os.open(lock_path, os.O_RDWR | getattr(os, "O_NOFOLLOW", 0))
        try:
            fcntl.flock(competing_descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with pytest.raises(RunnerRefused, match="flock is no longer held"):
                capability.revalidate()
        finally:
            fcntl.flock(competing_descriptor, fcntl.LOCK_UN)
            os.close(competing_descriptor)


async def test_task_lock_capability_uses_anchor_after_original_fd_is_reused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import os

    env = make_env(tmp_path)
    key = env.key()
    original_dup = os.dup
    original_descriptor: int | None = None

    def capture_dup(descriptor: int) -> int:
        nonlocal original_descriptor
        original_descriptor = descriptor
        return original_dup(descriptor)

    monkeypatch.setattr(os, "dup", capture_dup)
    replacement_descriptor: int | None = None
    with env.runner._lock(key) as capability:
        assert original_descriptor is not None
        with pytest.raises(OSError):
            os.fstat(original_descriptor)
        replacement_descriptor = os.open(os.devnull, os.O_RDONLY)
        assert replacement_descriptor == original_descriptor
        capability.revalidate(key)

    assert replacement_descriptor is not None
    try:
        os.fstat(replacement_descriptor)
    finally:
        os.close(replacement_descriptor)


# ---- quota gate, switching, waiting -----------------------------------------------------


async def test_a_quota_failure_switches_to_the_second_agent(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    await submit(env)
    env.factory_queue.extend([env.fake("VERIFIED_QUOTA"), env.fake("SUCCESS")])
    outcome = await env.runner.run(env.key())
    assert outcome.status == "WAITING_FOR_APPROVAL"
    bundle = env.bundle()
    assert [(s.agent_id, s.state, s.end_reason) for s in bundle.steps] == [
        ("agent.alpha", "FAILED", "QUOTA"),
        ("agent.beta", "COMPLETED", None),
    ]
    assert [(a.attempt_id, a.agent_id, a.outcome) for a in bundle.attempts] == [
        ("attempt.1.1", "agent.alpha", "FAILED"),
        ("attempt.2.1", "agent.beta", "SUCCEEDED"),
    ]
    assert [c.agent.agent_id for c in env.contexts] == ["agent.alpha", "agent.beta"]
    # the second Step carries the Task text and a continuation block (D9)
    second = env.invocation_store.get_invocation_for_attempt(bundle.run.scope, "attempt.2.1")
    assert second is not None
    text = second.plan.request.instructions
    assert "Add a greeting file." in text and "Continuation of earlier work" in text
    assert "Global rules." in text and "Role rules." in text
    closed = await env.runner.record_review(env.key(), decision="APPROVED", actor_id="user.owner")
    assert closed.task_state == "COMPLETED"


async def test_all_profiles_exhausted_waits_for_quota_with_the_earliest_hint(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    early, late = later(3600), later(7200)
    env.observer.answers = {
        "profile.alpha": reading("EXHAUSTED", reset_at=late),
        "profile.beta": reading("EXHAUSTED", reset_at=early),
    }
    await submit(env)
    outcome = await env.runner.run(env.key())
    assert outcome.status == "WAITING_FOR_QUOTA" and outcome.reset_hint == early
    assert env.head().task.state == "WAITING_FOR_QUOTA"
    assert env.bundle().steps == () and env.contexts == []
    # still exhausted: nothing changes, nothing is written
    revision = env.head().storage_revision
    again = await env.runner.run(env.key())
    assert again.status == "WAITING_FOR_QUOTA" and env.head().storage_revision == revision
    # a profile becomes available again: the same call resumes the Task
    env.observer.answers["profile.alpha"] = reading("AVAILABLE")
    env.factory_queue.append(env.fake("SUCCESS"))
    resumed = await env.runner.run(env.key())
    assert resumed.status == "WAITING_FOR_APPROVAL"
    assert [a.agent_id for a in env.bundle().attempts] == ["agent.alpha"]


async def test_quota_failure_with_nobody_else_waits_then_resumes_in_the_same_step(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path, profiles=("alpha",), settings=fast_quota_settings())
    await submit(env)
    env.factory_queue.append(env.fake("VERIFIED_QUOTA"))
    env.observer.answers = {}
    env.observer.default = reading("AVAILABLE")
    # the only profile is excluded for the round that follows its own quota failure
    outcome = await env.runner.run(env.key())
    assert outcome.status == "WAITING_FOR_QUOTA"
    bundle = env.bundle()
    assert [s.state for s in bundle.steps] == ["RUNNING"]
    assert [a.outcome for a in bundle.attempts] == ["FAILED"]
    # later the profile is eligible again: a new Attempt of the same Step
    env.factory_queue.append(env.fake("SUCCESS"))
    await after_quota_backoff()
    env.runner = env.new_runner()
    resumed = await env.runner.run(env.key())
    assert resumed.status == "WAITING_FOR_APPROVAL"
    bundle = env.bundle()
    assert [a.attempt_id for a in bundle.attempts] == ["attempt.1.1", "attempt.1.2"]
    assert [s.state for s in bundle.steps] == ["COMPLETED"]


async def test_same_profile_continuation_carries_checkpoint_diff_and_previous_message(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path, profiles=("alpha",), settings=fast_quota_settings())
    await submit(env)
    env.factory_queue.extend(
        [
            env.scripted(
                outcome="QUOTA",
                write={"checkpoint.txt": "safe checkpoint\n"},
                message="Stopped at the quota boundary.",
            ),
            env.scripted(message="Continued from the checkpoint."),
        ]
    )
    env.observer.default = reading("AVAILABLE")
    waiting = await env.runner.run(env.key())
    assert waiting.status == "WAITING_FOR_QUOTA"
    await after_quota_backoff()
    env.runner = env.new_runner()
    outcome = await env.runner.run(env.key())
    assert outcome.status == "WAITING_FOR_APPROVAL"
    bundle = env.bundle()
    assert [attempt.attempt_id for attempt in bundle.attempts] == ["attempt.1.1", "attempt.1.2"]
    second = env.invocation_store.get_invocation_for_attempt(bundle.run.scope, "attempt.1.2")
    assert second is not None
    instructions = second.plan.request.instructions
    assert "Diff against the base:" in instructions
    assert "+safe checkpoint" in instructions
    assert "Stopped at the quota boundary." in instructions


async def test_workspace_inspection_failure_prevents_invocation_registration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path, profiles=("alpha",), settings=fast_quota_settings())
    await submit(env)
    env.factory_queue.append(env.scripted(outcome="QUOTA"))
    env.observer.default = reading("AVAILABLE")
    assert (await env.runner.run(env.key())).status == "WAITING_FOR_QUOTA"
    env.factory_queue.append(env.fake("SUCCESS"))
    await after_quota_backoff()
    env.runner = env.new_runner()
    built = env.runner._build_adapter
    dispatches: list[str] = []

    class DispatchSpy:
        def __init__(self, wrapped: Any) -> None:
            self._wrapped = wrapped
            self.capabilities = wrapped.capabilities

        async def execute(self, *args: Any, **kwargs: Any) -> Any:
            dispatches.append("called")
            return await self._wrapped.execute(*args, **kwargs)

    monkeypatch.setattr(
        env.runner,
        "_build_adapter",
        lambda *args: DispatchSpy(built(*args)),
    )
    record_path = env.workspaces._record_path("task.one")
    original_open = os.open

    def fail_record_open(path: Any, *args: Any, **kwargs: Any) -> int:
        if isinstance(path, (str, bytes, os.PathLike)) and Path(os.fsdecode(path)) == record_path:
            raise PermissionError(13, "record access denied", str(path))
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", fail_record_open)
    with pytest.raises(RunnerConflict, match="workspace checkpoint inspection failed") as error:
        await env.runner.run(env.key())
    assert str(record_path) not in str(error.value)
    bundle = env.bundle()
    assert len(bundle.attempts) == 2
    assert env.invocation_store.get_invocation_for_attempt(bundle.run.scope, "attempt.1.2") is None
    assert dispatches == []


async def test_quota_failed_profile_is_not_redispatched_after_a_running_observation_failure(
    tmp_path: Path,
) -> None:
    """MASTER_PLAN section 271: the exclusion and the back-off survive the runner call."""
    from agent_harness.core.product_runner_waits import QuotaObservationRetryRegistry

    env = make_env(tmp_path, settings=fast_quota_settings())
    env.observer.answers = {
        "profile.alpha": reading("AVAILABLE"),
        "profile.beta": RuntimeError("observer down"),
    }
    await submit(env)
    env.factory_queue.append(env.fake("VERIFIED_QUOTA"))
    first = await env.runner.run(env.key())
    assert first.status == "OBSERVATION_FAILED" and env.head().task.state == "RUNNING"
    assert [c.agent.agent_id for c in env.contexts] == ["agent.alpha"]
    retries = QuotaObservationRetryRegistry(env.state_root / "runner-quota-observation-retries")
    assert retries.get(env.key().project_id, env.key().task_id) is not None
    # a later visit inside the back-off neither observes nor dispatches
    env.observer.calls.clear()
    env.factory_queue.append(env.fake("SUCCESS"))
    assert (await env.new_runner().run(env.key())).status == "OBSERVATION_FAILED"
    assert env.observer.calls == [] and len(env.contexts) == 1
    # without the back-off record the exclusion of alpha still holds until its due time
    retries.remove(env.key().project_id, env.key().task_id)
    assert (await env.new_runner().run(env.key())).status == "OBSERVATION_FAILED"
    assert "profile.alpha" not in env.observer.calls and len(env.contexts) == 1
    # after the due time alpha is eligible again, through a fresh observation
    retries.remove(env.key().project_id, env.key().task_id)
    await after_quota_backoff()
    assert (await env.new_runner().run(env.key())).status == "WAITING_FOR_APPROVAL"
    assert [c.agent.agent_id for c in env.contexts] == ["agent.alpha", "agent.alpha"]


async def test_unknown_billing_does_not_become_a_quota_wait(tmp_path: Path) -> None:
    from agent_harness.state.product_catalog import CatalogProfile

    env = make_env(tmp_path, settings=fast_quota_settings())
    stored = env.catalog.get_profile("profile.alpha")
    assert stored is not None
    # the credit switch is on, and still a METERED profile is not eligible (M2-08b is not done)
    env.catalog.put_profile(
        CatalogProfile.model_validate(
            {
                **stored.model_dump(mode="python"),
                "settings_revision": 2,
                "allow_credit_use": True,
            }
        ),
        1,
    )
    env.observer.answers = {
        "profile.alpha": reading("AVAILABLE", billing="METERED"),
        "profile.beta": reading("AVAILABLE", billing="UNKNOWN"),
    }
    await submit(env)
    outcome = await env.runner.run(env.key())
    assert outcome.status == "OBSERVATION_FAILED"
    assert outcome.detail == "Quota observation failed or was unresolved."
    assert env.head().task.state == "RUNNING"
    assert env.bundle().steps == () and env.bundle().attempts == () and env.contexts == []
    assert await env.runner.quota_wait(env.key()) is None
    env.observer.answers["profile.beta"] = reading("AVAILABLE")
    env.factory_queue.append(env.fake("SUCCESS"))
    await after_quota_backoff()
    env.runner = env.new_runner()
    await env.runner.run(env.key())
    assert [c.agent.agent_id for c in env.contexts] == ["agent.beta"]


async def test_selection_is_lazy_in_priority_order_and_skips_revoked_profiles(
    tmp_path: Path,
) -> None:
    from agent_harness.state.product_catalog import CatalogProfile

    env = make_env(tmp_path, profiles=("alpha", "beta", "gamma"))
    await submit(env)
    env.factory_queue.append(env.fake("SUCCESS"))
    await env.runner.run(env.key())
    # alpha was eligible: nobody else was observed
    assert env.observer.calls == ["profile.alpha"]

    other = make_env(tmp_path / "second", profiles=("alpha", "beta", "gamma"))
    stored = other.catalog.get_profile("profile.alpha")
    assert stored is not None
    other.catalog.put_profile(
        CatalogProfile.model_validate(
            {**stored.model_dump(mode="python"), "settings_revision": 2, "enabled": False}
        ),
        1,
    )
    await submit(other)
    other.factory_queue.append(other.fake("SUCCESS"))
    await other.runner.run(other.key())
    # the disabled profile was re-read from the catalog and never observed
    assert other.observer.calls == ["profile.beta"]
    assert [c.agent.agent_id for c in other.contexts] == ["agent.beta"]


async def test_profiles_sharing_an_account_count_once(tmp_path: Path) -> None:
    env = make_env(tmp_path, shared_account={"alpha": "a" * 64, "beta": "a" * 64})
    env.observer.default = reading("EXHAUSTED", reset_at=later(60))
    await submit(env)
    outcome = await env.runner.run(env.key())
    assert outcome.status == "WAITING_FOR_QUOTA"
    assert env.observer.calls == ["profile.alpha"]  # beta shares alpha's bucket


async def test_a_failing_observation_makes_the_profile_ineligible(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    env.observer.answers = {"profile.alpha": RuntimeError("boom")}
    await submit(env)
    env.factory_queue.append(env.fake("SUCCESS"))
    await env.runner.run(env.key())
    assert [c.agent.agent_id for c in env.contexts] == ["agent.beta"]


async def test_failed_observation_is_not_repeated_for_agents_sharing_a_profile(
    tmp_path: Path,
) -> None:
    from product_runner_support import ROLE

    from agent_harness.contracts import ConfigurationSnapshot
    from agent_harness.core.product_runner_select import select_agent

    env = make_env(tmp_path, profiles=("alpha",))
    duplicate = env.snapshot.agents[0].model_copy(update={"agent_id": "agent.alpha.second"})
    data = env.snapshot.model_dump(mode="python")
    data["agents"] = [
        env.snapshot.agents[0].model_dump(mode="python"),
        duplicate.model_dump(mode="python"),
    ]
    data["project"]["enabled_agent_ids"] = ["agent.alpha", "agent.alpha.second"]
    snapshot = ConfigurationSnapshot.model_validate(data)
    env.observer.answers = {"profile.alpha": RuntimeError("observer unavailable")}

    result = await select_agent(env.catalog, snapshot, env.observer, role_id=ROLE, role_revision=1)
    from agent_harness.core.product_runner_types import QuotaObservationFailure

    assert isinstance(result, QuotaObservationFailure)
    assert env.observer.calls == ["profile.alpha"]


async def test_malformed_observation_is_a_distinct_selection_failure(tmp_path: Path) -> None:
    from product_runner_support import ROLE

    from agent_harness.core.product_runner_select import select_agent
    from agent_harness.core.product_runner_types import QuotaObservationFailure

    env = make_env(tmp_path, profiles=("alpha",))
    calls: list[str] = []

    async def malformed(profile_id: str) -> Any:
        calls.append(profile_id)
        return object()

    result = await select_agent(env.catalog, env.snapshot, malformed, role_id=ROLE, role_revision=1)
    assert isinstance(result, QuotaObservationFailure)
    assert calls == ["profile.alpha"]


async def test_pinned_credential_reference_skips_quota_observation(tmp_path: Path) -> None:
    from product_runner_support import ROLE

    from agent_harness.contracts import SecretReference
    from agent_harness.core.product_runner_select import select_agent
    from agent_harness.core.product_runner_types import NoEligibleAgent

    env = make_env(tmp_path, profiles=("alpha",))
    profile = env.snapshot.profiles[0].model_copy(
        update={"credential_ref": SecretReference(namespace="secrets", key="codex-profile")}
    )
    snapshot = env.snapshot.model_copy(update={"profiles": (profile,)})

    result = await select_agent(env.catalog, snapshot, env.observer, role_id=ROLE, role_revision=1)

    assert isinstance(result, NoEligibleAgent)
    assert env.observer.calls == []


async def test_profile_drift_from_task_snapshot_skips_quota_observation(tmp_path: Path) -> None:
    from product_runner_support import ROLE

    from agent_harness.core.product_runner_select import select_agent
    from agent_harness.core.product_runner_types import NoEligibleAgent
    from agent_harness.state.product_catalog import CatalogProfile

    env = make_env(tmp_path, profiles=("alpha",))
    stored = env.catalog.get_profile("profile.alpha")
    assert stored is not None
    env.catalog.put_profile(
        CatalogProfile.model_validate(
            {
                **stored.model_dump(mode="python"),
                "settings_revision": 2,
                "profile": stored.profile.model_copy(
                    update={"revision": 2, "name": "Changed profile"}
                ),
            }
        ),
        1,
    )

    result = await select_agent(
        env.catalog, env.snapshot, env.observer, role_id=ROLE, role_revision=1
    )

    assert isinstance(result, NoEligibleAgent)
    assert env.observer.calls == []


async def test_profile_drift_during_restriction_check_skips_quota_observation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from product_runner_support import ROLE

    import agent_harness.core.product_runner_select as selection_module
    from agent_harness.core.product_runner_select import select_agent
    from agent_harness.core.product_runner_types import NoEligibleAgent
    from agent_harness.state.product_catalog import CatalogProfile

    env = make_env(tmp_path, profiles=("alpha",))
    stored = env.catalog.get_profile("profile.alpha")
    assert stored is not None
    changed = CatalogProfile.model_validate(
        {
            **stored.model_dump(mode="python"),
            "settings_revision": stored.settings_revision + 1,
            "profile": stored.profile.model_copy(update={"revision": stored.profile.revision + 1}),
        }
    )
    original_get_profile = env.catalog.get_profile
    drifted = False

    def get_profile(profile_id: str) -> CatalogProfile | None:
        if drifted and profile_id == "profile.alpha":
            return changed
        return original_get_profile(profile_id)

    monkeypatch.setattr(env.catalog, "get_profile", get_profile)

    async def drift_while_checking(*_args: Any, **_kwargs: Any) -> bool:
        nonlocal drifted
        drifted = True
        return True

    monkeypatch.setattr(selection_module, "agent_permits", drift_while_checking)
    result = await select_agent(
        env.catalog, env.snapshot, env.observer, role_id=ROLE, role_revision=1
    )

    assert isinstance(result, NoEligibleAgent)
    assert env.observer.calls == []


async def test_profile_drift_during_quota_observation_cannot_select_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from product_runner_support import ROLE

    from agent_harness.core.product_runner_select import select_agent
    from agent_harness.core.product_runner_types import NoEligibleAgent
    from agent_harness.state.product_catalog import CatalogProfile

    env = make_env(tmp_path, profiles=("alpha",))
    stored = env.catalog.get_profile("profile.alpha")
    assert stored is not None
    changed = CatalogProfile.model_validate(
        {
            **stored.model_dump(mode="python"),
            "settings_revision": stored.settings_revision + 1,
            "profile": stored.profile.model_copy(update={"revision": stored.profile.revision + 1}),
        }
    )
    original_get_profile = env.catalog.get_profile
    drifted = False

    def get_profile(profile_id: str) -> CatalogProfile | None:
        if drifted and profile_id == "profile.alpha":
            return changed
        return original_get_profile(profile_id)

    monkeypatch.setattr(env.catalog, "get_profile", get_profile)
    observed: list[str] = []

    async def mutate_during_observation(profile_id: str) -> Any:
        nonlocal drifted
        observed.append(profile_id)
        drifted = True
        return reading("AVAILABLE")

    result = await select_agent(
        env.catalog,
        env.snapshot,
        mutate_during_observation,
        role_id=ROLE,
        role_revision=1,
    )

    assert isinstance(result, NoEligibleAgent)
    assert observed == ["profile.alpha"]


async def test_profile_drift_during_final_restriction_check_cannot_select_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from product_runner_support import ROLE

    import agent_harness.core.product_runner_select as selection_module
    from agent_harness.core.product_runner_select import select_agent
    from agent_harness.core.product_runner_types import NoEligibleAgent
    from agent_harness.state.product_catalog import CatalogProfile

    env = make_env(tmp_path, profiles=("alpha",))
    stored = env.catalog.get_profile("profile.alpha")
    assert stored is not None
    changed = CatalogProfile.model_validate(
        {
            **stored.model_dump(mode="python"),
            "settings_revision": stored.settings_revision + 1,
            "profile": stored.profile.model_copy(update={"revision": stored.profile.revision + 1}),
        }
    )
    original_get_profile = env.catalog.get_profile
    drifted = False

    def get_profile(profile_id: str) -> CatalogProfile | None:
        if drifted and profile_id == "profile.alpha":
            return changed
        return original_get_profile(profile_id)

    monkeypatch.setattr(env.catalog, "get_profile", get_profile)
    restriction_checks = 0

    async def drift_on_final_check(*_args: Any, **_kwargs: Any) -> bool:
        nonlocal drifted, restriction_checks
        restriction_checks += 1
        if restriction_checks == 2:
            drifted = True
        return True

    monkeypatch.setattr(selection_module, "agent_permits", drift_on_final_check)
    result = await select_agent(
        env.catalog, env.snapshot, env.observer, role_id=ROLE, role_revision=1
    )

    assert isinstance(result, NoEligibleAgent)
    assert restriction_checks == 2
    assert env.observer.calls == ["profile.alpha"]


async def test_unknown_observation_identity_skips_catalog_known_shared_account(
    tmp_path: Path,
) -> None:
    from product_runner_support import ROLE

    from agent_harness.core.product_runner_select import select_agent
    from agent_harness.core.product_runner_types import QuotaObservationFailure

    shared = "c" * 64
    env = make_env(tmp_path, shared_account={"beta": shared})
    env.observer.answers = {
        "profile.alpha": reading("UNKNOWN", billing="UNKNOWN", account=shared),
        "profile.beta": reading("AVAILABLE"),
    }

    result = await select_agent(
        env.catalog, env.snapshot, env.observer, role_id=ROLE, role_revision=1
    )
    assert isinstance(result, QuotaObservationFailure)
    assert "c" * 64 not in repr(result)
    assert env.observer.calls == ["profile.alpha"]


async def test_observed_shared_account_is_not_repeated_after_a_failed_observation(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path, shared_account={"alpha": "a" * 64, "beta": "a" * 64})
    env.observer.answers = {"profile.alpha": RuntimeError("observer unavailable")}
    await submit(env)
    outcome = await env.runner.run(env.key())
    assert outcome.status == "OBSERVATION_FAILED"
    assert env.observer.calls == ["profile.alpha"]
    assert env.head().task.state == "RUNNING"
    assert env.bundle().steps == () and await env.runner.quota_wait(env.key()) is None


# ---- provider failure rule --------------------------------------------------------------


async def test_a_provider_failure_is_retried_once_after_a_healthy_observation(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    await submit(env)
    env.factory_queue.extend([env.fake("TRANSIENT_FAILURE"), env.fake("SUCCESS")])
    outcome = await env.runner.run(env.key())
    assert outcome.status == "WAITING_FOR_APPROVAL"
    bundle = env.bundle()
    assert [(a.attempt_id, a.agent_id, a.outcome) for a in bundle.attempts] == [
        ("attempt.1.1", "agent.alpha", "FAILED"),
        ("attempt.1.2", "agent.alpha", "SUCCEEDED"),
    ]
    assert [s.state for s in bundle.steps] == ["COMPLETED"]
    # one observation for the selection, one right after the failure
    assert env.observer.calls == ["profile.alpha", "profile.alpha"]


async def test_a_second_provider_failure_in_a_step_is_not_retried(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    await submit(env)
    env.factory_queue.extend([env.fake("TRANSIENT_FAILURE"), env.fake("TRANSIENT_FAILURE")])
    outcome = await env.runner.run(env.key())
    assert outcome.status == "CLOSED" and outcome.task_state == "FAILED"
    bundle = env.bundle()
    assert [a.outcome for a in bundle.attempts] == ["FAILED", "FAILED"]
    assert [(s.state, s.end_reason) for s in bundle.steps] == [("FAILED", None)]
    assert bundle.run.state == "FAILED" and bundle.run.end_reason is None
    assert env.factory_queue == []


@pytest.mark.parametrize(
    "observation",
    [
        reading("AVAILABLE", percent=95),
        reading("AVAILABLE", percent=None),
        reading("EXHAUSTED"),
        reading("UNKNOWN", billing="UNKNOWN", percent=None),
    ],
    ids=["at-margin", "unknown-percent", "exhausted", "unknown"],
)
async def test_a_provider_failure_without_a_healthy_observation_switches_profiles(
    tmp_path: Path, observation: Any
) -> None:
    env = make_env(tmp_path)
    await submit(env)
    # the selection sees alpha healthy; the observation right after the failure is `observation`
    env.observer.queued["profile.alpha"] = [reading("AVAILABLE"), observation]
    env.factory_queue.extend([env.fake("TRANSIENT_FAILURE"), env.fake("SUCCESS")])
    outcome = await env.runner.run(env.key())
    # never retried on the same Agent: a switch to beta (eligible) instead
    assert outcome.status == "WAITING_FOR_APPROVAL"
    assert [c.agent.agent_id for c in env.contexts] == ["agent.alpha", "agent.beta"]
    assert [s.end_reason for s in env.bundle().steps] == ["QUOTA", None]


async def test_failed_prior_profile_observation_does_not_retry_or_write_a_quota_wait(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    await submit(env)
    env.observer.queued["profile.alpha"] = [reading("AVAILABLE"), RuntimeError("private detail")]
    env.observer.answers["profile.beta"] = reading("EXHAUSTED")
    env.factory_queue.append(env.fake("TRANSIENT_FAILURE"))
    outcome = await env.runner.run(env.key())
    assert outcome.status == "OBSERVATION_FAILED"
    assert outcome.detail == "Quota observation failed or was unresolved."
    assert [attempt.attempt_id for attempt in env.bundle().attempts] == ["attempt.1.1"]
    assert env.bundle().attempts[0].outcome == "FAILED"
    assert [step.agent_id for step in env.bundle().steps] == ["agent.alpha"]
    assert env.head().task.state == "RUNNING"
    assert await env.runner.quota_wait(env.key()) is None


async def test_unknown_retry_observation_identity_skips_catalog_known_shared_account(
    tmp_path: Path,
) -> None:
    shared = "d" * 64
    env = make_env(tmp_path, shared_account={"beta": shared})
    await submit(env)
    env.observer.queued["profile.alpha"] = [
        reading("AVAILABLE"),
        reading("UNKNOWN", billing="UNKNOWN", account=shared),
    ]
    env.observer.answers["profile.beta"] = reading("AVAILABLE")
    env.factory_queue.append(env.fake("TRANSIENT_FAILURE"))

    outcome = await env.runner.run(env.key())
    assert outcome.status == "OBSERVATION_FAILED"
    assert env.observer.calls == ["profile.alpha", "profile.alpha"]
    assert [attempt.attempt_id for attempt in env.bundle().attempts] == ["attempt.1.1"]
    assert await env.runner.quota_wait(env.key()) is None


# ---- limits -----------------------------------------------------------------------------


def closed_limit(env: RunnerEnv, outcome: Any) -> None:
    assert outcome.status == "CLOSED" and outcome.task_state == "FAILED"
    bundle = env.bundle()
    assert bundle.steps[-1].state == "FAILED" and bundle.steps[-1].end_reason == "LIMIT_REACHED"
    assert bundle.run.state == "FAILED" and bundle.run.end_reason == "LIMIT_REACHED"
    assert env.head().task.state == "FAILED"


async def test_attempts_per_step_limit_fails_the_step_run_and_task(tmp_path: Path) -> None:
    env = make_env(tmp_path, limits=(1, 4, 8))
    await submit(env)
    env.factory_queue.append(env.fake("TRANSIENT_FAILURE"))
    outcome = await env.runner.run(env.key())
    closed_limit(env, outcome)
    assert len(env.bundle().attempts) == 1


async def test_steps_per_run_limit_stops_a_second_switch(tmp_path: Path) -> None:
    env = make_env(tmp_path, profiles=("alpha", "beta", "gamma"), limits=(3, 2, 8))
    await submit(env)
    env.factory_queue.extend([env.fake("VERIFIED_QUOTA"), env.fake("VERIFIED_QUOTA")])
    outcome = await env.runner.run(env.key())
    closed_limit(env, outcome)
    assert [s.agent_id for s in env.bundle().steps] == ["agent.alpha", "agent.beta"]


async def test_model_turn_limit_counts_every_started_attempt(tmp_path: Path) -> None:
    env = make_env(tmp_path, limits=(3, 4, 2))
    await submit(env)
    env.factory_queue.extend([env.fake("TRANSIENT_FAILURE"), env.fake("TRANSIENT_FAILURE")])
    outcome = await env.runner.run(env.key())
    closed_limit(env, outcome)
    assert len(env.bundle().attempts) == 2


# ---- not started, unknown outcomes ------------------------------------------------------


async def test_a_not_started_attempt_is_not_a_model_turn_and_excludes_the_profile(
    tmp_path: Path,
) -> None:
    # a single model turn is allowed: the not-started Attempt must not use it
    env = make_env(tmp_path, limits=(3, 4, 1))
    await submit(env)
    env.factory_queue.extend([env.scripted(raise_error=NotStartedError()), env.fake("SUCCESS")])
    outcome = await env.runner.run(env.key())
    assert outcome.status == "WAITING_FOR_APPROVAL"
    bundle = env.bundle()
    assert [(a.agent_id, a.outcome) for a in bundle.attempts] == [
        ("agent.alpha", "FAILED"),
        ("agent.beta", "SUCCEEDED"),
    ]
    first = env.invocation_store.get_invocation_for_attempt(bundle.run.scope, "attempt.1.1")
    assert first is not None and first.receipt is not None
    result = first.receipt.response.exchange.result
    assert result is not None
    assert result.outcome == "FAILED" and result.effects == "NONE"
    assert result.process_terminated is True and result.started_at is None
    assert result.error is not None and result.error.kind == "NOT_STARTED"
    assert result.error.native_code == "PROFILE_BUSY"
    # the profile was excluded for that round without a second observation of it
    assert env.observer.calls == ["profile.alpha", "profile.beta"]


async def test_a_not_started_attempt_with_unproven_containment_takes_the_unknown_path(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    await submit(env)
    env.factory_queue.append(env.scripted(raise_error=NotStartedError(contained=False)))
    outcome = await env.runner.run(env.key())
    assert outcome.status == "RECOVERING" and env.head().task.state == "RECOVERING"
    bundle = env.bundle()
    assert [a.outcome for a in bundle.attempts] == ["UNKNOWN"]
    invocation = env.invocation_store.get_invocation_for_attempt(bundle.run.scope, "attempt.1.1")
    assert invocation is not None and invocation.receipt is not None
    result = invocation.receipt.response.exchange.result
    assert result is not None and result.process_terminated is None
    assert (await env.runner.run(env.key())).status == "RECOVERING"


async def test_an_unexpected_adapter_exception_leaves_an_ambiguous_attempt(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    await submit(env)
    env.factory_queue.append(env.scripted(raise_error=RuntimeError("boom")))
    outcome = await env.runner.run(env.key())
    assert outcome.status == "RECOVERING" and "no retained response" in outcome.detail
    bundle = env.bundle()
    assert [a.outcome for a in bundle.attempts] == ["UNKNOWN"]
    invocation = env.invocation_store.get_invocation_for_attempt(bundle.run.scope, "attempt.1.1")
    assert invocation is not None and invocation.phase == "DISPATCHED"
    assert len(env.contexts) == 1  # never re-dispatched


async def test_an_unknown_provider_outcome_marks_the_task_recovering(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    await submit(env)
    env.factory_queue.append(env.fake("UNKNOWN_OUTCOME"))
    outcome = await env.runner.run(env.key())
    assert outcome.status == "RECOVERING"
    assert [a.outcome for a in env.bundle().attempts] == ["UNKNOWN"]
    assert env.head().task.state == "RECOVERING"


# ---- guards -----------------------------------------------------------------------------


async def test_the_test_only_guard_refuses_a_non_fake_adapter(tmp_path: Path) -> None:
    from agent_harness.core.product_snapshot import SnapshotTestOnlyRefused

    env = make_env(tmp_path, status="TEST_ONLY")
    await submit(env)
    env.factory_queue.append(env.scripted())
    with pytest.raises(SnapshotTestOnlyRefused):
        await env.runner.run(env.key())
    bundle = env.bundle()
    assert bundle.attempts == () and bundle.steps == ()  # nothing was created or dispatched
    # the fake adapter may still run a TEST_ONLY snapshot (no guard for it)
    env.factory_queue.append(env.fake("SUCCESS"))
    assert (await env.runner.run(env.key())).status == "WAITING_FOR_APPROVAL"


async def test_the_guard_is_called_for_every_non_fake_adapter_and_not_for_the_fake(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_harness.core.product_snapshot import require_product_snapshot as real

    calls: list[str] = []

    def spy(catalog: Any, snapshot: Any) -> Any:
        calls.append(snapshot.snapshot_id)
        return real(catalog, snapshot)

    monkeypatch.setattr("agent_harness.core.product_runner.require_product_snapshot", spy)
    env = make_env(tmp_path)
    await submit(env)
    env.factory_queue.extend([env.scripted(outcome="QUOTA"), env.fake("SUCCESS")])
    await env.runner.run(env.key())
    assert calls == ["snapshot.runner"]  # the scripted Attempt only


async def test_the_fixture_projection_and_closure_are_never_called(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agent_harness.core as core
    from agent_harness.core import run_projection, task_closure

    def forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("a fixture path was called for a PRODUCT Task")

    monkeypatch.setattr(run_projection, "project_terminal_run", forbidden)
    monkeypatch.setattr(core, "project_terminal_run", forbidden, raising=False)
    monkeypatch.setattr(task_closure, "close_task", forbidden)
    env = make_env(tmp_path)
    await to_review(env)
    closed = await env.runner.record_review(env.key(), decision="APPROVED", actor_id="user.owner")
    assert closed.task_state == "COMPLETED"


def test_the_runner_sources_never_name_the_fixture_paths() -> None:
    import re

    root = Path(__file__).resolve().parents[2] / "src" / "agent_harness" / "core"
    for source in sorted(root.glob("product_runner*.py")):
        text = source.read_text()
        assert "project_terminal_run" not in text, source.name
        assert re.search(r"\bclose_task\(", text) is None, source.name
        assert "offline_run" not in text and "fixture_task" not in text, source.name


async def test_the_runner_refuses_a_fixture_task(tmp_path: Path) -> None:
    from agent_harness.contracts import TaskRecord
    from agent_harness.state import TaskWriteRequest

    env = make_env(tmp_path)
    now = datetime_now()
    fixture = TaskRecord(
        project_id=PROJECT,
        task_id="task.fixture",
        snapshot_id="snapshot.runner",
        goal="Fixture goal.",
        acceptance_criteria=("A criterion.",),
        created_at=now,
        updated_at=now,
    )
    env.task_store.write_task(
        TaskWriteRequest(write_id="fixture.create", task=fixture, reason="Create fixture Task.")
    )
    assert fixture.runner_kind == "FIXTURE"
    with pytest.raises(RunnerRefused, match="not a PRODUCT Task"):
        await env.runner.run(env.key("task.fixture"))
    with pytest.raises(RunnerRefused, match="not a PRODUCT Task"):
        await env.runner.record_review(
            env.key("task.fixture"), decision="APPROVED", actor_id="user.owner"
        )


def datetime_now() -> Any:
    from datetime import UTC, datetime

    return datetime.now(UTC)


# ---- live approvals ---------------------------------------------------------------------


async def test_live_approvals_are_journaled_and_accepted_at_closure(tmp_path: Path) -> None:
    from agent_harness.providers import ActionPolicyDecision

    async def allow(intent: Any) -> ActionPolicyDecision:
        return ActionPolicyDecision(allowed=True, reason="confined to the workspace")

    env = make_env(tmp_path, authorizer=allow)
    await submit(env)
    env.factory_queue.append(
        env.scripted(approvals=("make test", "git status"), write={"greeting.txt": "x\n"})
    )
    outcome = await env.runner.run(env.key())
    assert outcome.status == "WAITING_FOR_APPROVAL"
    bundle = env.bundle()
    rows = env.invocation_store.get_live_actions_for_attempt(bundle.run.scope, "attempt.1.1")
    assert [(r.sequence, r.kind) for r in rows] == [
        (1, "INTENT"),
        (2, "DECISION"),
        (3, "INTENT"),
        (4, "DECISION"),
    ]
    assert [a.outcome for a in bundle.actions] == ["SUCCEEDED", "SUCCEEDED"]
    assert [a.intent.target for a in bundle.actions] == ["make test", "git status"]
    closed = await env.runner.record_review(env.key(), decision="APPROVED", actor_id="user.owner")
    assert closed.task_state == "COMPLETED"
    assert closed.closure is not None


async def test_a_declined_approval_is_journaled_and_still_closes(tmp_path: Path) -> None:
    env = make_env(tmp_path)  # no authorizer: every request is declined
    await submit(env)
    env.factory_queue.append(env.scripted(approvals=("rm -rf /",)))
    await env.runner.run(env.key())
    bundle = env.bundle()
    rows = env.invocation_store.get_live_actions_for_attempt(bundle.run.scope, "attempt.1.1")
    assert rows[1].decision is not None and rows[1].decision.allowed is False
    assert [a.outcome for a in bundle.actions] == ["FAILED"]
    closed = await env.runner.record_review(env.key(), decision="APPROVED", actor_id="user.owner")
    assert closed.task_state == "COMPLETED"


# ---- review rules and recoverability ----------------------------------------------------


async def test_a_commit_after_the_result_invalidates_the_pending_review(tmp_path: Path) -> None:
    from agent_harness.core.task_closure import TaskClosureIneligible

    env = make_env(tmp_path)
    await to_review(env)
    workspace = env.workspaces.resolve("task-workspace:task.one")
    (workspace / "late.txt").write_text("late\n")
    env.workspaces.checkpoint("task.one", "A later commit")
    revision = env.head().storage_revision
    with pytest.raises(TaskClosureIneligible, match="branch head moved"):
        await env.runner.record_review(env.key(), decision="APPROVED", actor_id="user.owner")
    assert env.head().storage_revision == revision and env.head().review is None


async def test_the_review_needs_a_waiting_task(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    await submit(env)
    with pytest.raises(RunnerRefused, match="not waiting for a review"):
        await env.runner.record_review(env.key(), decision="APPROVED", actor_id="user.owner")


async def test_a_stored_review_never_dispatches_and_run_finishes_the_closure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_harness.core import product_runner

    env = make_env(tmp_path)
    await to_review(env)
    attempts_before = len(env.bundle().attempts)

    def broken(*args: Any, **kwargs: Any) -> Any:
        raise OSError("disk went away")

    monkeypatch.setattr(product_runner, "publish_review_report", broken)
    with pytest.raises(OSError):
        await env.runner.record_review(env.key(), decision="APPROVED", actor_id="user.owner")
    assert env.head().review is not None and env.head().task.state == "RUNNING"
    monkeypatch.undo()
    # a quota-hungry adapter queue entry must never be consumed
    env.factory_queue.append(env.fake("SUCCESS"))
    outcome = await env.runner.run(env.key())
    assert outcome.status == "CLOSED" and outcome.task_state == "COMPLETED"
    assert len(env.bundle().attempts) == attempts_before and len(env.contexts) == 1
    assert len(env.factory_queue) == 1


async def test_exact_review_replay_finishes_after_the_workspace_head_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_harness.core import product_runner

    env = make_env(tmp_path)
    await to_review(env)
    result_reference = env.head().task.result_artifact_refs[-1]
    result_record = env.execution_store.get_artifact(result_reference)
    assert result_record is not None

    def lost_acknowledgement(*args: Any, **kwargs: Any) -> Any:
        raise OSError("review response was lost after its Task write")

    with monkeypatch.context() as patcher:
        patcher.setattr(product_runner, "publish_review_report", lost_acknowledgement)
        with pytest.raises(OSError):
            await env.runner.record_review(
                env.key(),
                decision="APPROVED",
                actor_id="user.owner",
                expected_result_artifact_id=result_reference.artifact_id,
                expected_result_artifact_sha256=result_record.content_sha256,
            )

    stored_review = env.head().review
    assert stored_review is not None and env.head().task.state == "RUNNING"
    workspace = env.workspaces.resolve("task-workspace:task.one")
    (workspace / "later.txt").write_text("later change\n")
    env.workspaces.checkpoint("task.one", "A workspace commit after the review decision")

    def refuse_head_read(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("exact review replay must not reread the workspace head")

    monkeypatch.setattr(env.workspaces, "inspect", refuse_head_read)
    outcome = await env.runner.record_review(
        env.key(),
        decision="APPROVED",
        actor_id="user.owner",
        expected_result_artifact_id=result_reference.artifact_id,
        expected_result_artifact_sha256=result_record.content_sha256,
    )

    assert outcome.status == "CLOSED" and outcome.task_state == "COMPLETED"
    assert env.head().review == stored_review


async def test_a_failed_checkpoint_blocks_and_a_repeat_finishes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_harness.core.product_runner_types import RunnerBlocked
    from agent_harness.core.workspaces import GitCommandError

    env = make_env(tmp_path)
    await submit(env)
    env.factory_queue.append(env.fake("SUCCESS"))
    real = env.workspaces.checkpoint

    def failing(task_id: str, message: str) -> str:
        raise GitCommandError("simulated")

    monkeypatch.setattr(env.workspaces, "checkpoint", failing)
    with pytest.raises(RunnerBlocked):
        await env.runner.run(env.key())
    assert [a.outcome for a in env.bundle().attempts] == ["PENDING"]  # received, not projected
    monkeypatch.setattr(env.workspaces, "checkpoint", real)
    outcome = await env.runner.run(env.key())
    assert outcome.status == "WAITING_FOR_APPROVAL"
    assert [a.outcome for a in env.bundle().attempts] == ["SUCCEEDED"] and len(env.contexts) == 1


# ---- reconciliation (carry-over 8a) -----------------------------------------------------


async def crashed(env: RunnerEnv, **options: Any) -> None:
    await submit(env)
    env.factory_queue.append(env.scripted(**options))
    outcome = await env.runner.run(env.key())
    assert outcome.status == "RECOVERING"


async def test_a_runner_reconciliation_needs_every_unknown_allow_confined(tmp_path: Path) -> None:
    from agent_harness.core.product_projection import ProductProjectionIneligible

    async def allow(intent: Any) -> Any:
        from agent_harness.providers import ActionPolicyDecision

        return ActionPolicyDecision(allowed=True, reason="ok")

    env = make_env(tmp_path, authorizer=allow)
    await crashed(env, approvals=("make test",), crash_after_approvals=True)
    scope = env.bundle().run.scope
    assert env.invocation_store.get_live_actions_for_attempt(scope, "attempt.1.1")
    with pytest.raises(ProductProjectionIneligible, match="user must reconcile"):
        await env.runner.reconcile_attempt(
            env.key(), "attempt.1.1", actor_kind="RUNNER", actor_id="runner", reason="crash"
        )
    from agent_harness.contracts.execution import ConfiningRule

    with pytest.raises(RunnerRefused, match="not declared in the Run's pinned snapshot"):
        await env.runner.reconcile_attempt(
            env.key(),
            "attempt.1.1",
            actor_kind="RUNNER",
            actor_id="runner",
            reason="crash",
            confining_rules=(ConfiningRule(action_id="action.1-1-1", rule_id="rule.invented"),),
        )
    projection = await env.runner.reconcile_attempt(
        env.key(), "attempt.1.1", actor_kind="USER", actor_id="user.owner", reason="checked"
    )
    assert projection.status == "RECONCILED"
    attempt = env.bundle().attempts[0]
    assert attempt.outcome == "FAILED" and attempt.reconciliation is not None
    assert attempt.reconciliation.actor_kind == "USER"
    assert env.head().task.state == "RECOVERING"


async def test_a_runner_reconciliation_is_accepted_without_a_journaled_allow(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    await crashed(env, raise_error=RuntimeError("boom"))
    projection = await env.runner.reconcile_attempt(
        env.key(), "attempt.1.1", actor_kind="RUNNER", actor_id="runner", reason="crash"
    )
    assert projection.status == "RECONCILED"
    record = env.bundle().attempts[0].reconciliation
    assert record is not None and record.actor_kind == "RUNNER"
    # the recorded workspace commit is the branch head taken after the crash
    head = raw_git(env.repository, "rev-parse", "harness/task.one")
    assert record.workspace_commit_id == head


async def test_a_reconciled_crash_attempt_no_longer_blocks_publication(tmp_path: Path) -> None:
    import hashlib

    from agent_harness.contracts import ArtifactRecord
    from agent_harness.core.publication import publish_result_artifact
    from agent_harness.state import artifact_locator

    env = make_env(tmp_path)
    await crashed(env, raise_error=RuntimeError("boom"))
    await env.runner.reconcile_attempt(
        env.key(), "attempt.1.1", actor_kind="RUNNER", actor_id="runner", reason="crash"
    )
    content = b"artifact bytes"
    digest = hashlib.sha256(content).hexdigest()
    scope = env.bundle().run.scope
    record = ArtifactRecord(
        artifact_id="artifact.note",
        scope=scope,
        locator=artifact_locator(digest),
        content_sha256=digest,
        byte_count=len(content),
        media_type="text/plain",
        created_at=datetime_now(),
    )
    publication = publish_result_artifact(
        record,
        content,
        task_key=env.key(),
        task_store=env.task_store,
        execution_store=env.execution_store,
        content_store=env.content_store,
        invocation_history=env.invocation_store,
    )
    assert publication.reference in env.head().task.result_artifact_refs


async def test_publication_carries_a_stored_review_through_its_task_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib

    from agent_harness.contracts import ArtifactRecord
    from agent_harness.core import product_runner
    from agent_harness.core.publication import publish_result_artifact
    from agent_harness.state import artifact_locator

    env = make_env(tmp_path)
    await to_review(env)

    def broken(*args: Any, **kwargs: Any) -> Any:
        raise OSError("stop after the review is stored")

    monkeypatch.setattr(product_runner, "publish_review_report", broken)
    with pytest.raises(OSError):
        await env.runner.record_review(env.key(), decision="APPROVED", actor_id="user.owner")
    stored = env.head().review
    assert stored is not None
    content = b"another result"
    digest = hashlib.sha256(content).hexdigest()
    record = ArtifactRecord(
        artifact_id="artifact.other",
        scope=env.bundle().run.scope,
        locator=artifact_locator(digest),
        content_sha256=digest,
        byte_count=len(content),
        media_type="text/plain",
        created_at=datetime_now(),
    )
    publish_result_artifact(
        record,
        content,
        task_key=env.key(),
        task_store=env.task_store,
        execution_store=env.execution_store,
        content_store=env.content_store,
        invocation_history=env.invocation_store,
    )
    assert env.head().review == stored
    assert len(env.head().task.result_artifact_refs) == 2


# ---- contract: the additive NOT_STARTED error kind --------------------------------------

# Pinned on develop 2a69531 (before NOT_STARTED existed): an existing-kind result and the
# invocation receipt fingerprint over it. Adding an enum value must not move either digest.
_PINNED_RESULT_SHA256 = "a044a48be0c299c552598ecbe57bcf406fbe7b92d1f338dc63db5ce09c0fb4a9"
_PINNED_RECEIPT_FINGERPRINT = "5e5403df2de19b036db48b5444707a1d0d79714a556b380be6df475461340253"


def _pinned_inputs() -> tuple[Any, Any, Any]:
    from datetime import UTC, datetime

    from agent_harness.contracts import (
        ProviderEventBatch,
        ProviderExecutionRequest,
        ProviderExecutionResult,
        RunScope,
    )
    from agent_harness.contracts.providers import ProviderError, ProviderIdentity

    stamp = datetime(2026, 4, 1, 12, tzinfo=UTC)
    scope = RunScope(project_id="project.pin", task_id="task.pin", run_id="run.pin")
    request = ProviderExecutionRequest(
        request_id="request.pin",
        snapshot_id="snapshot.pin",
        scope=scope,
        step_id="step.pin",
        attempt_id="attempt.pin",
        agent_id="agent.pin",
        profile_id="profile.pin",
        provider=ProviderIdentity(
            provider_id="provider.pin", adapter_id="adapter.pin", adapter_version="1"
        ),
        instructions="pin",
        workspace_ref="task-workspace",
        timeout_seconds=30,
    )
    result = ProviderExecutionResult(
        request_id="request.pin",
        scope=scope,
        attempt_id="attempt.pin",
        outcome="FAILED",
        started_at=stamp,
        finished_at=stamp,
        observed_at=stamp,
        process_terminated=True,
        effects="NONE",
        error=ProviderError(kind="TRANSIENT_FAILURE", message="pinned failure", observed_at=stamp),
    )
    return request, result, ProviderEventBatch(request=request, result=result)


def test_existing_provider_result_and_receipt_digests_are_unchanged() -> None:
    import hashlib
    from datetime import UTC, datetime

    from agent_harness.providers import ProviderAdapterResult
    from agent_harness.state.invocations import ProviderInvocationPlan, ProviderInvocationReceipt

    request, result, batch = _pinned_inputs()
    assert hashlib.sha256(result.model_dump_json().encode()).hexdigest() == _PINNED_RESULT_SHA256
    receipt = ProviderInvocationReceipt(
        plan=ProviderInvocationPlan(request=request),
        response=ProviderAdapterResult(exchange=batch),
        received_at=datetime(2026, 4, 1, 12, tzinfo=UTC),
    )
    assert receipt.fingerprint == _PINNED_RECEIPT_FINGERPRINT


def test_not_started_is_a_definite_failure_kind() -> None:
    from datetime import UTC, datetime

    from pydantic import ValidationError

    from agent_harness.contracts import ProviderExecutionResult
    from agent_harness.contracts.providers import ProviderError

    request, result, _ = _pinned_inputs()
    stamp = datetime(2026, 4, 1, 12, tzinfo=UTC)
    error = ProviderError(kind="NOT_STARTED", message="no exchange", observed_at=stamp)
    ok = result.model_copy(update={"error": error})
    assert ProviderExecutionResult.model_validate_json(ok.model_dump_json()).error == error
    for outcome in ("SUCCEEDED", "UNKNOWN", "CANCELLED"):
        with pytest.raises(ValidationError):
            ProviderExecutionResult.model_validate(
                {**ok.model_dump(mode="python"), "outcome": outcome}
            )


# ---- the review report publisher --------------------------------------------------------


async def _store_review(env: RunnerEnv, decision: str = "APPROVED") -> Any:
    from agent_harness.core.product_closure import record_user_review

    head = env.head()
    return record_user_review(
        env.key(),
        decision=decision,  # type: ignore[arg-type]
        actor_id="user.owner",
        decided_at=datetime_now(),
        result_artifact=head.task.result_artifact_refs[-1],
        current_head_commit_id=env.workspaces.inspect("task.one").head_commit,
        task_store=env.task_store,
        execution_store=env.execution_store,
        content_store=env.content_store,
    )


def _report_for(env: RunnerEnv, review: Any, **changes: Any) -> Any:
    from agent_harness.contracts.evaluation import (
        UserReviewPlan,
        UserReviewReport,
        product_task_input_sha256,
    )

    digest = changes.pop("digest", None) or product_task_input_sha256(env.head().task)
    values: dict[str, Any] = {
        "project_id": PROJECT,
        "task_id": "task.one",
        "snapshot_id": "snapshot.runner",
        "task_input_sha256": digest,
        "plan": UserReviewPlan(task_input_sha256=digest),
        "decision": review.decision,
        "actor_id": review.actor_id,
        "decided_at": review.decided_at,
        "result_artifact": review.result_artifact,
        "result_artifact_sha256": review.result_artifact_sha256,
        "head_commit_id": review.head_commit_id,
    }
    values.update(changes)
    return UserReviewReport.model_validate(values)


def _publish_report(env: RunnerEnv, report: Any, created_at: Any = None) -> Any:
    from agent_harness.core.publication import publish_review_report

    return publish_review_report(
        report,
        artifact_id="artifact.review",
        created_at=created_at or datetime_now(),
        task_key=env.key(),
        task_store=env.task_store,
        execution_store=env.execution_store,
        content_store=env.content_store,
        invocation_history=env.invocation_store,
    )


async def test_the_review_report_needs_a_stored_decision_and_an_open_task(
    tmp_path: Path,
) -> None:
    from agent_harness.core.publication import ArtifactPublicationIneligible

    env = make_env(tmp_path)
    await to_review(env)
    review = await _store_review(env)
    # the decision is stored on the Task, which still waits for approval: reports need RUNNING
    with pytest.raises(ArtifactPublicationIneligible, match="does not permit report"):
        _publish_report(env, _report_for(env, review))
    other = make_env(tmp_path / "other")
    await to_review(other)
    other_review = await _store_review(other)
    # a report for a Task whose stored review is absent is refused: use the first Task's
    # review facts against a Task that has none (built before its own decision exists)
    third = make_env(tmp_path / "third")
    await to_review(third)
    await third.runner._set_task_state(third.head(), "RUNNING", "Test resume.")
    with pytest.raises(ArtifactPublicationIneligible, match="not stored on the Task"):
        _publish_report(third, _report_for(third, other_review))


async def test_the_review_report_must_repeat_the_stored_decision(tmp_path: Path) -> None:
    from agent_harness.core.publication import ArtifactPublicationIneligible

    env = make_env(tmp_path)
    await to_review(env)
    review = await _store_review(env)
    await env.runner._set_task_state(env.head(), "RUNNING", "Test resume.")
    with pytest.raises(ArtifactPublicationIneligible, match="differs from the stored review"):
        _publish_report(env, _report_for(env, review, decision="REJECTED"))
    with pytest.raises(ArtifactPublicationIneligible, match="different Task inputs"):
        _publish_report(env, _report_for(env, review, digest="0" * 64))
    stamp = datetime_now()
    published = _publish_report(env, _report_for(env, review), stamp)
    assert published.reference in env.head().task.validation_artifact_refs
    assert env.head().review == review  # carried through the Task write
    # an exact repeat (same record) is a fixed point
    assert _publish_report(env, _report_for(env, review), stamp).reference == published.reference


# ---- repeatable submission and the workspace resolver -----------------------------------


async def test_a_submission_interrupted_before_the_run_is_finished_by_a_repeat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path)

    def broken(task_id: str) -> Any:
        raise OSError("worktree creation failed")

    real = env.workspaces.create
    monkeypatch.setattr(env.workspaces, "create", broken)
    with pytest.raises(OSError):
        await submit(env)
    assert env.head().task.state == "PENDING"
    monkeypatch.setattr(env.workspaces, "create", real)
    await submit(env)
    head = env.head()
    assert head.task.state == "RUNNING" and head.current_run is not None
    assert env.bundle().run.state == "RUNNING"


async def test_the_adapter_resolver_maps_the_task_workspace_reference(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    await submit(env)
    env.factory_queue.append(env.fake("SUCCESS"))
    await env.runner.run(env.key())
    context = env.contexts[0]
    expected = env.workspaces.resolve("task-workspace:task.one")
    assert context.workspace_resolver("task-workspace") == expected
    with pytest.raises(RunnerRefused, match="unknown workspace reference"):
        context.workspace_resolver("task-workspace:task.one")
    assert context.task_key == env.key() and context.profile.profile_id == "profile.alpha"


# ---- the published change report and cancellation ---------------------------------------


async def test_the_change_report_pins_branch_commits_diff_and_final_message(
    tmp_path: Path,
) -> None:
    from agent_harness.contracts.evaluation import decode_change_report
    from agent_harness.state import read_verified_artifact

    env = make_env(tmp_path)
    await to_review(env)
    head = env.head()
    reference = head.task.result_artifact_refs[-1]
    content = read_verified_artifact(reference, env.execution_store, env.content_store)
    report = decode_change_report(content)
    assert report.project_id == PROJECT and report.task_id == "task.one"
    assert report.branch_name == "harness/task.one"
    assert report.base_commit_id == raw_git(env.repository, "rev-parse", "main")
    assert report.head_commit_id == raw_git(env.repository, "rev-parse", "harness/task.one")
    assert report.head_commit_id != report.base_commit_id
    assert "greeting.txt" in report.diff_stat
    assert report.final_message == "All done."
    # the review pins the result digest and this head commit
    review = await _store_review(env)
    assert review.head_commit_id == report.head_commit_id
    import hashlib

    assert review.result_artifact_sha256 == hashlib.sha256(content).hexdigest()


async def test_a_cancelled_attempt_ends_the_step_and_closes_the_task_cancelled(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    await submit(env)
    env.factory_queue.append(env.fake("CANCELLATION"))
    outcome = await env.runner.run(env.key())
    assert outcome.status == "CLOSED" and outcome.task_state == "CANCELLED"
    bundle = env.bundle()
    assert [s.state for s in bundle.steps] == ["CANCELLED"] and bundle.run.state == "CANCELLED"


# ---- live restrictions on the retry path, forged not-started ----------------------------


def _disabling_fake(env: RunnerEnv, change: Any) -> Any:
    from agent_harness.providers import FakeProviderAdapter

    class Changing(FakeProviderAdapter):
        async def execute(self, *args: Any, **kwargs: Any) -> Any:
            result = await super().execute(*args, **kwargs)
            change()  # the catalog changes during the failing turn
            return result

    return lambda context: Changing(fixture_test_only=True, scenario="TRANSIENT_FAILURE")


def _disable_alpha(env: RunnerEnv) -> None:
    from agent_harness.state.product_catalog import CatalogProfile

    stored = env.catalog.get_profile("profile.alpha")
    assert stored is not None
    env.catalog.put_profile(
        CatalogProfile.model_validate(
            {**stored.model_dump(mode="python"), "settings_revision": 2, "enabled": False}
        ),
        stored.settings_revision,
    )


def _revoke_role(env: RunnerEnv) -> None:
    from agent_harness.state.product_catalog import RoleApprovalEvent  # noqa: F401

    env.catalog.revoke_role_approval(
        "role.dev", 1, actor="user.owner", at=datetime_now(), expected_events=1
    )


@pytest.mark.parametrize("change", [_disable_alpha, _revoke_role], ids=["disabled", "revoked"])
async def test_a_retry_gets_no_model_turn_after_the_restrictions_changed(
    tmp_path: Path, change: Any
) -> None:
    env = make_env(tmp_path, profiles=("alpha",))
    await submit(env)
    env.factory_queue.append(_disabling_fake(env, lambda: change(env)))
    env.factory_queue.append(env.fake("SUCCESS"))
    outcome = await env.runner.run(env.key())
    assert [c.agent.agent_id for c in env.contexts] == ["agent.alpha"]  # no second adapter
    assert outcome.status == "WAITING_FOR_QUOTA"
    assert [a.outcome for a in env.bundle().attempts] == ["FAILED"]
    assert len(env.factory_queue) == 1


async def test_a_disabled_profile_is_not_retried_and_the_other_agent_takes_over(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    await submit(env)
    env.factory_queue.append(_disabling_fake(env, lambda: _disable_alpha(env)))
    env.factory_queue.append(env.fake("SUCCESS"))
    outcome = await env.runner.run(env.key())
    assert outcome.status == "WAITING_FOR_APPROVAL"
    assert [c.agent.agent_id for c in env.contexts] == ["agent.alpha", "agent.beta"]


async def test_an_adapter_reported_not_started_still_counts_as_a_model_turn(
    tmp_path: Path,
) -> None:
    # Only the runner's own record is excluded from the turn count: an adapter that
    # claims NOT_STARTED uses its turn (and is an ordinary provider failure).
    env = make_env(tmp_path, limits=(3, 4, 1))
    await submit(env)
    env.factory_queue.append(env.scripted(outcome="FAILED", error_kind="NOT_STARTED"))
    outcome = await env.runner.run(env.key())
    assert outcome.status == "CLOSED" and outcome.task_state == "FAILED"
    bundle = env.bundle()
    assert bundle.steps[-1].end_reason == "LIMIT_REACHED" and len(bundle.attempts) == 1


async def test_an_adapter_reported_not_started_is_stored_as_a_provider_failure(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    await submit(env)
    env.factory_queue.append(env.scripted(outcome="FAILED", error_kind="NOT_STARTED"))
    env.factory_queue.append(env.fake("SUCCESS"))
    await env.runner.run(env.key())
    scope = env.bundle().run.scope
    stored = env.invocation_store.get_invocation_for_attempt(scope, "attempt.1.1")
    assert stored is not None and stored.receipt is not None
    result = stored.receipt.response.exchange.result
    assert result is not None and result.error is not None
    assert result.error.kind == "PROVIDER_FAILURE"
    assert "adapter-reported NOT_STARTED" in result.error.message


async def test_observed_account_differing_from_catalog_hash_refuses_selection(
    tmp_path: Path,
) -> None:
    from product_runner_support import ROLE, reading

    from agent_harness.core.product_runner_select import select_agent
    from agent_harness.core.product_runner_types import NoEligibleAgent

    env = make_env(tmp_path, profiles=("alpha",), shared_account={"alpha": "a" * 64})
    env.observer.answers = {"profile.alpha": reading(account="b" * 64)}
    result = await select_agent(
        env.catalog, env.snapshot, env.observer, role_id=ROLE, role_revision=1
    )
    assert isinstance(result, NoEligibleAgent)
    env.observer.answers = {"profile.alpha": reading(account="a" * 64)}
    result = await select_agent(
        env.catalog, env.snapshot, env.observer, role_id=ROLE, role_revision=1
    )
    assert not isinstance(result, NoEligibleAgent)


async def test_a_provider_retry_is_refused_by_admission_before_any_quota_observation(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path, profiles=("alpha",))
    await submit(env)
    refuse = False

    def admission(*_args: Any) -> None:
        if refuse:
            raise RuntimeError("candidate refused")

    def flip() -> None:
        nonlocal refuse
        refuse = True  # admission starts refusing during the failing turn

    env.runner._candidate_admission = admission
    env.factory_queue.append(_disabling_fake(env, flip))
    env.factory_queue.append(env.fake("SUCCESS"))
    with pytest.raises(RuntimeError, match="candidate refused"):
        await env.runner.run(env.key())
    assert env.observer.calls == ["profile.alpha"]  # selection only; the retry observed nothing
