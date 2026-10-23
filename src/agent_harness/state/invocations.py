"""Typed, provider-neutral journal contracts for one provider invocation."""

from __future__ import annotations

import hashlib
import json
from typing import Literal, Protocol

from pydantic import model_validator

from agent_harness.contracts import ActionIntent, ProviderExecutionRequest, RunScope
from agent_harness.contracts.common import AwareUtcTimestamp, ContractModel, OpaqueId
from agent_harness.providers import ProviderAdapterResult
from agent_harness.state.interfaces import StorageError


class ProviderInvocationKey(ContractModel):
    """The scoped identity of a provider request."""

    scope: RunScope
    attempt_id: OpaqueId
    request_id: OpaqueId


class ProviderInvocationPlan(ContractModel):
    """Immutable provider request and the exact action intents it may execute."""

    request: ProviderExecutionRequest
    actions: tuple[ActionIntent, ...] = ()

    @property
    def key(self) -> ProviderInvocationKey:
        return ProviderInvocationKey(
            scope=self.request.scope,
            attempt_id=self.request.attempt_id,
            request_id=self.request.request_id,
        )

    @model_validator(mode="after")
    def validate_actions(self) -> ProviderInvocationPlan:
        ids: set[str] = set()
        for action in self.actions:
            if action.action_id in ids:
                raise ValueError("planned ActionIntent IDs must be unique")
            ids.add(action.action_id)
            if (
                action.scope != self.request.scope
                or action.step_id != self.request.step_id
                or action.attempt_id != self.request.attempt_id
                or action.agent_id != self.request.agent_id
                or action.snapshot_id != self.request.snapshot_id
            ):
                raise ValueError("planned ActionIntent does not match request binding")
        return self


class ProviderInvocationReceipt(ContractModel):
    """Complete retained adapter response and its deterministic content digest."""

    plan: ProviderInvocationPlan
    response: ProviderAdapterResult
    received_at: AwareUtcTimestamp

    @model_validator(mode="after")
    def validate_response(self) -> ProviderInvocationReceipt:
        if self.response.exchange.request != self.plan.request:
            raise ValueError("response exchange request does not match invocation plan")
        planned = {item.action_id: item for item in self.plan.actions}
        for record in self.response.actions:
            intent = planned.get(record.intent.action_id)
            if intent is None or record.intent != intent:
                raise ValueError("response action is not an exact planned ActionIntent")
        return self

    @property
    def fingerprint(self) -> str:
        """SHA-256 over schema-v1 plan and full response JSON, excluding receipt time."""
        payload = {
            "encoding": "agent-harness-provider-invocation-receipt-v1",
            "plan": self.plan.model_dump(mode="json"),
            "response": self.response.model_dump(mode="json"),
        }
        encoded = json.dumps(
            payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True, allow_nan=False
        ).encode("ascii")
        return hashlib.sha256(encoded).hexdigest()


InvocationPhase = Literal["PLANNED", "DISPATCHED", "RECEIVED"]


class ProviderInvocationRecord(ContractModel):
    """Monotonic durable invocation state; dispatch does not prove provider start."""

    plan: ProviderInvocationPlan
    registered_at: AwareUtcTimestamp
    phase: InvocationPhase = "PLANNED"
    dispatched_at: AwareUtcTimestamp | None = None
    receipt: ProviderInvocationReceipt | None = None

    @property
    def key(self) -> ProviderInvocationKey:
        return self.plan.key

    @model_validator(mode="after")
    def validate_phase(self) -> ProviderInvocationRecord:
        if self.phase == "PLANNED":
            if self.dispatched_at is not None or self.receipt is not None:
                raise ValueError("planned invocation cannot have dispatch or receipt")
        elif self.phase == "DISPATCHED":
            if self.dispatched_at is None or self.receipt is not None:
                raise ValueError("dispatched invocation requires dispatch and no receipt")
        elif self.dispatched_at is None or self.receipt is None:
            raise ValueError("received invocation requires dispatch and receipt")
        if self.dispatched_at is not None and self.dispatched_at < self.registered_at:
            raise ValueError("dispatch cannot precede registration")
        if self.receipt is not None:
            if self.receipt.plan != self.plan:
                raise ValueError("receipt plan differs from invocation plan")
            if self.dispatched_at is None or self.receipt.received_at < self.dispatched_at:
                raise ValueError("receipt cannot precede dispatch")
        return self


class InvocationStoreConflict(StorageError):
    """A scoped invocation plan or response conflicts with retained history."""


class ProviderInvocationStore(Protocol):
    """Synchronous durable boundary for a complete provider invocation journal."""

    def register_invocation(self, plan: ProviderInvocationPlan) -> ProviderInvocationRecord: ...

    def mark_dispatched(self, key: ProviderInvocationKey) -> ProviderInvocationRecord: ...

    def record_response(
        self, key: ProviderInvocationKey, response: ProviderAdapterResult
    ) -> ProviderInvocationReceipt: ...

    def get_invocation(self, key: ProviderInvocationKey) -> ProviderInvocationRecord | None: ...


class ProviderInvocationHistory(Protocol):
    """Read-only lookup port for the retained invocation of one scoped Attempt."""

    def get_invocation_for_attempt(
        self, scope: RunScope, attempt_id: str
    ) -> ProviderInvocationRecord | None: ...


__all__ = [
    "InvocationPhase",
    "InvocationStoreConflict",
    "ProviderInvocationKey",
    "ProviderInvocationHistory",
    "ProviderInvocationPlan",
    "ProviderInvocationReceipt",
    "ProviderInvocationRecord",
    "ProviderInvocationStore",
]
