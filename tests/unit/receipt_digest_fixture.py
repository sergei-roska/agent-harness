"""Pinned provider receipt used to prove digests stay stable across contract additions.

Built only from contract fields that exist on develop 7c6b729, so the same construction runs
against code from before and after `provider_session_ref` was added.
"""

from __future__ import annotations

from datetime import UTC, datetime

from agent_harness.contracts.execution import RunScope
from agent_harness.contracts.providers import (
    ProviderError,
    ProviderEvent,
    ProviderEventBatch,
    ProviderExecutionRequest,
    ProviderExecutionResult,
    ProviderIdentity,
    ProviderProgressPayload,
    ProviderTerminalPayload,
)
from agent_harness.providers.base import ProviderAdapterResult
from agent_harness.state.invocations import ProviderInvocationPlan, ProviderInvocationReceipt

PINNED_AT = datetime(2026, 11, 3, 12, 0, tzinfo=UTC)
SCOPE = RunScope(project_id="project.pin", task_id="task.pin", run_id="run.pin")


def build_pinned_receipt() -> ProviderInvocationReceipt:
    request = ProviderExecutionRequest(
        request_id="request.pin",
        snapshot_id="snapshot.pin",
        scope=SCOPE,
        step_id="step.pin",
        attempt_id="attempt.pin",
        agent_id="agent.pin",
        profile_id="profile.pin",
        provider=ProviderIdentity(
            provider_id="provider.pin", adapter_id="adapter.pin", adapter_version="1"
        ),
        instructions="pinned instructions",
        workspace_ref="workspace:pin",
        timeout_seconds=5,
    )
    result = ProviderExecutionResult(
        request_id="request.pin",
        scope=SCOPE,
        attempt_id="attempt.pin",
        outcome="UNKNOWN",
        observed_at=PINNED_AT,
        effects="UNKNOWN",
        error=ProviderError(kind="UNKNOWN_OUTCOME", message="pinned", observed_at=PINNED_AT),
    )
    events = (
        ProviderEvent(
            request_id="request.pin",
            scope=SCOPE,
            attempt_id="attempt.pin",
            sequence=0,
            occurred_at=PINNED_AT,
            payload=ProviderProgressPayload(message="pinned progress"),
        ),
        ProviderEvent(
            request_id="request.pin",
            scope=SCOPE,
            attempt_id="attempt.pin",
            sequence=1,
            occurred_at=PINNED_AT,
            payload=ProviderTerminalPayload(outcome="UNKNOWN"),
        ),
    )
    return ProviderInvocationReceipt(
        plan=ProviderInvocationPlan(request=request),
        response=ProviderAdapterResult(
            exchange=ProviderEventBatch(request=request, events=events, result=result)
        ),
        received_at=PINNED_AT,
    )
