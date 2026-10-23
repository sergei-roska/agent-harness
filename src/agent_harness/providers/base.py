"""Provider adapter interface for explicitly supplied Harness inputs."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Annotated, Literal, Protocol

from pydantic import Field, model_validator

from agent_harness.contracts.common import ContractModel
from agent_harness.contracts.configuration import ConfigurationSnapshot
from agent_harness.contracts.execution import ActionIntent, ActionRecord, AttemptRecord
from agent_harness.contracts.providers import (
    CapabilitySet,
    ProviderEventBatch,
    ProviderExecutionRequest,
)


class ActionPolicyDecision(ContractModel):
    """One live decision for one exact simulated action intent."""

    allowed: Annotated[bool, Field(strict=True)]
    reason: str


ActionAuthorizer = Callable[[ActionIntent], Awaitable[ActionPolicyDecision]]
PolicyDenialKind = Literal[
    "POLICY_ABSENT", "POLICY_DENIED", "POLICY_MALFORMED", "POLICY_ERROR", "POLICY_CANCELLED"
]


class ProviderAdapterResult(ContractModel):
    """Provider exchange plus test-side action receipts; never a Task result."""

    exchange: ProviderEventBatch
    actions: tuple[ActionRecord, ...] = ()
    policy_denials: tuple[PolicyDenialKind, ...] = ()

    @model_validator(mode="after")
    def validate_action_correlation(self) -> ProviderAdapterResult:
        request = self.exchange.request
        action_ids: set[str] = set()
        for record in self.actions:
            intent = record.intent
            if (
                intent.scope != request.scope
                or intent.step_id != request.step_id
                or intent.attempt_id != request.attempt_id
                or intent.agent_id != request.agent_id
                or intent.snapshot_id != request.snapshot_id
            ):
                raise ValueError("action records must match the exchange request binding")
            if intent.action_id in action_ids:
                raise ValueError("action records must have unique ActionIntent IDs")
            action_ids.add(intent.action_id)
        if len(self.policy_denials) > len(self.actions):
            raise ValueError("policy denial records cannot exceed action records")
        return self


class ProviderAdapter(Protocol):
    """Provider-neutral asynchronous adapter contract."""

    @property
    def capabilities(self) -> CapabilitySet: ...

    async def execute(
        self,
        request: ProviderExecutionRequest,
        snapshot: ConfigurationSnapshot,
        attempt: AttemptRecord,
        *,
        cancellation: asyncio.Event | None = None,
        authorizer: ActionAuthorizer | None = None,
        actions: tuple[ActionIntent, ...] = (),
    ) -> ProviderAdapterResult: ...
