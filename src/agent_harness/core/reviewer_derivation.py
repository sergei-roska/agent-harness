"""Pure state derivation of the Reviewer/Tester workflow from stored facts (M2-W2).

`derive_workflow` rebuilds the slice 1 `WorkflowState` only from the loaded Task journal head, the
Run bundle (Steps, Attempts, ArtifactRecords and the pinned snapshot), invocation records and
verified artifact bytes. A graph checkpoint is never an input. Every contradiction between those
facts raises `WorkflowRecovering`; the runner maps it to a RECOVERING Task. The author of a result
or a verdict is the pinned Agent Role of the stored Step, never a self-declared field.

Segments: the Steps of a Run alternate between a Developer side and a Reviewer side. A segment is
the maximal run of same-side Steps (a same-Role quota SWITCH keeps a segment together). Round
`k + 1` is the pair of Developer segment `2k` and Reviewer segment `2k + 1`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Final, Literal

from pydantic import ValidationError

from agent_harness.contracts import (
    AgentDefinition,
    ArtifactRecord,
    ArtifactReference,
    AttemptRecord,
    ConfigurationSnapshot,
    ExecutionBundle,
    RunScope,
    StepRecord,
)
from agent_harness.contracts.common import ContractModel
from agent_harness.contracts.evaluation import decode_change_report, product_task_input_sha256
from agent_harness.contracts.reviewer_artifacts import (
    HandoffDocument,
    ResultBinding,
    ReviewerDiagnosticDocument,
    ReviewerReportDocument,
    ReviewRequestDocument,
    decode_document,
    diagnostic_artifact_id,
    encode_document,
    handoff_artifact_id,
    is_workflow_artifact_id,
    parse_reviewer_output,
    report_artifact_id,
    request_artifact_id,
    result_artifact_id,
)
from agent_harness.contracts.reviewer_workflow import (
    MAX_REVIEW_ROUNDS,
    DeveloperResultFact,
    InvalidReportFact,
    ResultRef,
    ReviewRequestFact,
    ReviewVerdictFact,
    ReworkHandoffFact,
    StepEvidence,
    WorkflowFact,
)
from agent_harness.core.product_runner_select import candidate_agents
from agent_harness.core.reviewer_workflow import WorkflowError, WorkflowState, apply_fact
from agent_harness.roles.reviewer_tester import REVIEWER_TESTER_ROLE_ID
from agent_harness.state import StoredTaskRecord
from agent_harness.state.invocations import ProviderInvocationRecord
from agent_harness.state.tasks import receipt_is_settled

Side = Literal["DEVELOPER", "REVIEWER"]
NextAction = Literal[
    "DECLARE_ARTIFACTS",
    "PUBLISH_RESULT",
    "PUBLISH_REQUEST",
    "HANDOFF_TO_REVIEWER",
    "PROCESS_REVIEW",
    "HANDOFF_TO_DEVELOPER",
    "ENTER_USER_REVIEW",
    "AWAIT_STEP",
]

_KNOWN_OUTCOMES: Final = frozenset({"SUCCEEDED", "FAILED", "CANCELLED"})
_EXCERPT_CHARS: Final = 1500


class WorkflowRecovering(Exception):
    """Stored facts contradict each other or the contract; the Task must stay RECOVERING."""


@dataclass(frozen=True)
class Segment:
    side: Side
    steps: tuple[StepRecord, ...]

    @property
    def first(self) -> StepRecord:
        return self.steps[0]

    @property
    def last(self) -> StepRecord:
        return self.steps[-1]


@dataclass(frozen=True)
class DerivationInputs:
    task: StoredTaskRecord
    bundle: ExecutionBundle
    read_artifact: Callable[[ArtifactReference], bytes]
    invocation_for: Callable[[str], ProviderInvocationRecord | None]


@dataclass(frozen=True)
class Derivation:
    state: WorkflowState
    next_action: NextAction
    reviewer_agent: AgentDefinition
    developer_agent: AgentDefinition
    task_input_sha256: str
    segments: tuple[Segment, ...]
    result_index: int
    round_number: int
    undeclared: tuple[ArtifactReference, ...]


def reviewer_workflow_enabled(snapshot: ConfigurationSnapshot) -> bool:
    """A Task runs the workflow only when its pinned snapshot holds a Reviewer/Tester Agent."""
    return any(item.role_id == REVIEWER_TESTER_ROLE_ID for item in snapshot.agents)


# ---- expected document builders (shared by the runner and the derivation) ----------------


def result_binding(result: ResultRef) -> ResultBinding:
    return ResultBinding(
        artifact_id=result.artifact.artifact_id,
        sha256=result.sha256,
        head_commit=result.head_commit,
    )


def build_review_request(
    scope: RunScope,
    round_number: int,
    task_input_sha256: str,
    result: ResultRef,
    reviewer: AgentDefinition,
) -> ReviewRequestDocument:
    return ReviewRequestDocument(
        project_id=scope.project_id,
        task_id=scope.task_id,
        run_id=scope.run_id,
        round_number=round_number,
        task_input_sha256=task_input_sha256,
        result=result_binding(result),
        reviewer_role_id=reviewer.role_id,
        reviewer_role_revision=reviewer.role_revision,
        reviewer_agent_id=reviewer.agent_id,
        reviewer_agent_revision=reviewer.revision,
    )


def build_handoff(
    scope: RunScope,
    *,
    direction: Literal["TO_REVIEWER", "TO_DEVELOPER"],
    round_number: int,
    source_step_id: str,
    source_attempt_id: str,
    target: AgentDefinition,
    target_step_id: str,
    subject_artifact_id: str,
    subject_sha256: str,
    result: ResultRef,
) -> HandoffDocument:
    return HandoffDocument(
        project_id=scope.project_id,
        task_id=scope.task_id,
        run_id=scope.run_id,
        round_number=round_number,
        direction=direction,
        disposition="REVIEW" if direction == "TO_REVIEWER" else "REJECT",
        source_step_id=source_step_id,
        source_attempt_id=source_attempt_id,
        target_agent_id=target.agent_id,
        target_agent_revision=target.revision,
        target_step_id=target_step_id,
        subject_artifact_id=subject_artifact_id,
        subject_sha256=subject_sha256,
        result=result_binding(result),
    )


def evaluate_reviewer_output(
    *,
    request: ReviewRequestDocument,
    request_sha256: str,
    step_id: str,
    attempt_id: str,
    message: str,
) -> ReviewerReportDocument | ReviewerDiagnosticDocument:
    """Validate the Reviewer's final message: a bound report, or a diagnostic (never a verdict)."""
    request_id = request_artifact_id(request.round_number)

    def diagnostic(
        reason: Literal["MALFORMED", "MISMATCH"], detail: str
    ) -> ReviewerDiagnosticDocument:
        excerpt = message.encode("ascii", "backslashreplace").decode("ascii")[:_EXCERPT_CHARS]
        return ReviewerDiagnosticDocument(
            project_id=request.project_id,
            task_id=request.task_id,
            run_id=request.run_id,
            round_number=request.round_number,
            request_artifact_id=request_id,
            request_sha256=request_sha256,
            result=request.result,
            reviewer_step_id=step_id,
            reviewer_attempt_id=attempt_id,
            reason=reason,
            detail=detail,
            output_excerpt=excerpt,
        )

    try:
        output = parse_reviewer_output(message)
    except (ValueError, TypeError):
        return diagnostic("MALFORMED", "the final message is not a valid report object")
    if (
        output.round_number != request.round_number
        or output.request_sha256 != request_sha256
        or output.result_sha256 != request.result.sha256
        or output.head_commit != request.result.head_commit
    ):
        return diagnostic("MISMATCH", "the report does not bind the stored request and result")
    return ReviewerReportDocument(
        project_id=request.project_id,
        task_id=request.task_id,
        run_id=request.run_id,
        round_number=request.round_number,
        request_artifact_id=request_id,
        request_sha256=request_sha256,
        result=request.result,
        reviewer_step_id=step_id,
        reviewer_attempt_id=attempt_id,
        reviewer_role_revision=request.reviewer_role_revision,
        verdict=output.verdict,
        findings=output.findings,
        checks_reviewed=output.checks_reviewed,
        criterion_evidence=output.criterion_evidence,
        limits=output.limits,
    )


# ---- derivation -----------------------------------------------------------------------------


def final_attempt(bundle: ExecutionBundle, step: StepRecord) -> AttemptRecord | None:
    own = [item for item in bundle.attempts if item.step_id == step.step_id]
    return max(own, key=lambda item: item.attempt_number) if own else None


def _segments(bundle: ExecutionBundle) -> tuple[Segment, ...]:
    agents = {item.agent_id: item for item in bundle.snapshot.agents}
    segments: list[Segment] = []
    for step in bundle.steps:
        agent = agents.get(step.agent_id or "")
        if agent is None:
            raise WorkflowRecovering("a Step has no pinned Agent")
        side: Side = "REVIEWER" if agent.role_id == REVIEWER_TESTER_ROLE_ID else "DEVELOPER"
        if segments and segments[-1].side == side:
            segments[-1] = Segment(side, (*segments[-1].steps, step))
        else:
            segments.append(Segment(side, (step,)))
    for segment in segments:
        if any(step.state != "FAILED" for step in segment.steps[:-1]):
            raise WorkflowRecovering("a Role segment holds a Step that is not a retired switch")
    return tuple(segments)


def _evidence(bundle: ExecutionBundle, segment: Segment) -> StepEvidence | None:
    final = final_attempt(bundle, segment.last)
    if final is None:
        return None
    own = [item for item in bundle.attempts if item.step_id in {s.step_id for s in segment.steps}]
    return StepEvidence(
        step_id=segment.last.step_id,
        attempt_id=final.attempt_id,
        step_completed=segment.last.state == "COMPLETED",
        all_attempts_terminal=all(item.outcome in _KNOWN_OUTCOMES for item in own),
    )


def _completed(
    inputs: DerivationInputs, segment: Segment
) -> tuple[StepEvidence | None, AttemptRecord | None]:
    """Evidence of a settled segment, else (None, None): COMPLETED, terminal, receipt-settled."""
    evidence = _evidence(inputs.bundle, segment)
    final = final_attempt(inputs.bundle, segment.last)
    if evidence is None or final is None or not evidence.settled_successfully:
        return None, None
    if final.outcome != "SUCCEEDED" or final.reconciliation is not None:
        raise WorkflowRecovering("a COMPLETED Step has no settled SUCCEEDED final Attempt")
    invocation = inputs.invocation_for(final.attempt_id)
    if invocation is None or not receipt_is_settled(invocation):
        raise WorkflowRecovering("a COMPLETED Step has no settled invocation receipt")
    return evidence, final


def derive_workflow(inputs: DerivationInputs) -> Derivation:
    bundle = inputs.bundle
    scope = bundle.run.scope
    snapshot = bundle.snapshot
    if not bundle.steps:
        raise WorkflowRecovering("the Run has no Step")
    segments = _segments(bundle)
    if segments[0].side != "DEVELOPER":
        raise WorkflowRecovering("the first Step is not a Developer Step")
    reviewer_role = next((r for r in snapshot.roles if r.role_id == REVIEWER_TESTER_ROLE_ID), None)
    reviewer_candidates = (
        ()
        if reviewer_role is None
        else candidate_agents(snapshot, reviewer_role.role_id, reviewer_role.revision)
    )
    if not reviewer_candidates:
        raise WorkflowRecovering("the snapshot pins no Reviewer/Tester Agent")
    agents = {item.agent_id: item for item in snapshot.agents}
    first_agent = agents[segments[0].first.agent_id or ""]
    developer_agent = candidate_agents(snapshot, first_agent.role_id, first_agent.role_revision)[0]
    reviewer_agent = reviewer_candidates[0]
    task_input = _task_input_digest(inputs)
    records = {item.artifact_id: item for item in bundle.artifacts}
    used: set[str] = set()
    state = WorkflowState.initial(scope)

    def ref(artifact_id: str) -> ArtifactReference:
        return ArtifactReference(artifact_id=artifact_id, scope=scope)

    def load(artifact_id: str) -> tuple[ArtifactRecord, bytes]:
        record = records[artifact_id]
        used.add(artifact_id)
        try:
            return record, inputs.read_artifact(ref(artifact_id))
        except Exception as error:
            raise WorkflowRecovering("a workflow artifact cannot be read and verified") from error

    def document[DocT: ContractModel](
        model: type[DocT], artifact_id: str
    ) -> tuple[ArtifactRecord, bytes, DocT]:
        record, content = load(artifact_id)
        try:
            return record, content, decode_document(model, content)
        except (ValueError, TypeError) as error:
            raise WorkflowRecovering("a workflow artifact is not a canonical document") from error

    def add(fact: WorkflowFact) -> None:
        nonlocal state
        try:
            state = apply_fact(state, fact).state
        except WorkflowError as error:
            raise WorkflowRecovering(f"stored facts are not a legal workflow: {error}") from error

    def phase() -> str:
        return state.phase

    def exactly(count: int) -> None:
        if len(segments) != count:
            raise WorkflowRecovering("the Run holds Steps the stored workflow facts do not explain")

    def finish(action: NextAction, result_index: int, round_number: int) -> Derivation:
        stray = [i for i in records if is_workflow_artifact_id(i) and i not in used]
        if stray:
            raise WorkflowRecovering("a workflow artifact is not part of the derived workflow")
        undeclared = _undeclared(inputs, bundle)
        final_action: NextAction = "DECLARE_ARTIFACTS" if undeclared else action
        if final_action == "ENTER_USER_REVIEW":
            _check_boundary(inputs, state, segments[-1])
        return Derivation(
            state=state,
            next_action=final_action,
            reviewer_agent=reviewer_agent,
            developer_agent=developer_agent,
            task_input_sha256=task_input,
            segments=segments,
            result_index=result_index,
            round_number=round_number,
            undeclared=undeclared,
        )

    for k in range(MAX_REVIEW_ROUNDS):
        round_number = k + 1
        if len(segments) <= 2 * k:
            raise WorkflowRecovering("a rework handoff has no target Step")
        dev = segments[2 * k]
        evidence, _final = _completed(inputs, dev)
        result_id = result_artifact_id(k)
        if result_id not in records:
            exactly(2 * k + 1)
            return finish("PUBLISH_RESULT" if evidence else "AWAIT_STEP", k, round_number)
        if evidence is None:
            raise WorkflowRecovering("a result artifact exists before its Step completed")
        record, content = load(result_id)
        try:
            change = decode_change_report(content)
        except (ValueError, TypeError) as error:
            raise WorkflowRecovering("a result artifact is not a change report") from error
        if (change.project_id, change.task_id) != (scope.project_id, scope.task_id):
            raise WorkflowRecovering("a result artifact belongs to another Task")
        result = ResultRef(
            artifact=ref(result_id), sha256=record.content_sha256, head_commit=change.head_commit_id
        )
        add(
            DeveloperResultFact(
                scope=scope,
                result=result,
                step=evidence,
                # The author is the Role of the stored Step's pinned Agent (segment side).
                author_role="DEVELOPER",
                origin_step_id=dev.first.step_id if k > 0 else None,
            )
        )
        if phase() == "USER_REVIEW_BOUNDARY":
            exactly(2 * k + 1)
            return finish("ENTER_USER_REVIEW", k + 1, round_number)

        request_id = request_artifact_id(round_number)
        if request_id not in records:
            exactly(2 * k + 1)
            return finish("PUBLISH_REQUEST", k + 1, round_number)
        request_record, request_content, _request_doc = document(ReviewRequestDocument, request_id)
        expected_request = build_review_request(
            scope, round_number, task_input, result, reviewer_agent
        )
        if encode_document(expected_request) != request_content:
            raise WorkflowRecovering("the review request differs from the stored facts")
        add(
            ReviewRequestFact(
                scope=scope,
                round_number=round_number,
                request_artifact=ref(request_id),
                request_sha256=request_record.content_sha256,
                task_input_sha256=task_input,
                result=result,
                reviewer_role_id=reviewer_agent.role_id,
                reviewer_role_revision=reviewer_agent.role_revision,
                reviewer_agent_id=reviewer_agent.agent_id,
                reviewer_agent_revision=reviewer_agent.revision,
            )
        )

        to_reviewer_id = handoff_artifact_id("TO_REVIEWER", round_number)
        if len(segments) <= 2 * k + 1:
            if to_reviewer_id in records:
                raise WorkflowRecovering("a handoff exists without its target Step")
            exactly(2 * k + 1)
            return finish("HANDOFF_TO_REVIEWER", k + 1, round_number)
        rev = segments[2 * k + 1]
        if to_reviewer_id not in records:
            raise WorkflowRecovering("a Reviewer Step exists without its handoff")
        _hrecord, hcontent, _hdoc = document(HandoffDocument, to_reviewer_id)
        expected_handoff = build_handoff(
            scope,
            direction="TO_REVIEWER",
            round_number=round_number,
            source_step_id=dev.last.step_id,
            source_attempt_id=evidence.attempt_id,
            target=reviewer_agent,
            target_step_id=rev.first.step_id,
            subject_artifact_id=request_id,
            subject_sha256=request_record.content_sha256,
            result=result,
        )
        if encode_document(expected_handoff) != hcontent:
            raise WorkflowRecovering("the handoff to the Reviewer differs from the stored facts")
        if rev.first.agent_id != reviewer_agent.agent_id:
            raise WorkflowRecovering("the first Reviewer Step is not the handoff target Agent")
        for step in rev.steps:
            if agents[step.agent_id or ""].role_revision != reviewer_agent.role_revision:
                raise WorkflowRecovering("a Reviewer Step pins another Role revision")

        rev_evidence, _rfinal = _completed(inputs, rev)
        report_id = report_artifact_id(round_number)
        diagnostic_id = diagnostic_artifact_id(round_number)
        has_report, has_diagnostic = report_id in records, diagnostic_id in records
        if has_report and has_diagnostic:
            raise WorkflowRecovering("a round holds both a report and a diagnostic")
        if not has_report and not has_diagnostic:
            exactly(2 * k + 2)
            return finish("PROCESS_REVIEW" if rev_evidence else "AWAIT_STEP", k + 1, round_number)
        if rev_evidence is None:
            raise WorkflowRecovering("a report exists before its Reviewer Step completed")
        binding = result_binding(result)
        if has_report:
            report_record, _rc, report = document(ReviewerReportDocument, report_id)
            if (
                report.scope != scope
                or report.round_number != round_number
                or report.request_artifact_id != request_id
                or report.request_sha256 != request_record.content_sha256
                or report.result != binding
                or report.reviewer_role_revision != reviewer_agent.role_revision
                or report.reviewer_step_id != rev_evidence.step_id
                or report.reviewer_attempt_id != rev_evidence.attempt_id
            ):
                raise WorkflowRecovering("the Reviewer report does not bind its request and Step")
            try:
                add(
                    ReviewVerdictFact(
                        scope=scope,
                        round_number=round_number,
                        verdict=report.verdict,
                        report_artifact=ref(report_id),
                        report_sha256=report_record.content_sha256,
                        request_artifact=ref(request_id),
                        request_sha256=request_record.content_sha256,
                        result=result,
                        reviewer_role_revision=reviewer_agent.role_revision,
                        actionable_finding_count=len(report.findings),
                        step=rev_evidence,
                    )
                )
            except ValidationError as error:
                raise WorkflowRecovering("the Reviewer report is not a valid verdict") from error
        else:
            diag_record, _dc, diag = document(ReviewerDiagnosticDocument, diagnostic_id)
            if (
                diag.scope != scope
                or diag.round_number != round_number
                or diag.request_artifact_id != request_id
                or diag.request_sha256 != request_record.content_sha256
                or diag.result != binding
                or diag.reviewer_step_id != rev_evidence.step_id
                or diag.reviewer_attempt_id != rev_evidence.attempt_id
            ):
                raise WorkflowRecovering("the diagnostic does not bind its request and Step")
            add(
                InvalidReportFact(
                    scope=scope,
                    round_number=round_number,
                    diagnostic_artifact=ref(diagnostic_id),
                    diagnostic_sha256=diag_record.content_sha256,
                    request_artifact=ref(request_id),
                    request_sha256=request_record.content_sha256,
                    result=result,
                    step=rev_evidence,
                )
            )
        if phase() == "USER_REVIEW_BOUNDARY":
            exactly(2 * k + 2)
            return finish("ENTER_USER_REVIEW", k + 1, round_number)

        to_developer_id = handoff_artifact_id("TO_DEVELOPER", round_number)
        if to_developer_id not in records:
            exactly(2 * k + 2)
            return finish("HANDOFF_TO_DEVELOPER", k + 1, round_number)
        if len(segments) <= 2 * k + 2:
            raise WorkflowRecovering("a rework handoff has no target Step")
        next_dev = segments[2 * k + 2]
        h2record, h2content, _h2 = document(HandoffDocument, to_developer_id)
        expected_rework = build_handoff(
            scope,
            direction="TO_DEVELOPER",
            round_number=round_number,
            source_step_id=rev_evidence.step_id,
            source_attempt_id=rev_evidence.attempt_id,
            target=developer_agent,
            target_step_id=next_dev.first.step_id,
            subject_artifact_id=report_id,
            subject_sha256=report_record.content_sha256,
            result=result,
        )
        if encode_document(expected_rework) != h2content:
            raise WorkflowRecovering("the rework handoff differs from the stored facts")
        if next_dev.first.agent_id != developer_agent.agent_id:
            raise WorkflowRecovering("the rework Step is not the handoff target Agent")
        add(
            ReworkHandoffFact(
                scope=scope,
                round_number=round_number,
                handoff_artifact=ref(to_developer_id),
                handoff_sha256=h2record.content_sha256,
                verdict_report_artifact=ref(report_id),
                verdict_report_sha256=report_record.content_sha256,
                rejected_result=result,
                source=rev_evidence,
                target_agent_id=developer_agent.agent_id,
                target_step_id=next_dev.first.step_id,
            )
        )
    raise WorkflowRecovering("the workflow exceeded its fixed round bound")


def _task_input_digest(inputs: DerivationInputs) -> str:
    return product_task_input_sha256(inputs.task.task)


def _undeclared(inputs: DerivationInputs, bundle: ExecutionBundle) -> tuple[ArtifactReference, ...]:
    task = inputs.task.task
    declared = {*task.result_artifact_refs, *task.validation_artifact_refs}
    return tuple(
        ArtifactReference(artifact_id=item.artifact_id, scope=item.scope)
        for item in bundle.artifacts
        if is_workflow_artifact_id(item.artifact_id)
        and ArtifactReference(artifact_id=item.artifact_id, scope=item.scope) not in declared
    )


def _check_boundary(inputs: DerivationInputs, state: WorkflowState, last: Segment) -> None:
    """PRODUCT closure preconditions at the user-review boundary."""
    bundle = inputs.bundle
    if last.last.state != "COMPLETED" or bundle.steps[-1].step_id != last.last.step_id:
        raise WorkflowRecovering("the last Step is not COMPLETED at the user-review boundary")
    if any(item.outcome not in _KNOWN_OUTCOMES for item in bundle.attempts):
        raise WorkflowRecovering("an Attempt is not terminal at the user-review boundary")
    final = final_attempt(bundle, last.last)
    if final is None or final.outcome != "SUCCEEDED" or final.reconciliation is not None:
        raise WorkflowRecovering("the final Attempt is not a settled SUCCEEDED Attempt")
    latest = state.latest_result
    refs = inputs.task.task.result_artifact_refs
    if latest is None or not refs or refs[-1] != latest.artifact:
        raise WorkflowRecovering("the latest Developer result is not the Task's latest result")


__all__ = [
    "Derivation",
    "DerivationInputs",
    "NextAction",
    "Segment",
    "WorkflowRecovering",
    "build_handoff",
    "build_review_request",
    "derive_workflow",
    "evaluate_reviewer_output",
    "final_attempt",
    "result_binding",
]
