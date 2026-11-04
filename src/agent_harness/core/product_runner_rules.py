"""Pure rules of the PRODUCT runner: instructions, not-started results, failure classes, limits."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from agent_harness.contracts import (
    ActionIntent,
    AttemptRecord,
    ConfigurationSnapshot,
    ExecutionBundle,
    ProviderEventBatch,
    ProviderExecutionRequest,
    ProviderExecutionResult,
    TaskRecord,
)
from agent_harness.contracts.providers import ProviderError
from agent_harness.providers.base import ProviderAdapterResult
from agent_harness.state.invocations import LiveActionEntry, ProviderInvocationRecord
from agent_harness.state.product_catalog import ProjectRunnerLimits

FailureClass = Literal["QUOTA", "NOT_STARTED", "PROVIDER"]

_NOT_STARTED_MESSAGE = "the Harness-owned boundary failed before any provider exchange"
_ADAPTER_CLAIM_REASON = "; adapter-reported NOT_STARTED recorded as a provider failure"


def build_instructions(
    snapshot: ConfigurationSnapshot,
    task: TaskRecord,
    *,
    agent_id: str,
    continuation: str = "",
) -> str:
    """Layered instructions (global, Project, Role, overrides, Agent) plus the Task text.

    Layers are concatenated in that order, separated by blank lines; empty layers are skipped.
    The meaning of a layer beyond concatenation belongs to the Role slice. `continuation` is the
    bounded workspace state and the previous final message for later Attempts and Steps (D9).
    """
    agent = next(item for item in snapshot.agents if item.agent_id == agent_id)
    role = next(item for item in snapshot.roles if item.role_id == agent.role_id)
    project = snapshot.project
    role_override = next(
        (i.instructions for i in project.role_instruction_overrides if i.role_id == role.role_id),
        "",
    )
    agent_override = next(
        (i.instructions for i in project.agent_instruction_overrides if i.agent_id == agent_id),
        "",
    )
    layers = [
        snapshot.global_instructions.text,
        project.instructions,
        role.base_instructions,
        role_override,
        agent.instructions or "",
        agent_override,
    ]
    parts = [item.strip() for item in layers if item and item.strip()]
    lines = [f"Task: {task.goal}"]
    if task.constraints:
        lines.append("Constraints:")
        lines.extend(f"- {item}" for item in task.constraints)
    lines.append("Acceptance criteria:")
    lines.extend(f"- {item}" for item in task.acceptance_criteria)
    parts.append("\n".join(lines))
    if continuation.strip():
        parts.append(continuation.strip())
    return "\n\n".join(parts)


def not_started_response(
    request: ProviderExecutionRequest,
    *,
    now: datetime,
    contained: bool,
    code: str,
) -> ProviderAdapterResult:
    """The definite "not started" record: FAILED, effects NONE, no start time.

    `process_terminated` is True only when containment is proven; otherwise it stays unknown
    and the Attempt is not settled, so it takes the UNKNOWN path (Task RECOVERING).
    """
    result = ProviderExecutionResult(
        request_id=request.request_id,
        scope=request.scope,
        attempt_id=request.attempt_id,
        outcome="FAILED",
        started_at=None,
        finished_at=now,
        observed_at=now,
        process_terminated=True if contained else None,
        effects="NONE",
        error=ProviderError(
            kind="NOT_STARTED",
            message=_NOT_STARTED_MESSAGE,
            observed_at=now,
            native_code=code[:512] if code else None,
        ),
    )
    return ProviderAdapterResult(exchange=ProviderEventBatch(request=request, result=result))


def containment_proven(error: Exception) -> bool:
    """Whether a non-provider failure proves that no process of the Attempt remains.

    Duck-typed on the Codex non-provider errors: an explicit `contained` flag wins, and a
    non-empty `units` tuple (leftover scope units not proven empty) means containment is not
    proven. Anything else (for example a busy profile) started nothing.
    """
    contained = getattr(error, "contained", True)
    units = getattr(error, "units", ())
    return contained is True and not units


def error_kind(invocation: ProviderInvocationRecord | None) -> str | None:
    """The provider error kind of the retained result, if any."""
    result = _result(invocation)
    return None if result is None or result.error is None else result.error.kind


def is_not_started(invocation: ProviderInvocationRecord | None) -> bool:
    """True when the stored kind is NOT_STARTED.

    Adapter results are normalized before they are recorded (`normalize_adapter_result`), so
    this kind in a receipt was written by the runner's own non-provider-exception path.
    """
    return error_kind(invocation) == "NOT_STARTED"


def normalize_adapter_result(response: ProviderAdapterResult) -> ProviderAdapterResult:
    """Record an adapter-returned NOT_STARTED as an ordinary PROVIDER_FAILURE.

    An adapter could otherwise claim "not started" to dodge the model turn limit. The adapter's
    message is kept and a fixed reason is appended.
    """
    result = response.exchange.result
    if result is None or result.error is None or result.error.kind != "NOT_STARTED":
        return response
    error = result.error.model_copy(
        update={
            "kind": "PROVIDER_FAILURE",
            "message": result.error.message + _ADAPTER_CLAIM_REASON,
        }
    )
    exchange = response.exchange.model_copy(
        update={"result": result.model_copy(update={"error": error})}
    )
    return ProviderAdapterResult.model_validate(
        response.model_copy(update={"exchange": exchange}).model_dump(mode="python")
    )


def failure_class(invocation: ProviderInvocationRecord | None) -> FailureClass:
    """Class of a FAILED Attempt: quota evidence, never started, or a provider failure."""
    result = _result(invocation)
    kind = None if result is None or result.error is None else result.error.kind
    if is_not_started(invocation):
        return "NOT_STARTED"
    if kind == "VERIFIED_QUOTA" or (
        result is not None and result.quota is not None and result.quota.availability == "EXHAUSTED"
    ):
        return "QUOTA"
    return "PROVIDER"


def reset_hint(invocation: ProviderInvocationRecord | None) -> datetime | None:
    result = _result(invocation)
    if result is None or result.quota is None:
        return None
    return result.quota.reset_at


def final_message(invocation: ProviderInvocationRecord | None) -> str:
    """The last progress message of the retained exchange (best effort; see the docs)."""
    if invocation is None or invocation.receipt is None:
        return ""
    message = ""
    for event in invocation.receipt.response.exchange.events:
        payload = event.payload
        if getattr(payload, "kind", None) == "PROGRESS":
            message = str(getattr(payload, "message", ""))
    return message


@dataclass(frozen=True)
class LimitCheck:
    """Counts against the catalog limits; each property answers one "may it start" question."""

    attempts_in_step: int
    steps: int
    model_turns: int
    limits: ProjectRunnerLimits

    @property
    def turns_exhausted(self) -> bool:
        return self.model_turns >= self.limits.max_model_turns_per_task

    @property
    def step_attempts_exhausted(self) -> bool:
        return self.attempts_in_step >= self.limits.max_attempts_per_step

    @property
    def steps_exhausted(self) -> bool:
        return self.steps >= self.limits.max_steps_per_run


def unjournaled_action_ids(
    bundle: ExecutionBundle,
    attempt_id: str,
    planned: tuple[ActionIntent, ...],
    entries: tuple[LiveActionEntry, ...],
) -> tuple[str, ...]:
    """Run Actions of one Attempt that are neither planned nor journaled (a D3 conflict).

    Write order is journal, then receipt, then bundle, so a bundle Action without a journal row
    (or a planned intent) can only come from a damaged or foreign write; it blocks the Task.
    """
    known = {item.action_id for item in planned}
    known |= {item.intent.action_id for item in entries if item.kind == "INTENT"}
    return tuple(
        item.intent.action_id
        for item in bundle.actions
        if item.intent.attempt_id == attempt_id and item.intent.action_id not in known
    )


def attempts_of(bundle: ExecutionBundle, step_id: str) -> tuple[AttemptRecord, ...]:
    return tuple(item for item in bundle.attempts if item.step_id == step_id)


def _result(invocation: ProviderInvocationRecord | None) -> ProviderExecutionResult | None:
    if invocation is None or invocation.receipt is None:
        return None
    return invocation.receipt.response.exchange.result


__all__ = [
    "FailureClass",
    "LimitCheck",
    "attempts_of",
    "build_instructions",
    "containment_proven",
    "error_kind",
    "failure_class",
    "final_message",
    "is_not_started",
    "normalize_adapter_result",
    "not_started_response",
    "reset_hint",
    "unjournaled_action_ids",
]
