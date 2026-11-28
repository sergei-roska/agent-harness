"""Reviewer/Tester workflow wiring (M2-W2): fake Developer and Reviewer through the runner loop."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from product_runner_support import RunnerEnv, make_env, submit

from agent_harness.contracts import ArtifactReference
from agent_harness.contracts.reviewer_artifacts import (
    HandoffDocument,
    ReviewerDiagnosticDocument,
    ReviewerReportDocument,
    ReviewRequestDocument,
    decode_document,
    parse_reviewer_output,
)
from agent_harness.core.reviewer_handoff import HandoffConflict, write_handoff
from agent_harness.state import read_verified_artifact

pytestmark = pytest.mark.filterwarnings("ignore")

LIMITS = (3, 8, 10)


def test_reviewer_output_ignores_only_unknown_top_level_fields() -> None:
    finding = {"severity": "LOW", "criterion": "c1", "evidence": "diff", "reason": "details"}
    message = {"verdict": "APPROVE", "round_number": 1, "findings": [finding]}
    expected = parse_reviewer_output(json.dumps(message))
    assert parse_reviewer_output(json.dumps({**message, "summary": "Looks good"})) == expected

    finding["summary"] = "extra"
    with pytest.raises(ValueError, match="the Reviewer output is not a valid report object"):
        parse_reviewer_output(json.dumps(message))


def stored(env: RunnerEnv, artifact_id: str) -> bytes:
    reference = ArtifactReference(artifact_id=artifact_id, scope=env.bundle().run.scope)
    return read_verified_artifact(reference, env.execution_store, env.content_store)


def developer(env: RunnerEnv, version: int) -> None:
    text = f"hello {version}\n"
    env.factory_queue.append(env.scripted(write={"greeting.txt": text}, message=f"Done {version}."))


def reviewer(env: RunnerEnv, verdict: str, *, result_sha256: str | None = None) -> None:
    """Queue a fake Reviewer that echoes the round and optionally a legacy result digest."""

    def make(context: Any) -> Any:
        number = max(
            int(a.artifact_id.rsplit(".", 1)[1])
            for a in env.bundle().artifacts
            if a.artifact_id.startswith("artifact.review_request.")
        )
        finding = {
            "severity": "HIGH",
            "criterion": "greeting.txt exists on the Task branch.",
            "evidence": "greeting.txt",
            "reason": "needs rework" if verdict == "REJECT" else "fine",
        }
        message = json.dumps(
            {
                "verdict": verdict,
                "round_number": number,
                **({"result_sha256": result_sha256} if result_sha256 is not None else {}),
                "findings": [finding] if verdict == "REJECT" else [],
                "checks_reviewed": ["read the diff"],
                "criterion_evidence": [{"criterion": "c1", "evidence": "greeting.txt"}],
                "limits": [],
            }
        )
        return env.scripted(message=message)(context)

    env.factory_queue.append(make)


def step_agents(env: RunnerEnv) -> list[str]:
    return [step.agent_id or "" for step in env.bundle().steps]


async def test_reject_rework_approve_reaches_user_review_once(tmp_path: Path) -> None:
    env = make_env(tmp_path, limits=LIMITS, reviewer=True)
    await submit(env)
    developer(env, 1)
    reviewer(env, "REJECT")
    developer(env, 2)
    reviewer(env, "APPROVE", result_sha256="garbled")
    outcome = await env.runner.run(env.key())
    assert outcome.status == "WAITING_FOR_APPROVAL"
    bundle = env.bundle()
    assert step_agents(env) == ["agent.alpha", "agent.rev", "agent.alpha", "agent.rev"]
    assert [s.state for s in bundle.steps] == ["COMPLETED"] * 4
    assert len({s.step_id for s in bundle.steps}) == 4 and len(bundle.attempts) == 4
    head = env.head()
    assert head.task.state == "WAITING_FOR_APPROVAL" and head.review is None
    assert [r.artifact_id for r in head.task.result_artifact_refs] == [
        "artifact.result",
        "artifact.result.rework.1",
    ]
    for number, verdict in ((1, "REJECT"), (2, "APPROVE")):
        request_id = f"artifact.review_request.{number}"
        request = decode_document(ReviewRequestDocument, stored(env, request_id))
        report = decode_document(
            ReviewerReportDocument, stored(env, f"artifact.reviewer_report.{number}")
        )
        assert report.verdict == verdict
        assert report.result == request.result
        assert report.request_sha256 == next(
            a.content_sha256 for a in bundle.artifacts if a.artifact_id == request_id
        )
    # Repeating the call dispatches nothing (the fake queue is empty and would raise).
    assert (await env.runner.run(env.key())).status == "WAITING_FOR_APPROVAL"
    assert len(env.bundle().steps) == 4
    closed = await env.runner.record_review(env.key(), decision="APPROVED", actor_id="user.owner")
    assert closed.status == "CLOSED" and closed.task_state == "COMPLETED"


@pytest.mark.parametrize(
    ("message", "reason"),
    [
        ('{"verdict": "APPROVE", "round_number": 2}', "MISMATCH"),
        ("{", "MALFORMED"),
    ],
)
async def test_invalid_reviewer_output(tmp_path: Path, message: str, reason: str) -> None:
    env = make_env(tmp_path, limits=LIMITS, reviewer=True)
    await submit(env)
    developer(env, 1)
    env.factory_queue.append(env.scripted(message=message))
    assert (await env.runner.run(env.key())).status == "WAITING_FOR_APPROVAL"
    diagnostic = decode_document(
        ReviewerDiagnosticDocument, stored(env, "artifact.reviewer_diagnostic.1")
    )
    assert diagnostic.reason == reason


async def test_unchanged_result_reaches_user_review_without_another_round(
    tmp_path: Path,
) -> None:
    unchanged = make_env(tmp_path, limits=LIMITS, reviewer=True)
    await submit(unchanged)
    developer(unchanged, 1)
    reviewer(unchanged, "REJECT")
    developer(unchanged, 1)  # same bytes: no new commit, so no further review round
    assert (await unchanged.runner.run(unchanged.key())).status == "WAITING_FOR_APPROVAL"
    assert len(unchanged.bundle().steps) == 3
    closed = await unchanged.runner.record_review(
        unchanged.key(), decision="REJECTED", actor_id="user.owner"
    )
    assert closed.status == "CLOSED" and closed.task_state == "FAILED"


async def test_reviewer_snapshot_gets_minimum_effective_run_limits(tmp_path: Path) -> None:
    env = make_env(tmp_path, limits=(3, 4, 4), reviewer=True)
    await submit(env)
    limits = await env.runner._effective_run_limits(env.bundle())
    assert limits.max_steps_per_run == 6
    assert limits.max_model_turns_per_task == 8
    assert env.catalog.get_limits(env.key().project_id).max_steps_per_run == 4

    for version in (1, 2, 3):
        developer(env, version)
        reviewer(env, "REJECT")
    assert (await env.runner.run(env.key())).status == "WAITING_FOR_APPROVAL"
    assert len(env.bundle().steps) == 6
    assert len(env.bundle().attempts) == 6


class LostAck(Exception):
    pass


async def lost_ack_handoff(env: RunnerEnv, monkeypatch: pytest.MonkeyPatch) -> HandoffDocument:
    """Commit the Developer-to-Reviewer handoff, lose its acknowledgement, return its document."""
    await submit(env)
    developer(env, 1)
    real = env.execution_store.write_run_bundle

    def write(request: Any) -> Any:
        receipt = real(request)
        if any(a.artifact_id == "artifact.handoff.to_reviewer.1" for a in request.bundle.artifacts):
            raise LostAck
        return receipt

    monkeypatch.setattr(env.execution_store, "write_run_bundle", write)
    with pytest.raises(LostAck):
        await env.runner.run(env.key())
    monkeypatch.setattr(env.execution_store, "write_run_bundle", real)
    assert step_agents(env) == ["agent.alpha", "agent.rev"]
    return decode_document(HandoffDocument, stored(env, "artifact.handoff.to_reviewer.1"))


def replay(env: RunnerEnv, document: HandoffDocument) -> Any:
    return write_handoff(
        execution_store=env.execution_store,
        content_store=env.content_store,
        task_store=env.task_store,
        scope=env.bundle().run.scope,
        document=document,
        now=env.bundle().run.updated_at,
    )


async def test_lost_ack_handoff_replays_without_a_duplicate_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path, limits=LIMITS, reviewer=True)
    document = await lost_ack_handoff(env, monkeypatch)
    again = replay(env, document)
    assert again.replayed and again.step.step_id == document.target_step_id
    assert step_agents(env) == ["agent.alpha", "agent.rev"]
    prompt = env.runner._render_workflow_input(env.bundle(), "agent.rev")
    assert "Echo round_number=1." in prompt
    assert "request_sha256=" not in prompt
    assert "result_sha256=" not in prompt
    assert "head_commit=" not in prompt
    assert "harness_run_command" in prompt
    reviewer(env, "APPROVE")
    assert (await env.runner.run(env.key())).status == "WAITING_FOR_APPROVAL"
    assert len(env.bundle().steps) == 2 and len(env.bundle().attempts) == 2


async def test_received_reviewer_receipt_projects_after_restart_without_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path, limits=LIMITS, reviewer=True)
    await submit(env)
    developer(env, 1)
    reviewer(env, "APPROVE")
    record_response = env.invocation_store.record_response
    lost_receipt_ack: list[str] = []

    def interrupt_after_receipt(key: Any, response: Any) -> Any:
        receipt = record_response(key, response)
        if response.exchange.request.agent_id == "agent.rev":
            lost_receipt_ack.append(key.attempt_id)
            raise LostAck
        return receipt

    monkeypatch.setattr(env.invocation_store, "record_response", interrupt_after_receipt)
    with pytest.raises(LostAck):
        await env.runner.run(env.key())
    monkeypatch.setattr(env.invocation_store, "record_response", record_response)

    assert len(lost_receipt_ack) == 1
    bundle_before = env.bundle()
    assert step_agents(env) == ["agent.alpha", "agent.rev"]
    assert [step.state for step in bundle_before.steps] == ["COMPLETED", "RUNNING"]
    assert len(bundle_before.attempts) == 2
    reviewer_attempt = bundle_before.attempts[1]
    retained = env.invocation_store.get_invocation_for_attempt(
        bundle_before.run.scope, reviewer_attempt.attempt_id
    )
    assert retained is not None and retained.phase == "RECEIVED" and retained.receipt is not None
    assert not any(
        artifact.artifact_id.startswith("artifact.reviewer_report.")
        for artifact in bundle_before.artifacts
    )
    assert env.head().task.state == "RUNNING"
    assert env.head().review is None
    assert len(env.contexts) == 2 and not env.factory_queue


async def test_caller_cancellation_after_reviewer_receipt_recovers_without_redispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate

    env = make_env(tmp_path, limits=LIMITS, reviewer=True)
    gate = ProductProcessUseGate("1")
    env.runner = env.new_runner(process_use_gate=gate, process_use_generation="1")
    await submit(env)
    developer(env, 1)
    reviewer(env, "APPROVE")
    record_response = env.invocation_store.record_response
    receipt_committed = asyncio.Event()
    wait_after_receipt = asyncio.Event()

    def retain_reviewer_response(key: Any, response: Any) -> Any:
        return record_response(key, response)

    monkeypatch.setattr(env.invocation_store, "record_response", retain_reviewer_response)
    call = env.runner._call

    async def pause_after_reviewer_receipt(function: Any, /, *args: Any, **kwargs: Any) -> Any:
        result = await call(function, *args, **kwargs)
        if (
            function is retain_reviewer_response
            and args[1].exchange.request.agent_id == "agent.rev"
        ):
            receipt_committed.set()
            await wait_after_receipt.wait()
        return result

    monkeypatch.setattr(env.runner, "_call", pause_after_reviewer_receipt)
    active = asyncio.create_task(env.runner.run(env.key()))
    await asyncio.wait_for(receipt_committed.wait(), timeout=5)

    bundle_before_cancel = env.bundle()
    assert step_agents(env) == ["agent.alpha", "agent.rev"]
    assert [step.state for step in bundle_before_cancel.steps] == ["COMPLETED", "RUNNING"]
    assert len(bundle_before_cancel.attempts) == 2
    reviewer_attempt = bundle_before_cancel.attempts[1]
    retained = env.invocation_store.get_invocation_for_attempt(
        bundle_before_cancel.run.scope, reviewer_attempt.attempt_id
    )
    assert retained is not None and retained.phase == "RECEIVED" and retained.receipt is not None
    assert env.head().task.state == "RUNNING"
    assert env.head().review is None
    assert not any(
        artifact.artifact_id.startswith("artifact.reviewer_report.")
        for artifact in bundle_before_cancel.artifacts
    )
    assert len(env.contexts) == 2 and not env.factory_queue

    active.cancel()
    with pytest.raises(asyncio.CancelledError):
        await active
    wait_after_receipt.set()
    monkeypatch.setattr(env.invocation_store, "record_response", record_response)
    drained_lease = await asyncio.wait_for(gate.acquire("1"), timeout=1)
    gate.release(drained_lease)

    assert (
        env.invocation_store.get_invocation_for_attempt(
            bundle_before_cancel.run.scope, reviewer_attempt.attempt_id
        )
        == retained
    )
    assert env.bundle() == bundle_before_cancel
    assert env.head().task.state == "RUNNING" and env.head().review is None

    restarted = env.new_runner()
    assert (await restarted.run(env.key())).status == "WAITING_FOR_APPROVAL"
    bundle_after = env.bundle()
    request = decode_document(ReviewRequestDocument, stored(env, "artifact.review_request.1"))
    report = decode_document(ReviewerReportDocument, stored(env, "artifact.reviewer_report.1"))
    reviewer_step = bundle_after.steps[1]
    assert report.verdict == "APPROVE"
    assert report.result == request.result
    assert report.reviewer_step_id == reviewer_step.step_id
    assert report.reviewer_attempt_id == reviewer_attempt.attempt_id
    assert reviewer_attempt.agent_id == "agent.rev"
    assert [step.agent_id for step in bundle_after.steps] == ["agent.alpha", "agent.rev"]
    assert len(bundle_after.attempts) == 2
    assert not any(
        artifact.artifact_id.startswith("artifact.handoff.to_developer.")
        for artifact in bundle_after.artifacts
    )
    assert (
        sum(
            artifact.artifact_id == "artifact.reviewer_report.1"
            for artifact in bundle_after.artifacts
        )
        == 1
    )
    assert env.head().task.state == "WAITING_FOR_APPROVAL"
    assert env.head().review is None
    assert (
        env.invocation_store.get_invocation_for_attempt(
            bundle_after.run.scope, reviewer_attempt.attempt_id
        )
        == retained
    )
    assert len(env.contexts) == 2 and not env.factory_queue

    task_after_recovery = env.head()
    repeated = env.new_runner()
    assert (await repeated.run(env.key())).status == "WAITING_FOR_APPROVAL"
    assert env.bundle() == bundle_after
    assert env.head() == task_after_recovery
    assert len(env.contexts) == 2 and not env.factory_queue


async def test_stop_during_admitted_reviewer_attempt_defers_report_until_fresh_admission(
    tmp_path: Path,
) -> None:
    from agent_harness.core.product_dispatch import GenerationDispatchHandoff
    from agent_harness.providers.base import DispatchHandoffResult

    env = make_env(tmp_path, limits=LIMITS, reviewer=True)
    await submit(env)
    developer(env, 1)
    reviewer(env, "APPROVE")
    reviewer_started = asyncio.Event()
    settle_reviewer = asyncio.Event()

    class StopAwareScriptedAdapter:
        def __init__(self, adapter: Any, *, reviewer_attempt: bool = False) -> None:
            self._adapter = adapter
            self._reviewer_attempt = reviewer_attempt
            self.capabilities = adapter.capabilities

        async def execute(
            self,
            request: Any,
            snapshot: Any,
            attempt: Any,
            *,
            cancellation: asyncio.Event | None = None,
            authorizer: Any = None,
            actions: tuple[Any, ...] = (),
            dispatch_handoff: Any = None,
        ) -> Any:
            assert dispatch_handoff is not None

            async def acknowledge_request() -> DispatchHandoffResult:
                return DispatchHandoffResult(status="ACKNOWLEDGED", value=None)

            handoff_receipt = await dispatch_handoff(acknowledge_request)
            assert handoff_receipt.status == "ACKNOWLEDGED"
            if self._reviewer_attempt:
                reviewer_started.set()
                await settle_reviewer.wait()
            return await self._adapter.execute(
                request,
                snapshot,
                attempt,
                cancellation=cancellation,
                authorizer=authorizer,
                actions=actions,
            )

    developer_factory, reviewer_factory = env.factory_queue
    env.factory_queue[:] = [
        lambda context: StopAwareScriptedAdapter(developer_factory(context)),
        lambda context: StopAwareScriptedAdapter(reviewer_factory(context), reviewer_attempt=True),
    ]
    dispatch = GenerationDispatchHandoff("generation.one", handoff_timeout_seconds=2)
    cancellation = asyncio.Event()
    env.runner = env.new_runner(
        dispatch_handoff=dispatch,
        dispatch_generation="generation.one",
    )
    active = asyncio.create_task(env.runner.run(env.key(), cancellation=cancellation))
    await asyncio.wait_for(reviewer_started.wait(), timeout=5)

    reviewer_attempt = env.bundle().attempts[-1]
    assert reviewer_attempt.agent_id == "agent.rev"
    inflight = env.invocation_store.get_invocation_for_attempt(
        env.bundle().run.scope, reviewer_attempt.attempt_id
    )
    assert inflight is not None and inflight.phase == "DISPATCHED" and inflight.receipt is None
    assert env.head().task.state == "RUNNING" and env.head().review is None

    stop_committed = False

    async def commit_stop() -> None:
        nonlocal stop_committed
        stop_committed = True
        cancellation.set()

    await dispatch.stop("generation.one", commit_stop)
    assert stop_committed and cancellation.is_set() and not settle_reviewer.is_set()
    assert not active.done()
    settle_reviewer.set()
    outcome = await active

    assert outcome.status == "DISPATCH_FENCED"
    bundle = env.bundle()
    retained = env.invocation_store.get_invocation_for_attempt(
        bundle.run.scope, reviewer_attempt.attempt_id
    )
    assert retained is not None and retained.phase == "RECEIVED" and retained.receipt is not None
    assert len(bundle.attempts) == 2
    assert len(bundle.steps) == 2
    assert [step.state for step in bundle.steps] == ["COMPLETED", "COMPLETED"]
    assert step_agents(env) == ["agent.alpha", "agent.rev"]
    assert not any(
        artifact.artifact_id == "artifact.reviewer_report.1" for artifact in bundle.artifacts
    )
    assert not any(
        artifact.artifact_id.startswith("artifact.handoff.to_developer.")
        for artifact in bundle.artifacts
    )
    assert env.head().task.state == "RUNNING" and env.head().review is None
    assert len(env.contexts) == 2 and not env.factory_queue

    repeated = await env.new_runner(
        dispatch_handoff=dispatch,
        dispatch_generation="generation.one",
    ).run(env.key(), cancellation=cancellation)
    assert repeated.status == "DISPATCH_FENCED"
    assert env.bundle() == bundle
    assert (
        env.invocation_store.get_invocation_for_attempt(
            bundle.run.scope, reviewer_attempt.attempt_id
        )
        == retained
    )
    assert len(env.contexts) == 2 and not env.factory_queue

    fresh_dispatch = GenerationDispatchHandoff("generation.two", handoff_timeout_seconds=2)
    restarted = env.new_runner(
        dispatch_handoff=fresh_dispatch,
        dispatch_generation="generation.two",
    )
    assert (await restarted.run(env.key())).status == "WAITING_FOR_APPROVAL"
    bundle_after = env.bundle()
    assert step_agents(env) == ["agent.alpha", "agent.rev"]
    assert [step.state for step in bundle_after.steps] == ["COMPLETED", "COMPLETED"]
    assert len(bundle_after.attempts) == 2
    assert env.head().task.state == "WAITING_FOR_APPROVAL"
    assert env.head().review is None
    assert len(env.contexts) == 2 and not env.factory_queue

    request = decode_document(ReviewRequestDocument, stored(env, "artifact.review_request.1"))
    report = decode_document(ReviewerReportDocument, stored(env, "artifact.reviewer_report.1"))
    reviewer_step = bundle_after.steps[1]
    assert report.verdict == "APPROVE"
    assert report.request_artifact_id == "artifact.review_request.1"
    assert report.request_sha256 == next(
        artifact.content_sha256
        for artifact in bundle_after.artifacts
        if artifact.artifact_id == "artifact.review_request.1"
    )
    assert report.result == request.result
    assert report.reviewer_step_id == reviewer_step.step_id
    assert report.reviewer_attempt_id == reviewer_attempt.attempt_id
    assert not any(
        artifact.artifact_id.startswith("artifact.handoff.to_developer.")
        for artifact in bundle_after.artifacts
    )
    assert (
        sum(
            artifact.artifact_id == "artifact.reviewer_report.1"
            for artifact in bundle_after.artifacts
        )
        == 1
    )
    assert (
        sum(
            reference.artifact_id == "artifact.reviewer_report.1"
            for reference in env.head().task.validation_artifact_refs
        )
        == 1
    )
    assert (
        env.invocation_store.get_invocation_for_attempt(
            bundle_after.run.scope, reviewer_attempt.attempt_id
        )
        == retained
    )

    task_after_projection = env.head()
    repeated_fresh = await env.new_runner(
        dispatch_handoff=fresh_dispatch,
        dispatch_generation="generation.two",
    ).run(env.key())
    assert repeated_fresh.status == "WAITING_FOR_APPROVAL"
    assert env.bundle() == bundle_after
    assert env.head() == task_after_projection
    assert len(env.contexts) == 2 and not env.factory_queue
    assert report.verdict == "APPROVE"
    assert report.request_artifact_id == "artifact.review_request.1"
    assert report.request_sha256 == next(
        artifact.content_sha256
        for artifact in bundle_after.artifacts
        if artifact.artifact_id == "artifact.review_request.1"
    )
    assert report.result == request.result
    assert report.reviewer_step_id == reviewer_step.step_id
    assert report.reviewer_attempt_id == reviewer_attempt.attempt_id
    assert reviewer_attempt.step_id == reviewer_step.step_id
    assert reviewer_attempt.agent_id == "agent.rev"
    assert not any(
        artifact.artifact_id.startswith("artifact.handoff.to_developer.")
        for artifact in bundle_after.artifacts
    )
    assert (
        sum(
            artifact.artifact_id == "artifact.reviewer_report.1"
            for artifact in bundle_after.artifacts
        )
        == 1
    )
    assert (
        sum(
            reference.artifact_id == "artifact.reviewer_report.1"
            for reference in env.head().task.validation_artifact_refs
        )
        == 1
    )
    projected = env.invocation_store.get_invocation_for_attempt(
        bundle_after.run.scope, reviewer_attempt.attempt_id
    )
    assert projected == retained

    task_after_projection = env.head()
    repeated = env.new_runner()
    assert (await repeated.run(env.key())).status == "WAITING_FOR_APPROVAL"
    assert env.bundle() == bundle_after
    assert env.head() == task_after_projection
    assert (
        env.invocation_store.get_invocation_for_attempt(
            bundle_after.run.scope, reviewer_attempt.attempt_id
        )
        == retained
    )
    assert len(env.contexts) == 2 and not env.factory_queue


async def test_changed_byte_under_the_same_identity_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path, limits=LIMITS, reviewer=True)
    document = await lost_ack_handoff(env, monkeypatch)
    with pytest.raises(HandoffConflict):
        replay(env, document.model_copy(update={"source_attempt_id": "attempt.9.9"}))
    good = stored(env, "artifact.handoff.to_reviewer.1")
    with pytest.raises(ValueError):
        decode_document(HandoffDocument, good.replace(b'"round_number":1', b'"round_number": 1'))
    assert step_agents(env) == ["agent.alpha", "agent.rev"]


async def test_reviewer_report_lost_ack_recovers_without_duplicate_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_harness.core import product_runner_workflow

    env = make_env(tmp_path, limits=LIMITS, reviewer=True)
    await submit(env)
    developer(env, 1)
    reviewer(env, "REJECT")
    publisher: Any = getattr(product_runner_workflow, "publish_validation_artifact")

    def lose_report_ack(record: Any, *args: Any, **kwargs: Any) -> Any:
        result = publisher(record, *args, **kwargs)
        if record.artifact_id == "artifact.reviewer_report.1":
            raise LostAck
        return result

    monkeypatch.setattr(product_runner_workflow, "publish_validation_artifact", lose_report_ack)
    with pytest.raises(LostAck):
        await env.runner.run(env.key())
    monkeypatch.setattr(product_runner_workflow, "publish_validation_artifact", publisher)

    report = stored(env, "artifact.reviewer_report.1")
    assert decode_document(ReviewerReportDocument, report).verdict == "REJECT"
    assert step_agents(env) == ["agent.alpha", "agent.rev"]
    assert len(env.bundle().attempts) == 2
    assert len(env.contexts) == 2
    reviewer_attempt = env.bundle().attempts[1]
    invocation = env.invocation_store.get_invocation_for_attempt(
        env.bundle().run.scope, reviewer_attempt.attempt_id
    )
    assert invocation is not None

    developer(env, 2)
    reviewer(env, "APPROVE")
    restarted = env.new_runner()
    assert restarted is not env.runner
    assert (await restarted.run(env.key())).status == "WAITING_FOR_APPROVAL"
    assert step_agents(env) == ["agent.alpha", "agent.rev", "agent.alpha", "agent.rev"]
    assert len(env.contexts) == 4 and len(env.bundle().attempts) == 4
    assert stored(env, "artifact.reviewer_report.1") == report
    assert (
        env.invocation_store.get_invocation_for_attempt(
            env.bundle().run.scope, reviewer_attempt.attempt_id
        )
        == invocation
    )
    artifact_ids = [artifact.artifact_id for artifact in env.bundle().artifacts]
    task_ids = [ref.artifact_id for ref in env.head().task.validation_artifact_refs]
    for artifact_id in (
        "artifact.reviewer_report.1",
        "artifact.handoff.to_reviewer.1",
        "artifact.handoff.to_developer.1",
        "artifact.handoff.to_reviewer.2",
        "artifact.reviewer_report.2",
    ):
        assert artifact_ids.count(artifact_id) == 1
        assert task_ids.count(artifact_id) == 1
    assert env.head().review is None


async def test_lost_ack_rework_handoff_recovers_without_duplicate_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path, limits=LIMITS, reviewer=True)
    await submit(env)
    developer(env, 1)
    reviewer(env, "REJECT")
    write_bundle = env.execution_store.write_run_bundle

    def lose_ack(request: Any) -> Any:
        receipt = write_bundle(request)
        if any(
            artifact.artifact_id == "artifact.handoff.to_developer.1"
            for artifact in request.bundle.artifacts
        ):
            raise LostAck
        return receipt

    monkeypatch.setattr(env.execution_store, "write_run_bundle", lose_ack)
    with pytest.raises(LostAck):
        await env.runner.run(env.key())
    monkeypatch.setattr(env.execution_store, "write_run_bundle", write_bundle)

    handoff_bytes = stored(env, "artifact.handoff.to_developer.1")
    handoff = decode_document(HandoffDocument, handoff_bytes)
    steps = env.bundle().steps
    assert step_agents(env) == ["agent.alpha", "agent.rev", "agent.alpha"]
    assert steps[-1].step_id == handoff.target_step_id
    assert steps[-1].state == "PENDING"
    replayed = replay(env, handoff)
    assert replayed.replayed and replayed.step.step_id == handoff.target_step_id
    assert len(env.bundle().steps) == 3
    assert len(env.contexts) == len(env.bundle().attempts) == 2
    reviewer_attempt = env.bundle().attempts[1]
    invocation = env.invocation_store.get_invocation_for_attempt(
        env.bundle().run.scope, reviewer_attempt.attempt_id
    )
    assert invocation is not None

    developer(env, 2)
    reviewer(env, "APPROVE")
    restarted = env.new_runner()
    assert restarted is not env.runner
    assert (await restarted.run(env.key())).status == "WAITING_FOR_APPROVAL"
    assert step_agents(env) == ["agent.alpha", "agent.rev", "agent.alpha", "agent.rev"]
    assert env.bundle().steps[2].step_id == handoff.target_step_id
    assert len(env.contexts) == len(env.bundle().attempts) == 4
    assert (
        env.invocation_store.get_invocation_for_attempt(
            env.bundle().run.scope, reviewer_attempt.attempt_id
        )
        == invocation
    )
    assert stored(env, "artifact.handoff.to_developer.1") == handoff_bytes
    artifact_ids = [artifact.artifact_id for artifact in env.bundle().artifacts]
    task_ids = [ref.artifact_id for ref in env.head().task.validation_artifact_refs]
    assert artifact_ids.count("artifact.handoff.to_developer.1") == 1
    assert task_ids.count("artifact.handoff.to_developer.1") == 1
    assert artifact_ids.count("artifact.reviewer_report.1") == 1
    assert env.head().review is None


async def test_partial_reviewer_report_recovers_task_reference_after_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path, limits=LIMITS, reviewer=True)
    await submit(env)
    developer(env, 1)
    reviewer(env, "REJECT")
    write_task = env.task_store.write_task
    report_id = "artifact.reviewer_report.1"

    def interrupt_task_reference(request: Any) -> Any:
        if any(ref.artifact_id == report_id for ref in request.task.validation_artifact_refs):
            raise LostAck
        return write_task(request)

    monkeypatch.setattr(env.task_store, "write_task", interrupt_task_reference)
    with pytest.raises(LostAck):
        await env.runner.run(env.key())
    monkeypatch.setattr(env.task_store, "write_task", write_task)

    report = stored(env, report_id)
    assert decode_document(ReviewerReportDocument, report).verdict == "REJECT"
    assert sum(item.artifact_id == report_id for item in env.bundle().artifacts) == 1
    assert all(ref.artifact_id != report_id for ref in env.head().task.validation_artifact_refs)
    assert step_agents(env) == ["agent.alpha", "agent.rev"]
    assert len(env.contexts) == len(env.bundle().attempts) == 2
    reviewer_attempt = env.bundle().attempts[1]
    invocation = env.invocation_store.get_invocation_for_attempt(
        env.bundle().run.scope, reviewer_attempt.attempt_id
    )
    assert invocation is not None

    developer(env, 2)
    reviewer(env, "APPROVE")
    restarted = env.new_runner()
    assert restarted is not env.runner
    assert (await restarted.run(env.key())).status == "WAITING_FOR_APPROVAL"
    assert step_agents(env) == ["agent.alpha", "agent.rev", "agent.alpha", "agent.rev"]
    assert len(env.contexts) == len(env.bundle().attempts) == 4
    assert stored(env, report_id) == report
    assert (
        env.invocation_store.get_invocation_for_attempt(
            env.bundle().run.scope, reviewer_attempt.attempt_id
        )
        == invocation
    )
    artifact_ids = [artifact.artifact_id for artifact in env.bundle().artifacts]
    task_ids = [ref.artifact_id for ref in env.head().task.validation_artifact_refs]
    for artifact_id in (report_id, "artifact.handoff.to_developer.1", "artifact.reviewer_report.2"):
        assert artifact_ids.count(artifact_id) == 1
        assert task_ids.count(artifact_id) == 1
    assert env.head().review is None


async def test_revoked_reviewer_cannot_dispatch_pending_handoff_after_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime

    env = make_env(tmp_path, limits=LIMITS, reviewer=True)
    handoff = await lost_ack_handoff(env, monkeypatch)
    report_id = "artifact.review_request.1"
    handoff_id = "artifact.handoff.to_reviewer.1"
    before = env.bundle()
    assert before.steps[-1].step_id == handoff.target_step_id
    assert before.steps[-1].state == "PENDING"
    assert len(before.attempts) == 1
    assert [context.agent.agent_id for context in env.contexts] == ["agent.alpha"]
    assert stored(env, report_id)
    original_handoff = stored(env, handoff_id)
    original_attempt = before.attempts[0]
    original_invocation = env.invocation_store.get_invocation_for_attempt(
        before.run.scope, original_attempt.attempt_id
    )
    assert original_invocation is not None
    observation_calls = list(env.observer.calls)

    env.catalog.revoke_role_approval(
        "role.reviewer_tester", 1, actor="user.owner", at=datetime.now(UTC), expected_events=1
    )
    restarted = env.new_runner()
    assert restarted is not env.runner
    outcome = await restarted.run(env.key())

    assert outcome.status == "WAITING_FOR_QUOTA"
    assert env.head().task.state == "WAITING_FOR_QUOTA"
    after = env.bundle()
    assert after.steps == before.steps
    assert after.attempts == before.attempts
    assert [context.agent.agent_id for context in env.contexts] == ["agent.alpha"]
    assert env.observer.calls == observation_calls
    assert env.invocation_store.get_invocation_for_attempt(after.run.scope, "attempt.2.1") is None
    assert (
        env.invocation_store.get_invocation_for_attempt(
            after.run.scope, original_attempt.attempt_id
        )
        == original_invocation
    )
    assert stored(env, handoff_id) == original_handoff
    assert sum(item.artifact_id == handoff_id for item in after.artifacts) == 1
    assert (
        sum(ref.artifact_id == handoff_id for ref in env.head().task.validation_artifact_refs) == 1
    )


@pytest.mark.parametrize("bad_bytes", [None, b"corrupt"])
async def test_cancellation_after_rework_handoff_prevents_rework_after_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_bytes: bytes | None
) -> None:
    from agent_harness.contracts import ProductTaskCancellationRequest
    from agent_harness.core import product_runner
    from agent_harness.core.reviewer_derivation import WorkflowRecovering
    from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate
    from agent_harness.state import SQLiteProductTaskCancellationStore

    env = make_env(tmp_path, limits=LIMITS, reviewer=True)
    await submit(env)
    developer(env, 1)
    reviewer(env, "REJECT")
    write_bundle = env.execution_store.write_run_bundle
    handoff_id = "artifact.handoff.to_developer.1"
    report_id = "artifact.reviewer_report.1"

    def interrupt_after_handoff(request: Any) -> Any:
        receipt = write_bundle(request)
        if any(artifact.artifact_id == handoff_id for artifact in request.bundle.artifacts):
            raise LostAck
        return receipt

    monkeypatch.setattr(env.execution_store, "write_run_bundle", interrupt_after_handoff)
    with pytest.raises(LostAck):
        await env.runner.run(env.key())
    monkeypatch.setattr(env.execution_store, "write_run_bundle", write_bundle)

    before = env.bundle()
    handoff_bytes = stored(env, handoff_id)
    handoff = decode_document(HandoffDocument, handoff_bytes)
    report_bytes = stored(env, report_id)
    assert decode_document(ReviewerReportDocument, report_bytes).verdict == "REJECT"
    assert step_agents(env) == ["agent.alpha", "agent.rev", "agent.alpha"]
    assert before.steps[-1].step_id == handoff.target_step_id
    assert before.steps[-1].state == "PENDING"
    assert len(before.attempts) == len(env.contexts) == 2
    reviewer_attempt = before.attempts[-1]
    invocation = env.invocation_store.get_invocation_for_attempt(
        before.run.scope, reviewer_attempt.attempt_id
    )
    assert invocation is not None and invocation.receipt is not None
    store = SQLiteProductTaskCancellationStore.initialize(tmp_path / "cancellations.sqlite")
    request = ProductTaskCancellationRequest(
        project_id=env.key().project_id, task_id=env.key().task_id, client_request_id="cancel.one"
    )
    retained = store.register(request.canonical_request_json.encode("ascii"))
    gate = ProductProcessUseGate("7")
    runner = env.new_runner(process_use_gate=gate, process_use_generation="7")
    read_artifact = env.content_store.read_artifact

    def missing_handoff(record: Any) -> Any:
        if record.artifact_id == handoff_id:
            return bad_bytes
        return read_artifact(record)

    monkeypatch.setattr(env.content_store, "read_artifact", missing_handoff)
    with pytest.raises(WorkflowRecovering, match="cannot be read and verified"):
        await runner.cancel_task(retained, env.key(), store, owner_generation=7)
    monkeypatch.setattr(env.content_store, "read_artifact", read_artifact)
    assert env.head().task.state == "RUNNING"
    assert env.bundle().run.state == "RUNNING"
    assert env.bundle().steps[-1].state == "PENDING"
    assert len(env.contexts) == 2

    end_run: Any = getattr(product_runner, "end_product_run")

    def interrupt_projection(*_args: Any, **_kwargs: Any) -> Any:
        raise LostAck

    monkeypatch.setattr(product_runner, "end_product_run", interrupt_projection)
    with pytest.raises(LostAck):
        await runner.cancel_task(retained, env.key(), store, owner_generation=7)
    monkeypatch.setattr(product_runner, "end_product_run", end_run)
    assert env.bundle().steps[-1].state == "CANCELLED"
    assert env.bundle().run.state == "RUNNING"
    monkeypatch.setattr(env.content_store, "read_artifact", missing_handoff)
    with pytest.raises(WorkflowRecovering, match="cannot be read and verified"):
        await runner.cancel_task(retained, env.key(), store, owner_generation=7)
    monkeypatch.setattr(env.content_store, "read_artifact", read_artifact)
    assert env.bundle().run.state == "RUNNING"
    result = await runner.cancel_task(retained, env.key(), store, owner_generation=7)

    assert result.status == "CLOSED" and result.task_state == "CANCELLED"
    assert env.head().task.state == "CANCELLED" and env.head().closure is not None
    after = env.bundle()
    assert after.run.state == "CANCELLED" and after.steps[-1].state == "CANCELLED"
    assert after.steps[-1].step_id == handoff.target_step_id
    assert after.attempts == before.attempts
    assert [context.agent.agent_id for context in env.contexts] == ["agent.alpha", "agent.rev"]
    assert env.invocation_store.get_invocation_for_attempt(after.run.scope, "attempt.3.1") is None
    assert (
        env.invocation_store.get_invocation_for_attempt(
            after.run.scope, reviewer_attempt.attempt_id
        )
        == invocation
    )
    assert stored(env, report_id) == report_bytes and stored(env, handoff_id) == handoff_bytes
    for artifact_id in (report_id, handoff_id):
        assert sum(item.artifact_id == artifact_id for item in after.artifacts) == 1
        assert (
            sum(ref.artifact_id == artifact_id for ref in env.head().task.validation_artifact_refs)
            == 1
        )

    assert (await runner.cancel_task(retained, env.key(), store, owner_generation=7)).status == (
        "UNCHANGED"
    )
    restarted = env.new_runner(process_use_gate=gate, process_use_generation="7")
    assert (await restarted.run(env.key())).status == "CLOSED"
    assert env.bundle() == after
    assert len(env.contexts) == 2
