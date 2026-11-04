"""Library-level runner of one PRODUCT Task (M2-03d3a), driven by explicit calls.

`submit` creates the Task, its workspace and its Run; `run` advances it until it waits for the
user's review, waits for quota, needs recovery or closes; `record_review` stores the user's
decision and closes the Task. The stores are authoritative: every call re-derives what to do next
from them, so a call can be repeated after a failure. There is no daemon, timer or restart
recovery here (d3b), and the Codex adapter wiring is not part of this module.

Writes go through the accepted components only: the Task and execution journals, the invocation
store (journal order: register, mark dispatched, execute, record response), the PRODUCT
projection, the publication writers and the PRODUCT closure. The fixture projection and the
fixture closure are never called.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import fcntl
import functools
import hashlib
import inspect
import json
import logging
import os
import stat
from collections.abc import Callable, Collection, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, TypeVar

from pydantic import ValidationError

from agent_harness.contracts import (
    ArtifactRecord,
    AttemptRecord,
    ConfigurationSnapshot,
    ExecutionBundle,
    ProviderExecutionRequest,
    RunScope,
    TaskRecord,
)
from agent_harness.contracts.evaluation import (
    ProductChangeReport,
    UserReviewPlan,
    UserReviewReport,
    encode_change_report,
    product_task_input_sha256,
)
from agent_harness.contracts.execution import AttemptReconciliation, ConfiningRule
from agent_harness.core.product_closure import close_task_for_runner_kind, record_user_review
from agent_harness.core.product_projection import (
    ProductProjection,
    RunDecision,
    StepDecision,
    end_product_run,
    project_product_attempt,
    reconcile_product_attempt,
)
from agent_harness.core.product_runner_bundle import (
    initial_bundle,
    with_attempt,
    with_live_actions,
    with_step,
    write_request,
)
from agent_harness.core.product_runner_rules import (
    LimitCheck,
    attempts_of,
    build_instructions,
    containment_proven,
    failure_class,
    final_message,
    is_not_started,
    not_started_response,
    reset_hint,
)
from agent_harness.core.product_runner_select import agent_permits, select_agent
from agent_harness.core.product_runner_types import (
    AdapterContext,
    AdapterFactory,
    NoEligibleAgent,
    ProductRunnerSettings,
    QuotaObserver,
    QuotaReading,
    RunnerBlocked,
    RunnerBusy,
    RunnerConflict,
    RunnerOutcome,
    RunnerRefused,
    Selection,
    below_margin,
    is_eligible,
)
from agent_harness.core.product_snapshot import require_product_snapshot
from agent_harness.core.publication import publish_result_artifact, publish_review_report
from agent_harness.core.workspaces import (
    WorkspaceError,
    WorkspaceManager,
    workspace_ref,
)
from agent_harness.providers.base import ActionAuthorizer, ProviderAdapter
from agent_harness.providers.fake import FakeProviderAdapter
from agent_harness.state import (
    ArtifactContentStore,
    ConfigurationStore,
    ExecutionStore,
    ExecutionStoreConflict,
    ProviderInvocationPlan,
    SQLiteProviderInvocationStore,
    StoredExecutionBundle,
    StoredTaskRecord,
    TaskKey,
    TaskReferenceError,
    TaskStore,
    TaskStoreConflict,
    TaskWriteRequest,
    artifact_locator,
    validate_execution_write_receipt,
    validate_task_write_receipt,
)
from agent_harness.state.invocations import InvocationActionJournal, ProviderInvocationRecord
from agent_harness.state.product_catalog import ProductCatalog
from agent_harness.state.tasks import receipt_is_settled

logger = logging.getLogger(__name__)

T = TypeVar("T")

_TERMINAL = frozenset({"COMPLETED", "FAILED", "CANCELLED"})
_KNOWN_OUTCOMES = frozenset({"SUCCEEDED", "FAILED", "CANCELLED"})
_RUN_ID = "run.1"
_RESULT_ARTIFACT_ID = "artifact.result"
_REVIEW_ARTIFACT_ID = "artifact.review"
_JSON_MEDIA_TYPE = "application/json"
_MAX_TRANSITIONS_PER_CALL = 400
_ENCODING = "agent-harness-product-runner-v1"


@dataclass(frozen=True)
class _Next:
    """Result of one transition: stop with an outcome, or loop. `fresh_failure` names the
    Attempt that failed during this very call (the profile is excluded for this round only)."""

    outcome: RunnerOutcome | None = None
    fresh_failure: str | None = None


class ProductRunner:
    """Runs one PRODUCT Task at a time per Task id (a per-Task flock is the single writer)."""

    def __init__(
        self,
        *,
        state_root: Path,
        project_id: str,
        role_id: str,
        configuration_store: ConfigurationStore,
        execution_store: ExecutionStore,
        invocation_store: SQLiteProviderInvocationStore,
        content_store: ArtifactContentStore,
        task_store: TaskStore,
        catalog: ProductCatalog,
        workspaces: WorkspaceManager,
        adapter_factory: AdapterFactory,
        quota_observer: QuotaObserver,
        settings: ProductRunnerSettings | None = None,
        authorizer: ActionAuthorizer | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if not isinstance(state_root, Path) or not state_root.is_absolute():
            raise RunnerRefused("state_root must be an absolute Path")
        if not state_root.is_dir():
            raise RunnerRefused("state_root must be an existing directory")
        self._project_id = project_id
        self._role_id = role_id
        self._config = configuration_store
        self._execution = execution_store
        self._invocations = invocation_store
        self._content = content_store
        self._tasks = task_store
        self._catalog = catalog
        self._workspaces = workspaces
        self._adapter_factory = adapter_factory
        self._observer = quota_observer
        self._settings = settings if settings is not None else ProductRunnerSettings()
        self._authorizer = authorizer
        self._clock = clock
        self._lock_dir = state_root / "runner-locks"
        self._lock_dir.mkdir(mode=0o700, exist_ok=True)
        self._seal_key = self._load_seal_key()

    # ---- public API ---------------------------------------------------------------------

    async def submit(
        self,
        *,
        task_id: str,
        goal: str,
        acceptance_criteria: Sequence[str],
        snapshot_id: str,
        constraints: Sequence[str] = (),
    ) -> TaskKey:
        """Create the PRODUCT Task, its workspace and its Run; repeating it finishes the rest.

        The user review plan is pinned when the Task is created. At least one acceptance
        criterion is required. The Task starts RUNNING with a Run that has no Step yet; the
        first `run` call selects an Agent through the quota gate.
        """
        criteria = tuple(acceptance_criteria)
        if not criteria or any(not isinstance(item, str) or not item.strip() for item in criteria):
            raise RunnerRefused("a product Task needs at least one non-blank acceptance criterion")
        snapshot = await self._call(self._config.get_snapshot, self._project_id, snapshot_id)
        if snapshot is None:
            raise RunnerRefused("the configuration snapshot does not exist")
        if snapshot.project.workspace_ref != self._settings.task_workspace_ref:
            raise RunnerRefused("the snapshot workspace_ref is not the Task workspace reference")
        self._role_revision(snapshot)
        key = TaskKey(project_id=self._project_id, task_id=task_id)
        scope = RunScope(project_id=self._project_id, task_id=task_id, run_id=_RUN_ID)
        with self._lock(task_id):
            head = await self._call(self._tasks.get_task, key)
            if head is None:
                now = self._now()
                try:
                    pending = TaskRecord(
                        project_id=self._project_id,
                        task_id=task_id,
                        snapshot_id=snapshot_id,
                        goal=goal,
                        constraints=tuple(constraints),
                        acceptance_criteria=criteria,
                        state="PENDING",
                        created_at=now,
                        updated_at=now,
                        runner_kind="PRODUCT",
                    )
                except (ValidationError, ValueError) as error:
                    raise RunnerRefused("the Task inputs are not valid") from error
                pin = UserReviewPlan(
                    task_input_sha256=product_task_input_sha256(pending)
                ).plan_sha256
                request = TaskWriteRequest(
                    write_id=self._digest_id("ts", {"key": key.model_dump(mode="json")}),
                    task=pending,
                    evaluation_plan_sha256=pin,
                    reason="Product Task submitted.",
                )
                head = await self._write_task(request)
            else:
                self._require_same_submission(head, goal, tuple(constraints), criteria, snapshot_id)
            await self._call(self._workspaces.create, task_id)
            if await self._call(self._execution.get_run_bundle, scope) is None:
                bundle = initial_bundle(snapshot, head.task, scope, self._now())
                await self._write_bundle(scope, None, bundle)
            if head.task.state == "PENDING":
                await self._set_task_state(head, "RUNNING", "Product Task started.", scope=scope)
        return key

    async def run(
        self, key: TaskKey, *, cancellation: asyncio.Event | None = None
    ) -> RunnerOutcome:
        """Advance the Task until the review, a terminal state, a quota wait or recovery.

        Safe to repeat: after WAITING_FOR_QUOTA it is also the resume call. A stored review
        decision never dispatches (Steps and Attempts are never added after it).
        """
        with self._lock(key.task_id):
            return await self._run_locked(key, cancellation)

    async def record_review(
        self,
        key: TaskKey,
        *,
        decision: Literal["APPROVED", "REJECTED"],
        actor_id: str,
    ) -> RunnerOutcome:
        """Store the user's review, publish its report, end the Run and close the Task.

        The branch head is read from the workspace here and nowhere else (a later commit
        invalidates a pending review). Repeating the call after a failure finishes the rest.
        """
        with self._lock(key.task_id):
            head = await self._head(key)
            if head.review is None:
                if head.task.state != "WAITING_FOR_APPROVAL" or not head.task.result_artifact_refs:
                    raise RunnerRefused("the Task is not waiting for a review decision")
                inspection = await self._call(self._workspaces.inspect, key.task_id)
                await self._call(
                    functools.partial(
                        record_user_review,
                        key,
                        decision=decision,
                        actor_id=actor_id,
                        decided_at=self._now(),
                        result_artifact=head.task.result_artifact_refs[-1],
                        current_head_commit_id=inspection.head_commit,
                        task_store=self._tasks,
                        execution_store=self._execution,
                        content_store=self._content,
                    )
                )
            elif head.review.decision != decision:
                raise RunnerRefused("a different review decision is already stored")
            return await self._finish_review(key)

    async def reconcile_attempt(
        self,
        key: TaskKey,
        attempt_id: str,
        *,
        actor_kind: Literal["RUNNER", "USER"],
        actor_id: str,
        reason: str,
        confining_rules: Sequence[ConfiningRule] = (),
    ) -> ProductProjection:
        """Record the decision that resolves an UNKNOWN Attempt (it stays RECOVERING).

        The workspace is checkpointed first and its head is pinned in the record. Confining
        rule ids must be declared (as permission ids) by the Attempt's Agent or Role in the
        Run's pinned snapshot; until Developer rules exist (M2-02) callers pass none, so every
        unknown-outcome ALLOW needs a user decision. Resuming the Task is not done here.
        """
        with self._lock(key.task_id):
            head = await self._head(key)
            if head.current_run is None:
                raise RunnerRefused("the Task has no Run")
            stored = await self._bundle(head.current_run)
            bundle = stored.bundle
            attempt = next((a for a in bundle.attempts if a.attempt_id == attempt_id), None)
            if attempt is None:
                raise RunnerRefused("the Run has no such Attempt")
            self._require_declared_rules(bundle, attempt, tuple(confining_rules))
            if attempt.outcome not in {"UNKNOWN", *_KNOWN_OUTCOMES}:
                await self._project(head.current_run, attempt_id, StepDecision(kind="CONTINUE"))
            commit = await self._checkpoint_head(
                key.task_id, f"Checkpoint after crash {attempt_id}"
            )
            try:
                record = AttemptReconciliation(
                    actor_kind=actor_kind,
                    actor_id=actor_id,
                    decided_at=max(self._now(), attempt.updated_at),
                    reason=reason,
                    workspace_commit_id=commit,
                    confining_rules=tuple(confining_rules),
                )
            except (ValidationError, ValueError) as error:
                raise RunnerRefused("the reconciliation record is not valid") from error
            return await self._call(
                functools.partial(
                    reconcile_product_attempt,
                    head.current_run,
                    attempt_id,
                    record,
                    StepDecision(kind="CONTINUE"),
                    execution_store=self._execution,
                    invocation_history=self._invocations,
                    task_store=self._tasks,
                    live_actions=self._invocations,
                )
            )

    # ---- main loop ----------------------------------------------------------------------

    async def _run_locked(self, key: TaskKey, cancellation: asyncio.Event | None) -> RunnerOutcome:
        fresh: str | None = None
        for _ in range(_MAX_TRANSITIONS_PER_CALL):
            head = await self._head(key)
            state = head.task.state
            if state in _TERMINAL:
                return RunnerOutcome(status="CLOSED", task_state=state)
            if head.review is not None:
                # The stored decision forbids dispatch: finish it, never add Steps or Attempts.
                return await self._finish_review(key)
            if state == "WAITING_FOR_APPROVAL":
                return RunnerOutcome(status="WAITING_FOR_APPROVAL", task_state=state)
            if state == "RECOVERING":
                return RunnerOutcome(status="RECOVERING", task_state=state)
            if head.current_run is None:
                raise RunnerRefused("the Task has not been submitted")
            stored = await self._bundle(head.current_run)
            step = await self._advance(key, head, stored, cancellation, fresh)
            if step.outcome is not None:
                return step.outcome
            fresh = step.fresh_failure
        raise RunnerConflict("the runner did not settle within its transition bound")

    async def _advance(
        self,
        key: TaskKey,
        head: StoredTaskRecord,
        stored: StoredExecutionBundle,
        cancellation: asyncio.Event | None,
        fresh: str | None,
    ) -> _Next:
        bundle = stored.bundle
        scope = bundle.run.scope
        if bundle.run.state in _TERMINAL:
            if bundle.run.state == "COMPLETED":
                raise RunnerConflict("a COMPLETED Run has no stored review decision")
            return _Next(outcome=await self._close(key, head))
        step = bundle.steps[-1] if bundle.steps else None
        if step is None:
            return await self._start_first_step(key, head, bundle, cancellation)
        if step.state == "COMPLETED":
            return _Next(outcome=await self._publish_result(key, head, bundle))
        if step.state in {"FAILED", "CANCELLED"}:
            return _Next(outcome=await self._end_run_and_close(key, head, bundle))
        attempts = attempts_of(bundle, step.step_id)
        open_attempts = [a for a in attempts if a.outcome not in _KNOWN_OUTCOMES]
        if open_attempts:
            return await self._resolve_inflight(key, head, bundle, open_attempts[-1])
        if not attempts:
            selection = await self._select(bundle, only_agent_id=step.agent_id)
            if isinstance(selection, NoEligibleAgent):
                return _Next(outcome=await self._wait_for_quota(head, selection.reset_hint))
            adapter = self._build_adapter(key, bundle, selection)
            return await self._start_attempt(
                key, head, bundle, step.step_id, selection, 1, cancellation, adapter
            )
        last = attempts[-1]
        if last.outcome in {"SUCCEEDED", "CANCELLED"}:
            await self._project(scope, last.attempt_id, StepDecision(kind="END"))
            return _Next()
        return await self._plan_after_failure(
            key, head, bundle, step.step_id, last, fresh == last.attempt_id, cancellation
        )

    # ---- starting work ------------------------------------------------------------------

    async def _start_first_step(
        self,
        key: TaskKey,
        head: StoredTaskRecord,
        bundle: ExecutionBundle,
        cancellation: asyncio.Event | None,
    ) -> _Next:
        selection = await self._select(bundle)
        if isinstance(selection, NoEligibleAgent):
            return _Next(outcome=await self._wait_for_quota(head, selection.reset_hint))
        return await self._open_step_and_start(key, head, bundle, selection, cancellation)

    async def _open_step_and_start(
        self,
        key: TaskKey,
        head: StoredTaskRecord,
        bundle: ExecutionBundle,
        selection: Selection,
        cancellation: asyncio.Event | None,
    ) -> _Next:
        adapter = self._build_adapter(key, bundle, selection)
        step_id = f"step.{len(bundle.steps) + 1}"
        target = with_step(
            bundle,
            step_id=step_id,
            agent_id=selection.agent.agent_id,
            description=f"Work on the Task with Agent {selection.agent.agent_id}",
            now=self._now(),
        )
        await self._write_bundle(bundle.run.scope, await self._revision(bundle.run.scope), target)
        return await self._start_attempt(
            key, head, target, step_id, selection, 1, cancellation, adapter
        )

    async def _plan_after_failure(
        self,
        key: TaskKey,
        head: StoredTaskRecord,
        bundle: ExecutionBundle,
        step_id: str,
        last: AttemptRecord,
        fresh: bool,
        cancellation: asyncio.Event | None,
    ) -> _Next:
        scope = bundle.run.scope
        step = next(item for item in bundle.steps if item.step_id == step_id)
        attempts = attempts_of(bundle, step_id)
        invocation = await self._invocation(scope, last.attempt_id)
        klass = failure_class(invocation, self._seal_key)
        limits = await self._call(self._catalog.get_limits, self._project_id)
        check = LimitCheck(
            attempts_in_step=len(attempts),
            steps=len(bundle.steps),
            model_turns=await self._model_turns(bundle),
            limits=limits,
        )
        if check.turns_exhausted:
            return await self._end_step(scope, last, limit=True)
        hints = [item for item in (reset_hint(invocation),) if item is not None]
        exclude: set[str] = {last.profile_id} if fresh and klass != "PROVIDER" else set()
        if klass == "PROVIDER":
            failures = 0
            for item in attempts:
                if (
                    item.outcome == "FAILED"
                    and failure_class(
                        await self._invocation(scope, item.attempt_id), self._seal_key
                    )
                    == "PROVIDER"
                ):
                    failures += 1
            if failures > self._settings.max_unverified_failure_retries:
                return await self._end_step(scope, last, limit=False)
            chosen = next(a for a in bundle.snapshot.agents if a.agent_id == step.agent_id)
            role_revision = self._role_revision(bundle.snapshot)

            async def permitted() -> bool:
                # Live restrictions are re-read from the catalog before the retry, as for any
                # Attempt (D8): a disabled profile or a revoked Role gets no second turn.
                return await agent_permits(self._catalog, chosen, self._role_id, role_revision)

            reading = await self._observe(last.profile_id) if await permitted() else None
            if (
                reading is not None
                and is_eligible(reading)
                and below_margin(reading, self._settings.usage_margin_percent)
                and await permitted()
            ):
                if check.step_attempts_exhausted:
                    return await self._end_step(scope, last, limit=True)
                retry = Selection(agent=chosen, reading=reading)
                return await self._start_attempt(
                    key,
                    head,
                    bundle,
                    step_id,
                    retry,
                    len(attempts) + 1,
                    cancellation,
                    self._build_adapter(key, bundle, retry),
                )
            # Not verifiably available below the margin: the failure is a quota wait.
            exclude = {last.profile_id}
            if reading is not None and reading.observation.reset_at is not None:
                hints.append(reading.observation.reset_at)
        selection = await self._select(bundle, exclude_profile_ids=exclude, hints=hints)
        if isinstance(selection, NoEligibleAgent):
            return _Next(outcome=await self._wait_for_quota(head, selection.reset_hint))
        if selection.agent.agent_id == step.agent_id:
            if check.step_attempts_exhausted:
                return await self._end_step(scope, last, limit=True)
            return await self._start_attempt(
                key,
                head,
                bundle,
                step_id,
                selection,
                len(attempts) + 1,
                cancellation,
                self._build_adapter(key, bundle, selection),
            )
        if check.steps_exhausted:
            return await self._end_step(scope, last, limit=True)
        adapter = self._build_adapter(key, bundle, selection)
        next_step_id = f"step.{len(bundle.steps) + 1}"
        decision = StepDecision(
            kind="SWITCH",
            decided_at=max(self._now(), last.finished_at or last.updated_at),
            next_step_id=next_step_id,
            next_agent_id=selection.agent.agent_id,
            next_description=f"Work on the Task with Agent {selection.agent.agent_id}",
        )
        await self._project(scope, last.attempt_id, decision)
        refreshed = (await self._bundle(scope)).bundle
        return await self._start_attempt(
            key, head, refreshed, next_step_id, selection, 1, cancellation, adapter
        )

    async def _end_step(self, scope: RunScope, last: AttemptRecord, *, limit: bool) -> _Next:
        decision = StepDecision(kind="END", end_reason="LIMIT_REACHED" if limit else None)
        await self._project(scope, last.attempt_id, decision)
        return _Next()

    async def _select(
        self,
        bundle: ExecutionBundle,
        *,
        exclude_profile_ids: Collection[str] = (),
        only_agent_id: str | None = None,
        hints: Sequence[datetime] = (),
    ) -> Selection | NoEligibleAgent:
        role_revision = self._role_revision(bundle.snapshot)
        return await select_agent(
            self._catalog,
            bundle.snapshot,
            self._observer,
            role_id=self._role_id,
            role_revision=role_revision,
            exclude_profile_ids=tuple(exclude_profile_ids),
            only_agent_id=only_agent_id,
            hints=tuple(hints),
        )

    async def _observe(self, profile_id: str) -> QuotaReading | None:
        try:
            reading = await self._observer(profile_id)
        except Exception as error:  # fail closed
            logger.warning("quota observation failed (%s)", type(error).__name__)
            return None
        return reading if isinstance(reading, QuotaReading) else None

    async def _wait_for_quota(self, head: StoredTaskRecord, hint: datetime | None) -> RunnerOutcome:
        reason = (
            "No eligible Agent; earliest reset hint " + hint.isoformat()
            if hint is not None
            else "No eligible Agent; no reset hint"
        )
        if head.task.state != "WAITING_FOR_QUOTA":
            await self._set_task_state(head, "WAITING_FOR_QUOTA", reason)
        return RunnerOutcome(
            status="WAITING_FOR_QUOTA",
            task_state="WAITING_FOR_QUOTA",
            reset_hint=hint,
            detail=reason,
        )

    # ---- one Attempt --------------------------------------------------------------------

    def _build_adapter(
        self, key: TaskKey, bundle: ExecutionBundle, selection: Selection
    ) -> ProviderAdapter:
        """One adapter instance per Attempt, guarded before any record exists.

        A refusal (a TEST_ONLY snapshot with a non-fake adapter, a provider mismatch) leaves no
        Step or Attempt behind: callers build the adapter right after the selection.
        """
        snapshot = bundle.snapshot
        agent = selection.agent
        profile = next(item for item in snapshot.profiles if item.profile_id == agent.profile_id)
        adapter = self._adapter_factory(
            AdapterContext(
                task_key=key,
                agent=agent,
                profile=profile,
                workspace_resolver=self._resolver(key.task_id),
            )
        )
        if not isinstance(adapter, FakeProviderAdapter):
            require_product_snapshot(self._catalog, snapshot)
        if adapter.capabilities.provider.provider_id != agent.provider_id:
            raise RunnerRefused("the adapter provider does not match the selected Agent")
        return adapter

    async def _start_attempt(
        self,
        key: TaskKey,
        head: StoredTaskRecord,
        bundle: ExecutionBundle,
        step_id: str,
        selection: Selection,
        number: int,
        cancellation: asyncio.Event | None,
        adapter: ProviderAdapter,
    ) -> _Next:
        scope = bundle.run.scope
        snapshot = bundle.snapshot
        agent = selection.agent
        provider = adapter.capabilities.provider
        if head.task.state == "WAITING_FOR_QUOTA":
            await self._set_task_state(head, "RUNNING", "An Agent is eligible again.")

        step_ordinal = next(i for i, s in enumerate(bundle.steps, 1) if s.step_id == step_id)
        attempt_id = f"attempt.{step_ordinal}.{number}"
        request_id = f"request.{step_ordinal}.{number}"
        target = with_attempt(
            bundle, step_id=step_id, attempt_id=attempt_id, number=number, now=self._now()
        )
        await self._write_bundle(scope, await self._revision(scope), target)
        attempt = next(item for item in target.attempts if item.attempt_id == attempt_id)

        continuation = await self._continuation(key, bundle, step_ordinal, number)
        request = ProviderExecutionRequest(
            request_id=request_id,
            snapshot_id=snapshot.snapshot_id,
            scope=scope,
            step_id=step_id,
            attempt_id=attempt_id,
            agent_id=agent.agent_id,
            profile_id=agent.profile_id,
            provider=provider,
            instructions=build_instructions(
                snapshot,
                target.task,
                agent_id=agent.agent_id,
                continuation=continuation,
            ),
            workspace_ref=snapshot.project.workspace_ref,
            timeout_seconds=self._settings.attempt_timeout_seconds,
            required_capability_ids=self._settings.required_capability_ids,
        )
        plan = ProviderInvocationPlan(request=request, live_actions="PROVIDER_REQUESTED")
        await self._call(self._invocations.register_invocation, plan)
        await self._call(self._invocations.mark_dispatched, plan.key)
        keywords: dict[str, Any] = {
            "cancellation": cancellation,
            "authorizer": self._authorizer,
            "actions": plan.actions,
        }
        if "action_journal" in inspect.signature(adapter.execute).parameters:
            keywords["action_journal"] = InvocationActionJournal(self._invocations, plan.key)
        try:
            response = await adapter.execute(request, snapshot, attempt, **keywords)
        except self._settings.non_provider_errors as error:
            response = not_started_response(
                request,
                now=self._now(),
                contained=containment_proven(error),
                code=str(getattr(error, "code", "NON_PROVIDER_FAILURE")),
                seal_key=self._seal_key,
            )
        except Exception as error:
            # The invocation stays DISPATCHED without a receipt: ambiguous, never retried here.
            logger.warning("adapter raised %s after dispatch", type(error).__name__)
            return _Next()
        await self._call(self._invocations.record_response, plan.key, response)
        return await self._finish_attempt(key, head, scope, attempt_id)

    async def _finish_attempt(
        self, key: TaskKey, head: StoredTaskRecord, scope: RunScope, attempt_id: str
    ) -> _Next:
        """After a retained receipt: live Actions into the Run, workspace checkpoint, projection."""
        invocation = await self._invocation(scope, attempt_id)
        if invocation is None or invocation.receipt is None:
            raise RunnerConflict("the Attempt has no retained receipt to finish")
        await self._sync_live_actions(scope, attempt_id, invocation)
        await self._checkpoint(key.task_id, f"Checkpoint after {attempt_id}")
        if not receipt_is_settled(invocation):
            projection = await self._project(scope, attempt_id, StepDecision(kind="CONTINUE"))
            return _Next(
                outcome=RunnerOutcome(
                    status="RECOVERING",
                    task_state=projection.task_state or "RECOVERING",
                    detail="the Attempt outcome is unknown",
                )
            )
        result = invocation.receipt.response.exchange.result
        assert result is not None
        if result.outcome == "FAILED":
            await self._project(scope, attempt_id, StepDecision(kind="CONTINUE"))
            return _Next(fresh_failure=attempt_id)
        await self._project(scope, attempt_id, StepDecision(kind="END"))
        return _Next()

    async def _resolve_inflight(
        self, key: TaskKey, head: StoredTaskRecord, bundle: ExecutionBundle, attempt: AttemptRecord
    ) -> _Next:
        scope = bundle.run.scope
        invocation = await self._invocation(scope, attempt.attempt_id)
        if invocation is None or invocation.phase == "PLANNED":
            return _Next(
                outcome=RunnerOutcome(
                    status="RECOVERY_REQUIRED",
                    task_state=head.task.state,
                    detail="an Attempt was created but never dispatched (restart recovery, d3b)",
                )
            )
        if invocation.phase == "DISPATCHED":
            projection = await self._project(
                scope, attempt.attempt_id, StepDecision(kind="CONTINUE")
            )
            return _Next(
                outcome=RunnerOutcome(
                    status="RECOVERING",
                    task_state=projection.task_state or "RECOVERING",
                    detail="a dispatched Attempt has no retained response",
                )
            )
        return await self._finish_attempt(key, head, scope, attempt.attempt_id)

    async def _sync_live_actions(
        self, scope: RunScope, attempt_id: str, invocation: ProviderInvocationRecord
    ) -> None:
        """Copy journaled live intents missing from the Run (the journal wins)."""
        if invocation.plan.live_actions == "NONE":
            return
        entries = await self._call(
            self._invocations.get_live_actions_for_attempt, scope, attempt_id
        )
        created: dict[str, datetime] = {}
        assert invocation.receipt is not None
        for record in invocation.receipt.response.actions:
            created[record.intent.action_id] = record.created_at
        intents = tuple(
            (entry.intent, created.get(entry.intent.action_id, entry.recorded_at))
            for entry in entries
            if entry.kind == "INTENT"
        )
        stored = await self._bundle(scope)
        target = with_live_actions(stored.bundle, attempt_id, intents)
        if target != stored.bundle:
            await self._write_bundle(scope, stored.storage_revision, target)

    async def _continuation(
        self, key: TaskKey, bundle: ExecutionBundle, step_ordinal: int, number: int
    ) -> str:
        """Workspace state and the previous final message for a later Attempt or Step (D9)."""
        if step_ordinal == 1 and number == 1:
            return ""
        try:
            inspection = await self._call(self._workspaces.inspect, key.task_id)
        except WorkspaceError:
            return ""
        lines = ["Continuation of earlier work on this Task."]
        if inspection.commits.strip():
            lines.append("Commits on the Task branch:\n" + inspection.commits.strip())
        if inspection.diff_stat.strip():
            lines.append("Diff stat against the base:\n" + inspection.diff_stat.strip())
        previous = bundle.attempts[-1].attempt_id if bundle.attempts else None
        if previous is not None:
            message = final_message(await self._invocation(bundle.run.scope, previous)).strip()
            if message:
                lines.append("Final message of the previous Attempt:\n" + message[:4096])
        return "\n\n".join(lines)

    # ---- result and review --------------------------------------------------------------

    async def _publish_result(
        self, key: TaskKey, head: StoredTaskRecord, bundle: ExecutionBundle
    ) -> RunnerOutcome:
        if not head.task.result_artifact_refs:
            scope = bundle.run.scope
            inspection = await self._call(self._workspaces.inspect, key.task_id)
            last_attempt = bundle.attempts[-1]
            message = final_message(await self._invocation(scope, last_attempt.attempt_id))
            try:
                report = ProductChangeReport(
                    project_id=key.project_id,
                    task_id=key.task_id,
                    branch_name=inspection.branch,
                    base_commit_id=inspection.base_commit,
                    head_commit_id=inspection.head_commit,
                    diff_stat=inspection.diff_stat,
                    final_message=message,
                )
                content = encode_change_report(report)
            except (ValidationError, ValueError) as error:
                raise RunnerConflict("the change report cannot be formed") from error
            digest = hashlib.sha256(content).hexdigest()
            record = ArtifactRecord(
                artifact_id=_RESULT_ARTIFACT_ID,
                scope=scope,
                locator=artifact_locator(digest),
                content_sha256=digest,
                byte_count=len(content),
                media_type=_JSON_MEDIA_TYPE,
                created_at=max(self._now(), bundle.run.created_at),
            )
            await self._call(
                functools.partial(
                    publish_result_artifact,
                    record,
                    content,
                    task_key=key,
                    task_store=self._tasks,
                    execution_store=self._execution,
                    content_store=self._content,
                    invocation_history=self._invocations,
                    clock=self._clock,
                )
            )
            head = await self._head(key)
        if head.task.state != "WAITING_FOR_APPROVAL":
            await self._set_task_state(
                head, "WAITING_FOR_APPROVAL", "Result published; awaiting the user's review."
            )
        return RunnerOutcome(status="WAITING_FOR_APPROVAL", task_state="WAITING_FOR_APPROVAL")

    async def _finish_review(self, key: TaskKey) -> RunnerOutcome:
        """From a stored decision: back to RUNNING, report, Run end, closure. Never dispatches."""
        head = await self._head(key)
        review = head.review
        if review is None or head.current_run is None:
            raise RunnerConflict("no stored review decision to finish")
        scope = head.current_run
        if head.task.state in _TERMINAL:
            return RunnerOutcome(status="CLOSED", task_state=head.task.state)
        if head.task.state in {"WAITING_FOR_APPROVAL", "WAITING_FOR_QUOTA"}:
            await self._set_task_state(head, "RUNNING", "Review decision stored; closing.")
            head = await self._head(key)
        declared = {item.artifact_id for item in head.task.validation_artifact_refs}
        if _REVIEW_ARTIFACT_ID not in declared:
            digest = product_task_input_sha256(head.task)
            report = UserReviewReport(
                project_id=key.project_id,
                task_id=key.task_id,
                snapshot_id=head.task.snapshot_id,
                task_input_sha256=digest,
                plan=UserReviewPlan(task_input_sha256=digest),
                decision=review.decision,
                actor_id=review.actor_id,
                decided_at=review.decided_at,
                result_artifact=review.result_artifact,
                result_artifact_sha256=review.result_artifact_sha256,
                head_commit_id=review.head_commit_id,
            )
            await self._call(
                functools.partial(
                    publish_review_report,
                    report,
                    artifact_id=_REVIEW_ARTIFACT_ID,
                    created_at=max(self._now(), review.decided_at),
                    task_key=key,
                    task_store=self._tasks,
                    execution_store=self._execution,
                    content_store=self._content,
                    invocation_history=self._invocations,
                    clock=self._clock,
                )
            )
        await self._call(
            functools.partial(
                end_product_run,
                scope,
                RunDecision(state="COMPLETED", decided_at=self._now()),
                execution_store=self._execution,
                task_store=self._tasks,
            )
        )
        return await self._close(key, await self._head(key))

    # ---- ending ------------------------------------------------------------------------

    async def _end_run_and_close(
        self, key: TaskKey, head: StoredTaskRecord, bundle: ExecutionBundle
    ) -> RunnerOutcome:
        step = bundle.steps[-1]
        state: Literal["FAILED", "CANCELLED"] = "FAILED" if step.state == "FAILED" else "CANCELLED"
        if head.task.state == "WAITING_FOR_QUOTA":
            await self._set_task_state(head, "RUNNING", "Closing a Run that cannot continue.")
        decision = RunDecision(
            state=state,
            decided_at=self._now(),
            end_reason="LIMIT_REACHED" if step.end_reason == "LIMIT_REACHED" else None,
        )
        await self._call(
            functools.partial(
                end_product_run,
                bundle.run.scope,
                decision,
                execution_store=self._execution,
                task_store=self._tasks,
            )
        )
        return await self._close(key, await self._head(key))

    async def _close(self, key: TaskKey, head: StoredTaskRecord) -> RunnerOutcome:
        if head.task.state == "WAITING_FOR_QUOTA":
            await self._set_task_state(head, "RUNNING", "Closing.")
        closure = await self._call(
            functools.partial(
                close_task_for_runner_kind,
                key,
                task_store=self._tasks,
                execution_store=self._execution,
                invocation_history=self._invocations,
                content_store=self._content,
            )
        )
        return RunnerOutcome(status="CLOSED", task_state=closure.task_state, closure=closure)

    # ---- store helpers ------------------------------------------------------------------

    async def _project(
        self, scope: RunScope, attempt_id: str, decision: StepDecision
    ) -> ProductProjection:
        return await self._call(
            functools.partial(
                project_product_attempt,
                scope,
                attempt_id,
                decision,
                execution_store=self._execution,
                invocation_history=self._invocations,
                task_store=self._tasks,
                live_actions=self._invocations,
            )
        )

    async def _checkpoint(self, task_id: str, message: str) -> str:
        try:
            return await self._call(self._workspaces.checkpoint, task_id, message)
        except WorkspaceError as error:
            raise RunnerBlocked("the workspace checkpoint failed; a decision is needed") from error

    async def _checkpoint_head(self, task_id: str, message: str) -> str:
        await self._checkpoint(task_id, message)
        inspection = await self._call(self._workspaces.inspect, task_id)
        return str(inspection.head_commit)

    async def _model_turns(self, bundle: ExecutionBundle) -> int:
        turns = 0
        for attempt in bundle.attempts:
            invocation = await self._invocation(bundle.run.scope, attempt.attempt_id)
            if not is_not_started(invocation, self._seal_key):
                turns += 1
        return turns

    async def _invocation(
        self, scope: RunScope, attempt_id: str
    ) -> ProviderInvocationRecord | None:
        return await self._call(self._invocations.get_invocation_for_attempt, scope, attempt_id)

    async def _head(self, key: TaskKey) -> StoredTaskRecord:
        if key.project_id != self._project_id:
            raise RunnerRefused("the Task belongs to another Project")
        head = await self._call(self._tasks.get_task, key)
        if head is None:
            raise RunnerRefused("the Task does not exist")
        if head.task.runner_kind != "PRODUCT":
            # The fixture projection and closure are never applied to this runner's Tasks, and
            # this runner never touches a fixture Task.
            raise RunnerRefused("the Task is not a PRODUCT Task")
        return head

    async def _bundle(self, scope: RunScope) -> StoredExecutionBundle:
        stored = await self._call(self._execution.get_run_bundle, scope)
        if stored is None:
            raise RunnerConflict("the Run has no execution bundle")
        return stored

    async def _revision(self, scope: RunScope) -> int:
        return (await self._bundle(scope)).storage_revision

    async def _write_bundle(
        self, scope: RunScope, expected: int | None, target: ExecutionBundle
    ) -> None:
        request = write_request(scope, expected, target)
        try:
            receipt = await self._call(self._execution.write_run_bundle, request)
        except ExecutionStoreConflict as error:
            raise RunnerConflict("the Run bundle write was rejected") from error
        validate_execution_write_receipt(request, receipt)

    async def _write_task(self, request: TaskWriteRequest) -> StoredTaskRecord:
        try:
            receipt = await self._call(self._tasks.write_task, request)
        except (TaskStoreConflict, TaskReferenceError) as error:
            raise RunnerConflict("the Task write was rejected") from error
        validate_task_write_receipt(request, receipt)
        return receipt.stored

    async def _set_task_state(
        self,
        head: StoredTaskRecord,
        state: Literal["RUNNING", "WAITING_FOR_QUOTA", "WAITING_FOR_APPROVAL"],
        reason: str,
        *,
        scope: RunScope | None = None,
    ) -> StoredTaskRecord:
        if head.task.state == state:
            return head
        data = head.task.model_dump(mode="python")
        data.update(state=state, updated_at=max(head.task.updated_at, self._now()))
        task = TaskRecord.model_validate(data)
        current_run = head.current_run if scope is None else scope
        request = TaskWriteRequest(
            write_id=self._digest_id(
                "tt",
                {
                    "key": head.key.model_dump(mode="json"),
                    "state": state,
                    "reason": reason,
                    "expected_revision": head.storage_revision,
                },
            ),
            task=task,
            current_run=current_run,
            evaluation_plan_sha256=head.evaluation_plan_sha256,
            reason=reason,
            expected_revision=head.storage_revision,
            review=head.review,
        )
        return await self._write_task(request)

    def _require_same_submission(
        self,
        head: StoredTaskRecord,
        goal: str,
        constraints: tuple[str, ...],
        criteria: tuple[str, ...],
        snapshot_id: str,
    ) -> None:
        task = head.task
        if (
            task.runner_kind != "PRODUCT"
            or task.goal != goal
            or task.constraints != constraints
            or task.acceptance_criteria != criteria
            or task.snapshot_id != snapshot_id
        ):
            raise RunnerRefused("the Task id exists with different inputs")

    def _role_revision(self, snapshot: ConfigurationSnapshot) -> int:
        role = next((item for item in snapshot.roles if item.role_id == self._role_id), None)
        if role is None or not any(
            item.role_id == role.role_id and item.role_revision == role.revision
            for item in snapshot.agents
        ):
            raise RunnerRefused("the snapshot pins no Agent of the runner Role")
        return role.revision

    def _require_declared_rules(
        self, bundle: ExecutionBundle, attempt: AttemptRecord, rules: tuple[ConfiningRule, ...]
    ) -> None:
        agent = next(item for item in bundle.snapshot.agents if item.agent_id == attempt.agent_id)
        role = next(item for item in bundle.snapshot.roles if item.role_id == agent.role_id)
        declared = {*agent.permission_ids, *role.permission_ids}
        if any(rule.rule_id not in declared for rule in rules):
            raise RunnerRefused("a confining rule is not declared in the Run's pinned snapshot")

    def _resolver(self, task_id: str) -> Callable[[str], Path]:
        reference = self._settings.task_workspace_ref

        def resolve(value: str) -> Path:
            if value != reference:
                raise RunnerRefused("unknown workspace reference")
            return self._workspaces.resolve(workspace_ref(task_id))

        return resolve

    def _load_seal_key(self) -> bytes:
        """Runner-private key (0600, in the state root) sealing the "not started" results."""
        path = self._lock_dir / "seal.key"
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_CLOEXEC", 0)
        try:
            descriptor = os.open(path, flags | getattr(os, "O_NOFOLLOW", 0), 0o600)
        except FileExistsError:
            pass
        except OSError as error:
            raise RunnerRefused("could not create the runner seal key") from error
        else:
            try:
                os.write(descriptor, os.urandom(32))
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        try:
            read = os.open(
                path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
            )
            try:
                key = os.read(read, 64)
            finally:
                os.close(read)
        except OSError as error:
            raise RunnerRefused("could not read the runner seal key") from error
        if len(key) != 32:
            raise RunnerRefused("the runner seal key is damaged")
        return key

    # ---- plumbing -----------------------------------------------------------------------

    async def _call(self, function: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
        return await asyncio.to_thread(functools.partial(function, *args, **kwargs))

    def _now(self) -> datetime:
        value = self._clock() if self._clock is not None else datetime.now(UTC)
        if not isinstance(value, datetime) or value.utcoffset() is None:
            raise ValueError("clock must return an aware datetime")
        return value

    @staticmethod
    def _digest_id(prefix: str, payload: dict[str, Any]) -> str:
        encoded = json.dumps(
            {"encoding": _ENCODING, **payload},
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
            allow_nan=False,
        ).encode("ascii")
        digest = base64.b32encode(hashlib.sha256(encoded).digest()).decode("ascii")
        return f"{prefix}.{digest.rstrip('=').lower()}"

    @contextlib.contextmanager
    def _lock(self, task_id: str) -> Iterator[None]:
        """Non-blocking kernel lock: the single writer of one Task's runner state."""
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(self._lock_dir / f"{task_id}.lock", flags, 0o600)
        except OSError as error:
            raise RunnerRefused("could not open the Task runner lock") from error
        try:
            os.set_inheritable(descriptor, False)
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise RunnerRefused("the Task runner lock is not a regular file")
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise RunnerBusy("another runner call owns this Task") from error
            yield
        finally:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
            finally:
                os.close(descriptor)


__all__ = ["ProductRunner"]
