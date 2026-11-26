"""Typed, provider-neutral journal contracts for one provider invocation."""

from __future__ import annotations

import asyncio
import hashlib
import json
from typing import Annotated, Any, Literal, Protocol

from pydantic import (
    AfterValidator,
    Field,
    SerializerFunctionWrapHandler,
    StringConstraints,
    model_serializer,
    model_validator,
)

from agent_harness.contracts import (
    ActionIntent,
    ActionRecord,
    ProviderExecutionRequest,
    RunScope,
)
from agent_harness.contracts.common import AwareUtcTimestamp, ContractModel, OpaqueId
from agent_harness.providers import ProviderAdapterResult
from agent_harness.providers.base import LiveActionDecision
from agent_harness.state.interfaces import StorageError


class ProviderInvocationKey(ContractModel):
    """The scoped identity of a provider request."""

    scope: RunScope
    attempt_id: OpaqueId
    request_id: OpaqueId


LiveActionMode = Literal["NONE", "PROVIDER_REQUESTED"]


class ProviderInvocationPlan(ContractModel):
    """Immutable provider request and the exact action intents it may execute.

    `live_actions` PROVIDER_REQUESTED says the provider may request approvals in-turn; their
    intents are then journaled (see LiveActionEntry) and a response may also carry those.
    The field is omitted from serialization when NONE, so earlier plan JSON and every digest
    computed from it stay byte-identical.
    """

    request: ProviderExecutionRequest
    actions: tuple[ActionIntent, ...] = ()
    live_actions: LiveActionMode = "NONE"

    @model_serializer(mode="wrap")
    def serialize_without_default_live_actions(
        self, handler: SerializerFunctionWrapHandler
    ) -> dict[str, Any]:
        """Omit live_actions when NONE so earlier canonical dumps stay byte-identical."""
        data: dict[str, Any] = handler(self)
        if data.get("live_actions") == "NONE":
            data.pop("live_actions", None)
        return data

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
            if intent is None and self.plan.live_actions == "PROVIDER_REQUESTED":
                # Journaled live intents need the journal; validate_response_actions checks them.
                continue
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


class LiveActionEntry(ContractModel):
    """One append-only journal row of a live action: an INTENT row, then a DECISION row.

    The INTENT row exists before any decision. The DECISION row carries the answer committed
    just before it was sent to the provider; an INTENT without a DECISION, or a DECISION whose
    answer never reached the provider, leaves the effect UNKNOWN.
    """

    sequence: Annotated[int, Field(strict=True, gt=0)]
    kind: Literal["INTENT", "DECISION"]
    intent: ActionIntent
    decision: LiveActionDecision | None = None
    recorded_at: AwareUtcTimestamp

    @model_validator(mode="after")
    def validate_kind(self) -> LiveActionEntry:
        if (self.kind == "INTENT") != (self.decision is None):
            raise ValueError("only a DECISION row carries a decision")
        return self


def invocation_plan_digest(plan: ProviderInvocationPlan) -> str:
    """SHA-256 of the canonical plan JSON in UTF-8.

    Plans can carry non-ASCII text (for example a Developer report quoted in a Reviewer request);
    for ASCII plans the digest is byte-identical to the former ASCII encoding.
    """
    return hashlib.sha256(plan.model_dump_json().encode("utf-8")).hexdigest()


def validate_response_actions(
    plan: ProviderInvocationPlan,
    actions: tuple[ActionRecord, ...],
    live_entries: tuple[LiveActionEntry, ...],
) -> None:
    """Pure check of response actions against the plan and the journal rows given explicitly.

    A response action is accepted only when its intent equals a planned intent or a journaled
    live intent of this invocation, exactly. Live actions must also appear in journal sequence
    order. Raises ValueError otherwise. Journal rows for a plan without live actions are
    themselves a violation.
    """
    live = _live_intents(plan, live_entries)
    planned = {item.action_id: item for item in plan.actions}
    last_sequence = 0
    for record in actions:
        action_id = record.intent.action_id
        if action_id in planned:
            if record.intent != planned[action_id]:
                raise ValueError("response action is not an exact planned ActionIntent")
            continue
        journaled = live.get(action_id)
        if journaled is None or record.intent != journaled[1]:
            raise ValueError("response action is neither planned nor journaled")
        if journaled[0] < last_sequence:
            raise ValueError("response live actions are out of journal sequence order")
        last_sequence = journaled[0]


def _live_intents(
    plan: ProviderInvocationPlan, entries: tuple[LiveActionEntry, ...]
) -> dict[str, tuple[int, ActionIntent]]:
    """Validate journal rows and return INTENT rows by action ID as (sequence, intent)."""
    if plan.live_actions != "PROVIDER_REQUESTED":
        if entries:
            raise ValueError("journal rows exist for a plan without live actions")
        return {}
    request = plan.request
    planned_ids = {item.action_id for item in plan.actions}
    intents: dict[str, tuple[int, ActionIntent]] = {}
    decided: set[str] = set()
    previous = 0
    for entry in entries:
        if entry.sequence != previous + 1:
            raise ValueError("journal sequence must be contiguous from 1")
        previous = entry.sequence
        intent = entry.intent
        if (
            intent.scope != request.scope
            or intent.step_id != request.step_id
            or intent.attempt_id != request.attempt_id
            or intent.agent_id != request.agent_id
            or intent.snapshot_id != request.snapshot_id
        ):
            raise ValueError("journaled ActionIntent does not match request binding")
        if entry.kind == "INTENT":
            if intent.action_id in intents or intent.action_id in planned_ids:
                raise ValueError("journaled ActionIntent ID duplicates another action")
            intents[intent.action_id] = (entry.sequence, intent)
        else:
            known = intents.get(intent.action_id)
            if known is None or known[1] != intent:
                raise ValueError("journal decision has no matching intent row")
            if intent.action_id in decided:
                raise ValueError("journal has two decisions for one intent")
            decided.add(intent.action_id)
    return intents


InvocationPhase = Literal["PLANNED", "DISPATCHED", "RECEIVED"]

_PROCESS_USE_GENERATION = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]
_PROCESS_USE_SEQUENCE = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]
_PROCESS_USE_DIGEST = Annotated[
    str,
    StringConstraints(strict=True, min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$"),
]


def _validate_process_unit_name(value: str) -> str:
    if not value.strip() or "\x00" in value:
        raise ValueError("unit_name must not be blank or contain NUL")
    return value


_PROCESS_USE_UNIT_NAME = Annotated[
    str,
    StringConstraints(strict=True, min_length=1, max_length=255),
    AfterValidator(_validate_process_unit_name),
]
ProcessUseEventKind = Literal["OBSERVED", "PROVEN_EMPTY"]


class ProviderProcessUseIntent(ContractModel):
    """Provider-neutral immutable intent input; payload bytes are canonical JSON."""

    process_use_id: OpaqueId
    runtime_id: OpaqueId
    owner_generation: _PROCESS_USE_GENERATION
    capsule_digest: _PROCESS_USE_DIGEST
    provider_id: OpaqueId
    profile_id: OpaqueId
    unit_name: _PROCESS_USE_UNIT_NAME
    intent_payload: Annotated[bytes, Field(strict=True)]
    intent_at: AwareUtcTimestamp


class ProviderProcessUseEventInput(ContractModel):
    """Provider-neutral request to append one monotonic scope event."""

    process_use_id: OpaqueId
    sequence: _PROCESS_USE_SEQUENCE
    event_kind: ProcessUseEventKind
    event_payload: Annotated[bytes, Field(strict=True)]
    recorded_at: AwareUtcTimestamp


class ProviderProcessUseEvent(ContractModel):
    """Stored event with the generic store-computed payload digest."""

    process_use_id: OpaqueId
    sequence: _PROCESS_USE_SEQUENCE
    event_kind: ProcessUseEventKind
    event_payload: Annotated[bytes, Field(strict=True)]
    event_digest: _PROCESS_USE_DIGEST
    recorded_at: AwareUtcTimestamp


class ProviderProcessUseRecord(ContractModel):
    """Immutable intent and its complete validated append-only event history."""

    intent: ProviderProcessUseIntent
    intent_digest: _PROCESS_USE_DIGEST
    events: tuple[ProviderProcessUseEvent, ...] = Field(max_length=2)

    @model_validator(mode="after")
    def validate_event_history(self) -> ProviderProcessUseRecord:
        previous_kind: ProcessUseEventKind | None = None
        for sequence, event in enumerate(self.events, start=1):
            if event.process_use_id != self.intent.process_use_id or event.sequence != sequence:
                raise ValueError("process-use event history must be contiguous and correctly keyed")
            if sequence == 2 and (
                previous_kind != "OBSERVED" or event.event_kind != "PROVEN_EMPTY"
            ):
                raise ValueError("process-use event transition is invalid")
            previous_kind = event.event_kind
        return self


class ProviderProcessUseCursor(ContractModel):
    """Keyset cursor with a rowid watermark that excludes later appends."""

    runtime_id: OpaqueId
    owner_generation: _PROCESS_USE_GENERATION
    after_process_use_id: OpaqueId
    snapshot_rowid: int = Field(strict=True, ge=1, le=2**63 - 1)


class ProviderProcessUsePage(ContractModel):
    """Bounded deterministic process-use page and optional continuation cursor."""

    records: tuple[ProviderProcessUseRecord, ...] = Field(max_length=256)
    next_cursor: ProviderProcessUseCursor | None = None

    @model_validator(mode="after")
    def validate_page(self) -> ProviderProcessUsePage:
        if not self.records:
            if self.next_cursor is not None:
                raise ValueError("an empty process-use page cannot have a cursor")
            return self
        intents = tuple(record.intent for record in self.records)
        if len({intent.process_use_id for intent in intents}) != len(intents):
            raise ValueError("process-use page contains duplicate IDs")
        keys = tuple((intent.runtime_id, intent.owner_generation) for intent in intents)
        if len(set(keys)) != 1:
            raise ValueError("process-use page records must share a generation key")
        process_use_ids = tuple(intent.process_use_id for intent in intents)
        if process_use_ids != tuple(sorted(process_use_ids)):
            raise ValueError("process-use page IDs must be strictly ordered")
        if self.next_cursor is not None:
            last = intents[-1]
            if (
                self.next_cursor.runtime_id != last.runtime_id
                or self.next_cursor.owner_generation != last.owner_generation
                or self.next_cursor.after_process_use_id != last.process_use_id
            ):
                raise ValueError("process-use page cursor does not match its last record")
        return self


class ProcessUseJournalStore(Protocol):
    """Synchronous provider-neutral persistence boundary for process-use evidence."""

    def create_process_use_intent(
        self, intent: ProviderProcessUseIntent
    ) -> ProviderProcessUseRecord: ...

    def append_process_use_event(
        self, event: ProviderProcessUseEventInput
    ) -> ProviderProcessUseEvent: ...

    def get_process_use(self, process_use_id: str) -> ProviderProcessUseRecord | None: ...

    def list_process_uses(
        self,
        runtime_id: str,
        owner_generation: int,
        *,
        limit: int = 64,
        cursor: ProviderProcessUseCursor | None = None,
    ) -> ProviderProcessUsePage: ...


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


class LiveActionJournalStore(Protocol):
    """Append-only journal of live intents and decisions of one invocation."""

    def record_live_intent(
        self, key: ProviderInvocationKey, intent: ActionIntent
    ) -> LiveActionEntry: ...

    def record_live_decision(
        self, key: ProviderInvocationKey, intent: ActionIntent, decision: LiveActionDecision
    ) -> LiveActionEntry: ...

    def get_live_actions(self, key: ProviderInvocationKey) -> tuple[LiveActionEntry, ...]: ...


class LiveActionHistory(Protocol):
    """Read-only lookup of the journal rows of the invocation of one scoped Attempt."""

    def get_live_actions_for_attempt(
        self, scope: RunScope, attempt_id: str
    ) -> tuple[LiveActionEntry, ...]: ...


class ProviderSessionBindingJournal(Protocol):
    """Durable binding of one dispatched invocation to its provider session."""

    def bind_provider_session(
        self, key: ProviderInvocationKey, provider_session_ref: str
    ) -> str: ...


class ProviderSessionBindingHistory(Protocol):
    """Scoped read port for a provider session binding."""

    def get_provider_session_ref(self, scope: RunScope, attempt_id: str) -> str | None: ...


class InvocationSessionBindingJournal:
    """Async adapter hook bound to one invocation key."""

    def __init__(self, store: ProviderSessionBindingJournal, key: ProviderInvocationKey) -> None:
        self._store = store
        self._key = key

    async def bind_provider_session(self, provider_session_ref: str) -> str:
        return await asyncio.to_thread(
            self._store.bind_provider_session, self._key, provider_session_ref
        )


class InvocationActionJournal:
    """ActionJournal bound to one invocation: each hook call commits one journal row."""

    def __init__(self, store: LiveActionJournalStore, key: ProviderInvocationKey) -> None:
        self._store = store
        self._key = key

    async def record_intent(self, intent: ActionIntent) -> None:
        await asyncio.to_thread(self._store.record_live_intent, self._key, intent)

    async def record_decision(self, intent: ActionIntent, decision: LiveActionDecision) -> None:
        await asyncio.to_thread(self._store.record_live_decision, self._key, intent, decision)

    async def get_live_actions(self) -> tuple[LiveActionEntry, ...]:
        """Read retained action history for this invocation without changing the journal."""
        return await asyncio.to_thread(self._store.get_live_actions, self._key)


class ProviderInvocationHistory(Protocol):
    """Read-only lookup port for the retained invocation of one scoped Attempt."""

    def get_invocation_for_attempt(
        self, scope: RunScope, attempt_id: str
    ) -> ProviderInvocationRecord | None: ...


__all__ = [
    "invocation_plan_digest",
    "InvocationPhase",
    "InvocationActionJournal",
    "InvocationSessionBindingJournal",
    "InvocationStoreConflict",
    "LiveActionEntry",
    "LiveActionHistory",
    "LiveActionJournalStore",
    "LiveActionMode",
    "ProviderInvocationKey",
    "ProviderInvocationHistory",
    "ProviderInvocationPlan",
    "ProviderInvocationReceipt",
    "ProviderInvocationRecord",
    "ProviderInvocationStore",
    "ProcessUseEventKind",
    "ProcessUseJournalStore",
    "ProviderProcessUseCursor",
    "ProviderProcessUseEvent",
    "ProviderProcessUseEventInput",
    "ProviderProcessUseIntent",
    "ProviderProcessUsePage",
    "ProviderProcessUseRecord",
    "ProviderSessionBindingHistory",
    "ProviderSessionBindingJournal",
    "validate_response_actions",
]
