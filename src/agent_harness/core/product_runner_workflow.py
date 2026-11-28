"""Role-boundary outcome of the PRODUCT runner for the Reviewer/Tester workflow (M2-W2).

A mixin of `ProductRunner`. The runner loop calls `_workflow_step` whenever the last Step of a Task
whose pinned snapshot holds a Reviewer/Tester Agent is COMPLETED. Each call derives the workflow
state from the stores (`derive_workflow`) and performs exactly one idempotent action: declare a
workflow artifact, publish a Developer result, request, report or diagnostic, write one cross-Role
handoff (with its single PENDING target Step), or enter the user-review boundary. The loop then
visits again, so a crash between two actions only repeats the last one. The Task stays RUNNING
until the internal sequence ends; WAITING_FOR_APPROVAL is entered only at the boundary, with the
PRODUCT closure preconditions checked. A task without a Reviewer/Tester Agent keeps the unchanged
single-Step path. Dispatch of the Reviewer stays behind the runner's existing gates plus an
explicit refusal while no Reviewer/Tester Agent is permitted by the catalog (Role not active).
"""

from __future__ import annotations

import functools
import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, TypeVar

from agent_harness.contracts import (
    ArtifactRecord,
    ArtifactReference,
    ConfigurationSnapshot,
    ExecutionBundle,
    RunScope,
)
from agent_harness.contracts.common import ContractModel
from agent_harness.contracts.evaluation import decode_change_report
from agent_harness.contracts.reviewer_artifacts import (
    HandoffDocument,
    ReviewerReportDocument,
    ReviewRequestDocument,
    decode_document,
    diagnostic_artifact_id,
    encode_document,
    handoff_artifact_id,
    is_workflow_artifact_id,
    report_artifact_id,
    request_artifact_id,
    result_artifact_id,
)
from agent_harness.contracts.reviewer_workflow import (
    ReviewRequestFact,
    ReviewVerdictFact,
    ReworkHandoffFact,
)
from agent_harness.core.product_runner_rules import final_message
from agent_harness.core.product_runner_select import agent_permits, candidate_agents
from agent_harness.core.product_runner_types import (
    RunnerBlocked,
    RunnerConflict,
    RunnerOutcome,
    RunnerRefused,
)
from agent_harness.core.publication import publish_result_artifact, publish_validation_artifact
from agent_harness.core.reviewer_derivation import (
    Derivation,
    DerivationInputs,
    WorkflowRecovering,
    build_handoff,
    build_review_request,
    derive_workflow,
    evaluate_reviewer_output,
    final_attempt,
    reviewer_workflow_enabled,
)
from agent_harness.core.reviewer_handoff import HandoffConflict, write_handoff
from agent_harness.core.reviewer_workflow import WorkflowError, apply_fact
from agent_harness.roles.reviewer_tester import REVIEWER_TESTER_ROLE_ID
from agent_harness.state import (
    ArtifactContentStore,
    ExecutionStore,
    SQLiteProviderInvocationStore,
    StoredExecutionBundle,
    StoredTaskRecord,
    TaskKey,
    TaskStore,
    artifact_locator,
    read_verified_artifact,
)
from agent_harness.state.product_catalog import ProductCatalog

T = TypeVar("T")
_JSON_MEDIA_TYPE = "application/json"


@dataclass(frozen=True)
class _Latest:
    request: ReviewRequestFact
    verdict: ReviewVerdictFact | None


class ReviewerWorkflowMixin:
    """Workflow methods of `ProductRunner`; see the module docstring."""

    if TYPE_CHECKING:
        _project_id: str
        _tasks: TaskStore
        _execution: ExecutionStore
        _content: ArtifactContentStore
        _invocations: SQLiteProviderInvocationStore
        _catalog: ProductCatalog
        _clock: Callable[[], datetime] | None

        async def _call(self, function: Callable[..., T], /, *args: Any, **kwargs: Any) -> T: ...
        async def _head(self, key: TaskKey) -> StoredTaskRecord: ...
        async def _bundle(self, scope: RunScope) -> StoredExecutionBundle: ...
        async def _invocation(self, scope: RunScope, attempt_id: str) -> Any: ...
        async def _model_turns(self, bundle: ExecutionBundle) -> int: ...
        async def _set_task_state(self, head: StoredTaskRecord, state: Any, reason: str) -> Any: ...
        async def _publish_change_report(
            self, key: TaskKey, bundle: ExecutionBundle, artifact_id: str
        ) -> None: ...
        def _now(self) -> datetime: ...

    @staticmethod
    def _workflow_enabled(snapshot: ConfigurationSnapshot) -> bool:
        return reviewer_workflow_enabled(snapshot)

    # ---- one visit ---------------------------------------------------------------------

    async def _workflow_step(
        self, key: TaskKey, head: StoredTaskRecord, stored: StoredExecutionBundle
    ) -> RunnerOutcome | None:
        """Derive the workflow state and do one action; None means visit again."""
        bundle = stored.bundle
        try:
            derivation = await self._derive(head, bundle)
            action = derivation.next_action
            if action == "DECLARE_ARTIFACTS":
                await self._declare(key, bundle, derivation.undeclared)
            elif action == "PUBLISH_RESULT":
                await self._publish_change_report(
                    key, bundle, result_artifact_id(derivation.result_index)
                )
            elif action == "PUBLISH_REQUEST":
                await self._publish_request(key, bundle, derivation)
            elif action == "HANDOFF_TO_REVIEWER":
                await self._handoff_to_reviewer(key, bundle, derivation)
            elif action == "PROCESS_REVIEW":
                await self._process_review(key, bundle, derivation)
            elif action == "HANDOFF_TO_DEVELOPER":
                await self._handoff_to_developer(key, bundle, derivation)
            elif action == "ENTER_USER_REVIEW":
                return await self._enter_user_review(key, head)
            else:
                raise WorkflowRecovering("a COMPLETED Step has no workflow action")
        except WorkflowRecovering as error:
            return await self._workflow_recovering(key, str(error))
        except HandoffConflict as error:
            raise RunnerConflict(str(error)) from error
        return None

    async def _workflow_prepare_dispatch(
        self, key: TaskKey, head: StoredTaskRecord, stored: StoredExecutionBundle
    ) -> RunnerOutcome | bool:
        """Before an Attempt of an empty Step: declare workflow artifacts the Task lacks.

        True means the Task head changed and the caller must reload before dispatching.
        """
        try:
            derivation = await self._derive(head, stored.bundle)
            if derivation.next_action != "DECLARE_ARTIFACTS":
                return False
            await self._declare(key, stored.bundle, derivation.undeclared)
        except WorkflowRecovering as error:
            return await self._workflow_recovering(key, str(error))
        return True

    async def _workflow_recovering(self, key: TaskKey, detail: str) -> RunnerOutcome:
        head = await self._head(key)
        if head.task.state != "RECOVERING":
            await self._set_task_state(head, "RECOVERING", "Reviewer workflow facts conflict.")
        return RunnerOutcome(status="RECOVERING", task_state="RECOVERING", detail=detail)

    async def _enter_user_review(self, key: TaskKey, head: StoredTaskRecord) -> RunnerOutcome:
        if head.task.state != "WAITING_FOR_APPROVAL":
            await self._set_task_state(
                head,
                "WAITING_FOR_APPROVAL",
                "Reviewer workflow ended; awaiting the user's review.",
            )
        return RunnerOutcome(status="WAITING_FOR_APPROVAL", task_state="WAITING_FOR_APPROVAL")

    # ---- derivation and artifact plumbing ----------------------------------------------

    async def _derive(self, head: StoredTaskRecord, bundle: ExecutionBundle) -> Derivation:
        scope = bundle.run.scope

        def read(reference: ArtifactReference) -> bytes:
            return read_verified_artifact(reference, self._execution, self._content)

        def invocation_for(attempt_id: str) -> Any:
            return self._invocations.get_invocation_for_attempt(scope, attempt_id)

        return await self._call(
            derive_workflow,
            DerivationInputs(
                task=head, bundle=bundle, read_artifact=read, invocation_for=invocation_for
            ),
        )

    async def _reconcile_workflow_artifacts_for_cancellation(
        self, key: TaskKey, head: StoredTaskRecord, stored: StoredExecutionBundle
    ) -> None:
        """Verify retained workflow facts and declare missing validation references only."""
        bundle = stored.bundle
        declared = {*head.task.result_artifact_refs, *head.task.validation_artifact_refs}
        missing = tuple(
            ArtifactReference(artifact_id=item.artifact_id, scope=item.scope)
            for item in bundle.artifacts
            if is_workflow_artifact_id(item.artifact_id)
            and ArtifactReference(artifact_id=item.artifact_id, scope=item.scope) not in declared
        )
        if not any(is_workflow_artifact_id(item.artifact_id) for item in bundle.artifacts):
            return
        derivation = await self._derive(head, bundle)
        if any(reference.artifact_id.startswith("artifact.result") for reference in missing):
            raise RunnerConflict("a Developer result is not declared by the Task")
        if set(derivation.undeclared) != set(missing):
            raise RunnerConflict("workflow artifact references changed during cancellation")
        if missing:
            await self._declare(key, bundle, missing)

    async def _declare(
        self, key: TaskKey, bundle: ExecutionBundle, references: tuple[ArtifactReference, ...]
    ) -> None:
        """Declare Run artifacts in the Task (a crash between the Run and Task writes)."""
        records = {item.artifact_id: item for item in bundle.artifacts}
        for reference in references:
            record = records[reference.artifact_id]
            content = await self._call(
                read_verified_artifact, reference, self._execution, self._content
            )
            publisher = (
                publish_result_artifact
                if reference.artifact_id.startswith("artifact.result")
                else publish_validation_artifact
            )
            await self._publish(key, publisher, record, content)

    async def _publish(
        self, key: TaskKey, publisher: Callable[..., Any], record: ArtifactRecord, content: bytes
    ) -> None:
        await self._call(
            functools.partial(
                publisher,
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

    async def _publish_document(
        self,
        key: TaskKey,
        bundle: ExecutionBundle,
        artifact_id: str,
        document: ContractModel,
        produced_by: Any,
    ) -> ArtifactRecord:
        """Publish one canonical document; its stamp comes from the producing Step, not the clock,
        so a retry rebuilds the identical record."""
        content = encode_document(document)
        digest = hashlib.sha256(content).hexdigest()
        record = ArtifactRecord(
            artifact_id=artifact_id,
            scope=bundle.run.scope,
            locator=artifact_locator(digest),
            content_sha256=digest,
            byte_count=len(content),
            media_type=_JSON_MEDIA_TYPE,
            created_at=max(bundle.run.created_at, produced_by.updated_at),
        )
        await self._publish(key, publish_validation_artifact, record, content)
        return record

    # ---- actions -----------------------------------------------------------------------

    async def _require_reviewer_active(self, bundle: ExecutionBundle) -> None:
        """Live dispatch stays refused until the owner activates the Reviewer/Tester Role."""
        role = next(
            (item for item in bundle.snapshot.roles if item.role_id == REVIEWER_TESTER_ROLE_ID),
            None,
        )
        if role is not None:
            for agent in candidate_agents(bundle.snapshot, role.role_id, role.revision):
                if await agent_permits(self._catalog, agent, role.role_id, role.revision):
                    return
        raise RunnerRefused("the Reviewer/Tester Role is not active; no Reviewer Step is created")

    async def _require_capacity(self, bundle: ExecutionBundle) -> None:
        """Check the pinned Task's effective Run limits before creating a Role Step."""
        limits = await self._effective_run_limits(bundle)
        if (
            len(bundle.steps) >= limits.max_steps_per_run
            or await self._model_turns(bundle) >= limits.max_model_turns_per_task
        ):
            raise RunnerBlocked("a Run limit prevents the next Role Step")

    async def _effective_run_limits(self, bundle: ExecutionBundle) -> Any:
        """Give pinned Reviewer/Tester Tasks the capacity for their bounded workflow."""
        limits = await self._call(self._catalog.get_limits, self._project_id)
        if not reviewer_workflow_enabled(bundle.snapshot):
            return limits
        return limits.model_copy(
            update={
                "max_steps_per_run": max(limits.max_steps_per_run, 6),
                "max_model_turns_per_task": max(limits.max_model_turns_per_task, 8),
            }
        )

    @staticmethod
    def _latest(derivation: Derivation) -> _Latest:
        requests = [f for f in derivation.state.facts if isinstance(f, ReviewRequestFact)]
        verdicts = [f for f in derivation.state.facts if isinstance(f, ReviewVerdictFact)]
        verdict = verdicts[-1] if verdicts and verdicts[-1].round_number == len(requests) else None
        return _Latest(request=requests[-1], verdict=verdict)

    async def _publish_request(
        self, key: TaskKey, bundle: ExecutionBundle, derivation: Derivation
    ) -> None:
        await self._require_reviewer_active(bundle)
        result = derivation.state.latest_result
        assert result is not None
        document = build_review_request(
            bundle.run.scope,
            derivation.round_number,
            derivation.task_input_sha256,
            result,
            derivation.reviewer_agent,
        )
        await self._publish_document(
            key,
            bundle,
            request_artifact_id(derivation.round_number),
            document,
            derivation.segments[-1].last,
        )

    async def _handoff_to_reviewer(
        self, key: TaskKey, bundle: ExecutionBundle, derivation: Derivation
    ) -> None:
        await self._require_reviewer_active(bundle)
        await self._require_capacity(bundle)
        source = derivation.segments[-1].last
        final = final_attempt(bundle, source)
        result = derivation.state.latest_result
        assert final is not None and result is not None
        request = self._latest(derivation).request
        document = build_handoff(
            bundle.run.scope,
            direction="TO_REVIEWER",
            round_number=request.round_number,
            source_step_id=source.step_id,
            source_attempt_id=final.attempt_id,
            target=derivation.reviewer_agent,
            target_step_id=f"step.{len(bundle.steps) + 1}",
            subject_artifact_id=request.request_artifact.artifact_id,
            subject_sha256=request.request_sha256,
            result=result,
        )
        await self._write_handoff(bundle, document)

    async def _handoff_to_developer(
        self, key: TaskKey, bundle: ExecutionBundle, derivation: Derivation
    ) -> None:
        await self._require_capacity(bundle)
        verdict = self._latest(derivation).verdict
        assert verdict is not None
        document = build_handoff(
            bundle.run.scope,
            direction="TO_DEVELOPER",
            round_number=verdict.round_number,
            source_step_id=verdict.step.step_id,
            source_attempt_id=verdict.step.attempt_id,
            target=derivation.developer_agent,
            target_step_id=f"step.{len(bundle.steps) + 1}",
            subject_artifact_id=verdict.report_artifact.artifact_id,
            subject_sha256=verdict.report_sha256,
            result=verdict.result,
        )
        handoff_ref = ArtifactReference(
            artifact_id=handoff_artifact_id("TO_DEVELOPER", verdict.round_number),
            scope=bundle.run.scope,
        )
        candidate = ReworkHandoffFact(
            scope=bundle.run.scope,
            round_number=verdict.round_number,
            handoff_artifact=handoff_ref,
            handoff_sha256=hashlib.sha256(encode_document(document)).hexdigest(),
            verdict_report_artifact=verdict.report_artifact,
            verdict_report_sha256=verdict.report_sha256,
            rejected_result=verdict.result,
            source=verdict.step,
            target_agent_id=derivation.developer_agent.agent_id,
            target_step_id=document.target_step_id,
        )
        try:
            apply_fact(derivation.state, candidate)  # the slice 1 legality check of the return
        except WorkflowError as error:
            raise WorkflowRecovering(f"the rework return is not legal: {error}") from error
        await self._write_handoff(bundle, document)

    async def _write_handoff(self, bundle: ExecutionBundle, document: HandoffDocument) -> None:
        await self._call(
            functools.partial(
                write_handoff,
                execution_store=self._execution,
                content_store=self._content,
                task_store=self._tasks,
                scope=bundle.run.scope,
                document=document,
                now=self._now(),
            )
        )

    async def _process_review(
        self, key: TaskKey, bundle: ExecutionBundle, derivation: Derivation
    ) -> None:
        scope = bundle.run.scope
        reviewer_step = derivation.segments[-1].last
        final = final_attempt(bundle, reviewer_step)
        assert final is not None
        request = self._latest(derivation).request
        request_doc = build_review_request(
            scope,
            request.round_number,
            derivation.task_input_sha256,
            request.result,
            derivation.reviewer_agent,
        )
        message = final_message(await self._invocation(scope, final.attempt_id))
        outcome = evaluate_reviewer_output(
            request=request_doc,
            request_sha256=request.request_sha256,
            step_id=reviewer_step.step_id,
            attempt_id=final.attempt_id,
            message=message,
        )
        artifact_id = (
            report_artifact_id(request.round_number)
            if isinstance(outcome, ReviewerReportDocument)
            else diagnostic_artifact_id(request.round_number)
        )
        await self._publish_document(key, bundle, artifact_id, outcome, reviewer_step)

    # ---- Attempt input -----------------------------------------------------------------

    async def _workflow_instruction_input(
        self, bundle: ExecutionBundle, step_agent_id: str | None
    ) -> str:
        """Role-specific input of an Attempt: the review request, or the findings to rework."""
        if not self._workflow_enabled(bundle.snapshot):
            return ""
        return await self._call(self._render_workflow_input, bundle, step_agent_id)

    def _render_workflow_input(self, bundle: ExecutionBundle, step_agent_id: str | None) -> str:
        agent = next((a for a in bundle.snapshot.agents if a.agent_id == step_agent_id), None)
        if agent is None:
            return ""
        scope = bundle.run.scope
        records = {item.artifact_id: item for item in bundle.artifacts}

        def read(model: type[Any], artifact_id: str) -> Any:
            content = read_verified_artifact(
                ArtifactReference(artifact_id=artifact_id, scope=scope),
                self._execution,
                self._content,
            )
            return decode_document(model, content), content

        def findings_of(round_number: int) -> str:
            report_id = report_artifact_id(round_number)
            if report_id not in records:
                return ""
            report, _ = read(ReviewerReportDocument, report_id)
            lines = [f"Round {round_number} {report.verdict} findings:"]
            lines.extend(
                f"- [{item.severity}] {item.criterion}: {item.reason} (evidence: {item.evidence})"
                for item in report.findings
            )
            return "\n".join(lines)

        try:
            if agent.role_id == REVIEWER_TESTER_ROLE_ID:
                rounds = [
                    n
                    for n in range(1, 4)
                    if request_artifact_id(n) in records
                    and report_artifact_id(n) not in records
                    and diagnostic_artifact_id(n) not in records
                ]
                if not rounds:
                    return ""
                number = rounds[-1]
                request, request_bytes = read(ReviewRequestDocument, request_artifact_id(number))
                change_bytes = read_verified_artifact(
                    ArtifactReference(artifact_id=request.result.artifact_id, scope=scope),
                    self._execution,
                    self._content,
                )
                change = decode_change_report(change_bytes)
                prior = (
                    "\n".join(text for n in range(1, number) if (text := findings_of(n))) or "none"
                )
                return (
                    f"Review request (canonical JSON):\n{request_bytes.decode('ascii')}\n\n"
                    f"Developer change report under review:\nBranch: {change.branch_name}\n"
                    f"Head commit: {change.head_commit_id}\nDiff stat:\n{change.diff_stat}\n"
                    f"Final message:\n{change.final_message}\n\n"
                    f"Earlier Reviewer/Tester findings:\n{prior}\n\n"
                    "Return exactly one JSON object as your final message and nothing else, "
                    "with the keys verdict (APPROVE or REJECT), round_number, findings "
                    "(list of objects with severity, criterion, evidence, reason), "
                    "checks_reviewed (list of text), criterion_evidence (list of objects with "
                    "criterion, evidence) and limits (list of text). "
                    f"Echo round_number={number}.\n"
                    "Run the Project's configured checks named in the Project instructions "
                    "yourself with harness_run_command, report their actual outcomes in "
                    "checks_reviewed, and use your command results as evidence. Do not reject "
                    "solely because the Developer's command logs are not attached."
                )
            handoffs = [n for n in (2, 1) if handoff_artifact_id("TO_DEVELOPER", n) in records]
            if not handoffs:
                return ""
            return (
                "Reviewer/Tester rework request. Address these findings and produce a new "
                "result:\n" + findings_of(handoffs[0])
            )
        except (ValueError, TypeError, OSError) as error:
            raise RunnerConflict("the workflow input artifacts cannot be read") from error


__all__ = ["ReviewerWorkflowMixin"]
