"""Provider adapter interface for explicitly supplied Harness inputs."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Any, Literal, Protocol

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
LiveDecisionSource = Literal["AUTHORIZER", "ADAPTER_DECLINED"]
PolicyDenialKind = Literal[
    "POLICY_ABSENT", "POLICY_DENIED", "POLICY_MALFORMED", "POLICY_ERROR", "POLICY_CANCELLED"
]


@dataclass(frozen=True)
class DispatchHandoffResult:
    """Bounded result of an owner-fenced provider request submission."""

    status: Literal["ACKNOWLEDGED", "NOT_STARTED", "AMBIGUOUS"]
    value: Any = None
    detail: str = ""


DispatchSubmit = Callable[[Callable[[], Awaitable[Any]]], Awaitable[DispatchHandoffResult]]


class DispatchNotStarted(Exception):
    """The owner fence or adapter proved that the provider request was not submitted."""


class DispatchAmbiguous(Exception):
    """The request handoff timed out or could not establish whether the provider received it."""


class DispatchFenceBlocked(Exception):
    """The generation fence cannot prove prior handoff work drained."""


class LiveActionDecision(ContractModel):
    """The decision actually made for one journaled live intent, with the answer to be sent.

    `allowed` is True only when the answer accepts. An adapter-made decline (including an
    authorizer ALLOW whose accept answer could not be built) is ADAPTER_DECLINED with a reason.
    """

    source: LiveDecisionSource
    allowed: Annotated[bool, Field(strict=True)]
    reason: Annotated[str, Field(strict=True, min_length=1, max_length=1024)]
    answer_json: Annotated[str, Field(strict=True, min_length=2, max_length=65536)]

    @model_validator(mode="after")
    def validate_decision(self) -> LiveActionDecision:
        if self.source == "ADAPTER_DECLINED" and self.allowed:
            raise ValueError("an adapter-declined action cannot be allowed")
        return self


class ActionJournal(Protocol):
    """Durable hook for live intents minted during a turn (optional for adapters).

    Each call returns only after its row is durable. An exception means the row is not
    recorded and the adapter must decline the request. `record_intent` runs for every intent
    when the adapter creates it, before any decision; `record_decision` runs once with the
    answer the adapter is about to send. A crash between the commit and the answer leaves a
    decided intent whose effect is unknown.
    """

    async def record_intent(self, intent: ActionIntent) -> None: ...

    async def record_decision(self, intent: ActionIntent, decision: LiveActionDecision) -> None: ...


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


class JournalingProviderAdapter(ProviderAdapter, Protocol):
    """Adapter that mints approval intents in-turn and reports them to an ActionJournal."""

    async def execute(
        self,
        request: ProviderExecutionRequest,
        snapshot: ConfigurationSnapshot,
        attempt: AttemptRecord,
        *,
        cancellation: asyncio.Event | None = None,
        authorizer: ActionAuthorizer | None = None,
        actions: tuple[ActionIntent, ...] = (),
        action_journal: ActionJournal | None = None,
    ) -> ProviderAdapterResult: ...
