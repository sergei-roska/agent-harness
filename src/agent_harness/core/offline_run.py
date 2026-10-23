"""Bounded offline bridge from one provider invocation to a durable Run checkpoint."""

from __future__ import annotations

import asyncio
import base64
import fcntl
import hashlib
import json
import os
import sqlite3
import stat
from collections import defaultdict
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, NotRequired, TypedDict, cast

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from langsmith.run_helpers import tracing_context
from pydantic import Field, TypeAdapter, ValidationError, model_validator

from agent_harness.contracts import (
    AttemptRecord,
    ExecutionBundle,
    ProviderExecutionRequest,
    validate_request_lineage,
)
from agent_harness.contracts.common import AwareUtcTimestamp, ContractModel, OpaqueId
from agent_harness.providers import ActionAuthorizer, ProviderAdapter
from agent_harness.state import (
    ExecutionStoreConflict,
    ExecutionWriteRequest,
    InvocationStoreConflict,
    ProviderInvocationKey,
    ProviderInvocationPlan,
    ProviderInvocationReceipt,
    ProviderInvocationRecord,
    SQLiteConfigurationStore,
    SQLiteExecutionStore,
    SQLiteProviderInvocationStore,
    UnsupportedStorageFormat,
    validate_execution_write_receipt,
)

_CONFIGURATION_NAME = "configuration.sqlite"
_EXECUTION_NAME = "execution.sqlite"
_INVOCATION_NAME = "invocations.sqlite"
_GRAPH_NAME = "graph.sqlite"
_LOCK_NAME = ".agent-harness-offline-run.lock"

_GRAPH_FORMAT_ID = "agent-harness-offline-run-graph"
_GRAPH_FORMAT_VERSION = 1
_GRAPH_APPLICATION_ID = 1096111175


@dataclass(frozen=True)
class _GraphFormat:
    """Identity of one owned LangGraph checkpoint database format."""

    format_id: str
    version: int
    application_id: int


_BRIDGE_GRAPH_FORMAT = _GraphFormat(_GRAPH_FORMAT_ID, _GRAPH_FORMAT_VERSION, _GRAPH_APPLICATION_ID)
_GRAPH_TABLES = {"metadata", "checkpoints", "writes"}
_GRAPH_META_DDL = "CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
_CHECKPOINTS_DDL = (
    "CREATE TABLE checkpoints (\n"
    "                    thread_id TEXT NOT NULL,\n"
    "                    checkpoint_ns TEXT NOT NULL DEFAULT '',\n"
    "                    checkpoint_id TEXT NOT NULL,\n"
    "                    parent_checkpoint_id TEXT,\n"
    "                    type TEXT,\n"
    "                    checkpoint BLOB,\n"
    "                    metadata BLOB,\n"
    "                    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)\n"
    "                )"
)
_WRITES_DDL = (
    "CREATE TABLE writes (\n"
    "                    thread_id TEXT NOT NULL,\n"
    "                    checkpoint_ns TEXT NOT NULL DEFAULT '',\n"
    "                    checkpoint_id TEXT NOT NULL,\n"
    "                    task_id TEXT NOT NULL,\n"
    "                    task_path TEXT NOT NULL DEFAULT '',\n"
    "                    idx INTEGER NOT NULL,\n"
    "                    channel TEXT NOT NULL,\n"
    "                    type TEXT,\n"
    "                    value BLOB,\n"
    "                    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)\n"
    "                )"
)
_GRAPH_ALLOWED_OBJECTS = {("table", name) for name in _GRAPH_TABLES}
_CHECKPOINT_REFERENCE_PREFIX = "checkpoint."
_OPAQUE_ID = TypeAdapter(OpaqueId)

RunStatus = Literal["RECEIVED", "NEEDS_RECONCILIATION", "CANCELLED_BEFORE_DISPATCH"]


class OfflineRunDriverError(Exception):
    """Base exception for the explicitly opted-in offline Run bridge."""


class DriverBusyError(OfflineRunDriverError):
    """Another compliant owner holds the state-root kernel lock."""


class OfflineRunInconsistent(OfflineRunDriverError):
    """A checkpoint, receipt, projection, or pinned identity conflicts."""


class UnsupportedFixtureState(OfflineRunDriverError):
    """The stored fixture is outside the one-Attempt offline bridge boundary."""


class AdapterEligibilityError(OfflineRunDriverError):
    """An adapter does not have the required test-only capability evidence."""


class OfflineRunObservation(ContractModel):
    """Immutable receipt/checkpoint observation; never a Task acceptance decision."""

    key: ProviderInvocationKey
    status: RunStatus
    receipt: ProviderInvocationReceipt | None = None
    graph_checkpoint_id: str | None = None
    checkpoint_ref: OpaqueId | None = None
    storage_revision: int | None = Field(default=None, strict=True, gt=0)
    projection_committed_at: AwareUtcTimestamp | None = None

    @model_validator(mode="after")
    def validate_observation(self) -> OfflineRunObservation:
        if self.status == "RECEIVED":
            if (
                self.receipt is None
                or self.graph_checkpoint_id is None
                or self.checkpoint_ref is None
                or self.storage_revision is None
            ):
                raise ValueError("received observations require receipt and projection facts")
            if decode_checkpoint_ref(self.checkpoint_ref) != self.graph_checkpoint_id:
                raise ValueError("checkpoint reference does not encode the saver checkpoint ID")
        elif self.receipt is not None or self.checkpoint_ref is not None:
            raise ValueError("unresolved observations cannot claim a retained projection")
        if self.graph_checkpoint_id is not None and not self.graph_checkpoint_id:
            raise ValueError("graph checkpoint ID must not be empty")
        return self


class _GraphState(TypedDict, total=False):
    invocation_key: str
    plan_digest: str
    projection_base_revision: int
    status: RunStatus
    receipt_fingerprint: NotRequired[str]


class _PendingClaim(TypedDict, total=False):
    invocation_key: str
    plan_digest: str
    projection_base_revision: int
    status: RunStatus
    receipt_fingerprint: str


def encode_checkpoint_ref(checkpoint_id: str) -> str:
    """Encode a real saver ID losslessly as the existing Harness OpaqueId type."""
    if not isinstance(checkpoint_id, str) or not checkpoint_id:
        raise ValueError("checkpoint ID must be a non-empty string")
    reference = f"{_CHECKPOINT_REFERENCE_PREFIX}{checkpoint_id}"
    try:
        return _OPAQUE_ID.validate_python(reference, strict=True)
    except ValidationError as error:
        raise ValueError("saver checkpoint ID cannot be represented by OpaqueId") from error


def decode_checkpoint_ref(checkpoint_ref: str) -> str:
    """Resolve a Harness checkpoint reference to its exact embedded saver ID."""
    if not isinstance(checkpoint_ref, str) or not checkpoint_ref.startswith(
        _CHECKPOINT_REFERENCE_PREFIX
    ):
        raise ValueError("checkpoint reference has an unsupported encoding")
    checkpoint_id = checkpoint_ref[len(_CHECKPOINT_REFERENCE_PREFIX) :]
    if not checkpoint_id or encode_checkpoint_ref(checkpoint_id) != checkpoint_ref:
        raise ValueError("checkpoint reference has an invalid encoding")
    return checkpoint_id


class OfflineRunDriver:
    """Run one explicitly opted-in fixture invocation against separate local stores."""

    def __init__(self, state_directory: Path, *, fixture_test_only: bool = False) -> None:
        if not isinstance(state_directory, Path):
            raise TypeError("state_directory must be an explicit pathlib.Path")
        if fixture_test_only is not True:
            raise ValueError("OfflineRunDriver requires fixture_test_only=True")
        try:
            resolved_root = state_directory.resolve(strict=True)
        except OSError as error:
            raise ValueError("state_directory must be an existing directory") from error
        if not resolved_root.is_dir():
            raise ValueError("state_directory must be an existing directory")

        self.state_directory = resolved_root
        self._paths = {
            "configuration": resolved_root / _CONFIGURATION_NAME,
            "execution": resolved_root / _EXECUTION_NAME,
            "invocations": resolved_root / _INVOCATION_NAME,
            "graph": resolved_root / _GRAPH_NAME,
        }
        with _root_lock(resolved_root):
            _preflight_owned_databases(self._paths)
            _initialize_graph_format(self._paths["graph"])
            self.configuration_store = SQLiteConfigurationStore(self._paths["configuration"])
            self.execution_store = SQLiteExecutionStore(
                self._paths["execution"], self.configuration_store
            )
            self.invocation_store = SQLiteProviderInvocationStore(
                self._paths["invocations"], self.execution_store
            )

    async def run(
        self,
        plan: ProviderInvocationPlan,
        adapter: ProviderAdapter | None = None,
        *,
        authorizer: ActionAuthorizer | None = None,
        cancellation: asyncio.Event | None = None,
    ) -> OfflineRunObservation:
        """Run or recover one fixture plan, retaining ownership through cancellation cleanup."""
        if not isinstance(plan, ProviderInvocationPlan):
            raise TypeError("plan must be a ProviderInvocationPlan")
        if cancellation is not None and not isinstance(cancellation, asyncio.Event):
            raise TypeError("cancellation must be an asyncio.Event or None")

        cooperative_cancel = asyncio.Event()
        worker = asyncio.create_task(
            self._run_owned(
                plan,
                adapter,
                authorizer=authorizer,
                cancellation=cooperative_cancel,
            )
        )
        monitor: asyncio.Task[None] | None = None
        if cancellation is not None:
            monitor = asyncio.create_task(_relay_cancellation(cancellation, cooperative_cancel))

        try:
            return await asyncio.shield(worker)
        except asyncio.CancelledError:
            cooperative_cancel.set()
            await _drain_owned_task(worker)
            raise
        finally:
            if monitor is not None:
                monitor.cancel()
                await _drain_owned_task(monitor)

    async def _run_owned(
        self,
        plan: ProviderInvocationPlan,
        adapter: ProviderAdapter | None,
        *,
        authorizer: ActionAuthorizer | None,
        cancellation: asyncio.Event,
    ) -> OfflineRunObservation:
        with tracing_context(enabled=False, parent=False):
            with _root_lock(self.state_directory):
                return await self._run_locked(
                    plan,
                    adapter,
                    authorizer=authorizer,
                    cancellation=cancellation,
                )

    async def _run_locked(
        self,
        plan: ProviderInvocationPlan,
        adapter: ProviderAdapter | None,
        *,
        authorizer: ActionAuthorizer | None,
        cancellation: asyncio.Event,
    ) -> OfflineRunObservation:
        key = plan.key
        key_json = _canonical_json(plan.key.model_dump(mode="json"))
        plan_digest = _digest_json(plan.model_dump(mode="json"))
        stored = await _call(self.execution_store.get_run_bundle, key.scope)
        if stored is None:
            raise UnsupportedFixtureState("invocation Run bundle is missing")
        attempt = _require_single_attempt(stored.bundle, plan)
        existing = await _call(self.invocation_store.get_invocation, key)
        if existing is not None and existing.plan != plan:
            raise InvocationStoreConflict(
                "Attempt already has a different provider invocation plan"
            )

        prior_snapshot: object | None = None
        prior_state: object | None = None
        base_revision = stored.storage_revision
        graph_path = self._paths["graph"]
        _validate_graph_file(graph_path)

        async with AsyncSqliteSaver.from_conn_string(str(graph_path)) as saver:
            await saver.setup()
            _validate_graph_file(graph_path)
            config = _graph_config(key)
            prior_snapshot = await saver.aget_tuple(config)
            if prior_snapshot is not None:
                channels = _checkpoint_channels(prior_snapshot)
                base_revision = _validate_identity_channels(
                    channels,
                    key_json=key_json,
                    plan_digest=plan_digest,
                    expected_revision=None,
                )
            elif stored.bundle.run.checkpoint_ref is not None:
                raise OfflineRunInconsistent("Run points to a missing graph checkpoint")

            graph = _build_graph(
                plan,
                key_json,
                plan_digest,
                base_revision,
                adapter,
                self.configuration_store,
                self.execution_store,
                self.invocation_store,
                authorizer,
                cancellation,
            )
            app = graph.compile(checkpointer=saver)
            if prior_snapshot is not None:
                effective = await app.aget_state(config)
                prior_state = effective
                _validate_state_claim(
                    getattr(effective, "values", None),
                    key_json=key_json,
                    plan_digest=plan_digest,
                    base_revision=base_revision,
                    record=existing,
                )
                _validate_pending_claims(
                    getattr(prior_snapshot, "pending_writes", None),
                    key_json=key_json,
                    plan_digest=plan_digest,
                    base_revision=base_revision,
                    record=existing,
                    input_checkpoint=_is_input_checkpoint(prior_snapshot),
                )
                await _validate_projected_checkpoint(
                    stored.bundle.run.checkpoint_ref,
                    prior_snapshot,
                    saver,
                    config,
                    key_json=key_json,
                    plan_digest=plan_digest,
                    base_revision=base_revision,
                    record=existing,
                )
            record = await _call(self.invocation_store.register_invocation, plan)
            if prior_snapshot is not None:
                _validate_pending_claims(
                    getattr(prior_snapshot, "pending_writes", None),
                    key_json=key_json,
                    plan_digest=plan_digest,
                    base_revision=base_revision,
                    record=record,
                    input_checkpoint=_is_input_checkpoint(prior_snapshot),
                )
                _validate_state_claim(
                    _checkpoint_channels(prior_snapshot),
                    key_json=key_json,
                    plan_digest=plan_digest,
                    base_revision=base_revision,
                    record=record,
                )

            if record.phase == "PLANNED":
                _validate_new_dispatch_state(stored.bundle, plan, attempt)
                _require_adapter_eligible(plan.request, adapter)
                if cancellation.is_set():
                    return OfflineRunObservation(
                        key=key,
                        status="CANCELLED_BEFORE_DISPATCH",
                        graph_checkpoint_id=_checkpoint_id(prior_snapshot),
                    )

            if _is_completed_receipt_checkpoint(prior_snapshot, record, prior_state):
                final_state = (
                    prior_state if prior_state is not None else await app.aget_state(config)
                )
                effective_values = getattr(final_state, "values", None)
                if getattr(final_state, "next", ()) or getattr(
                    prior_snapshot, "pending_writes", None
                ):
                    raise OfflineRunInconsistent("receipt checkpoint is not fully completed")
                graph_checkpoint_id = _checkpoint_id(prior_snapshot)
                if graph_checkpoint_id is None:
                    raise OfflineRunInconsistent("completed graph checkpoint has no saver ID")
                return await self._project_receipt(
                    plan,
                    record,
                    effective_values,
                    graph_checkpoint_id,
                    base_revision,
                )

            if record.phase == "DISPATCHED" and record.receipt is None:
                if _is_completed_wait_checkpoint(prior_snapshot, prior_state):
                    graph_checkpoint_id = _checkpoint_id(prior_snapshot)
                    return OfflineRunObservation(
                        key=key,
                        status="NEEDS_RECONCILIATION",
                        graph_checkpoint_id=graph_checkpoint_id,
                    )

            graph_input: _GraphState = {
                "invocation_key": key_json,
                "plan_digest": plan_digest,
                "projection_base_revision": base_revision,
            }
            has_pending_work = _has_pending_work(prior_snapshot, prior_state)
            if prior_snapshot is not None and has_pending_work:
                invocation_result = await app.ainvoke(None, config, durability="sync")
            else:
                invocation_result = await app.ainvoke(graph_input, config, durability="sync")

            _validate_state_claim(
                invocation_result,
                key_json=key_json,
                plan_digest=plan_digest,
                base_revision=base_revision,
                record=await _call(self.invocation_store.get_invocation, key),
            )
            final_snapshot = await saver.aget_tuple(config)
            if final_snapshot is None:
                raise OfflineRunInconsistent("graph invocation did not persist a checkpoint")
            final_state = await app.aget_state(config)
            final_record = await _call(self.invocation_store.get_invocation, key)
            _validate_state_claim(
                _checkpoint_channels(final_snapshot),
                key_json=key_json,
                plan_digest=plan_digest,
                base_revision=base_revision,
                record=final_record,
            )
            _validate_state_claim(
                getattr(final_state, "values", None),
                key_json=key_json,
                plan_digest=plan_digest,
                base_revision=base_revision,
                record=final_record,
            )
            _validate_pending_claims(
                getattr(final_snapshot, "pending_writes", None),
                key_json=key_json,
                plan_digest=plan_digest,
                base_revision=base_revision,
                record=final_record,
            )
            if getattr(final_state, "next", ()):
                raise OfflineRunInconsistent("graph still has pending node work")
            if getattr(final_snapshot, "pending_writes", None):
                raise OfflineRunInconsistent("graph still has pending node writes")
            graph_checkpoint_id = _checkpoint_id(final_snapshot)
            if graph_checkpoint_id is None:
                raise OfflineRunInconsistent("final graph checkpoint has no saver ID")

            if final_record is None:
                raise OfflineRunInconsistent("invocation journal record disappeared")
            if final_record.receipt is None:
                status = _state_status(getattr(final_state, "values", None))
                if status == "NEEDS_RECONCILIATION":
                    return OfflineRunObservation(
                        key=key,
                        status="NEEDS_RECONCILIATION",
                        graph_checkpoint_id=graph_checkpoint_id,
                    )
                if status == "CANCELLED_BEFORE_DISPATCH":
                    return OfflineRunObservation(
                        key=key,
                        status="CANCELLED_BEFORE_DISPATCH",
                        graph_checkpoint_id=graph_checkpoint_id,
                    )
                raise OfflineRunInconsistent("graph completed without a retained response")

            return await self._project_receipt(
                plan,
                final_record,
                getattr(final_state, "values", None),
                graph_checkpoint_id,
                base_revision,
            )

    async def _project_receipt(
        self,
        plan: ProviderInvocationPlan,
        record: ProviderInvocationRecord,
        effective_state: object,
        graph_checkpoint_id: str,
        base_revision: int,
    ) -> OfflineRunObservation:
        receipt = record.receipt
        if receipt is None:
            raise OfflineRunInconsistent("receipt checkpoint has no retained journal response")
        if _state_status(effective_state) != "RECEIVED":
            raise OfflineRunInconsistent(
                "effective graph state does not claim the retained receipt"
            )
        if _state_receipt_fingerprint(effective_state) != receipt.fingerprint:
            raise OfflineRunInconsistent("effective graph state has a conflicting receipt identity")
        checkpoint_ref = encode_checkpoint_ref(graph_checkpoint_id)
        latest = await _call(self.execution_store.get_run_bundle, plan.key.scope)
        if latest is None:
            raise OfflineRunInconsistent("Run bundle disappeared before checkpoint projection")
        if latest.bundle.run.checkpoint_ref is not None:
            if latest.bundle.run.checkpoint_ref != checkpoint_ref:
                raise OfflineRunInconsistent("Run checkpoint projection conflicts with graph state")
            stored_revision = latest.storage_revision
            return OfflineRunObservation(
                key=plan.key,
                status="RECEIVED",
                receipt=receipt,
                graph_checkpoint_id=graph_checkpoint_id,
                checkpoint_ref=checkpoint_ref,
                storage_revision=stored_revision,
            )

        if latest.storage_revision != base_revision:
            raise OfflineRunInconsistent("Run head changed since graph input was pinned")
        bundle_data = latest.bundle.model_dump(mode="python")
        run_data = dict(bundle_data["run"])
        run_data["checkpoint_ref"] = checkpoint_ref
        bundle_data["run"] = run_data
        updated_bundle = ExecutionBundle.model_validate(bundle_data)
        _verify_checkpoint_only_projection(latest.bundle, updated_bundle)
        write_id = _projection_write_id(plan.key, graph_checkpoint_id)
        request = ExecutionWriteRequest(
            write_id=write_id,
            bundle=updated_bundle,
            expected_revision=base_revision,
        )
        try:
            write_receipt = await _call(self.execution_store.write_run_bundle, request)
        except ExecutionStoreConflict as error:
            raise OfflineRunInconsistent(
                "Run checkpoint projection compare-and-swap conflicted"
            ) from error
        validate_execution_write_receipt(request, write_receipt)
        if write_receipt.stored.bundle.run.checkpoint_ref != checkpoint_ref:
            raise OfflineRunInconsistent(
                "stored Run projection does not match the graph checkpoint"
            )
        return OfflineRunObservation(
            key=plan.key,
            status="RECEIVED",
            receipt=receipt,
            graph_checkpoint_id=graph_checkpoint_id,
            checkpoint_ref=checkpoint_ref,
            storage_revision=write_receipt.stored.storage_revision,
            projection_committed_at=write_receipt.committed_at,
        )


def _build_graph(
    plan: ProviderInvocationPlan,
    key_json: str,
    plan_digest: str,
    base_revision: int,
    adapter: ProviderAdapter | None,
    configuration_store: SQLiteConfigurationStore,
    execution_store: SQLiteExecutionStore,
    invocation_store: SQLiteProviderInvocationStore,
    authorizer: ActionAuthorizer | None,
    cancellation: asyncio.Event,
) -> StateGraph[_GraphState, _GraphState, _GraphState, _GraphState]:
    graph: StateGraph[_GraphState, _GraphState, _GraphState, _GraphState] = StateGraph(_GraphState)

    async def invoke_provider(state: _GraphState) -> _GraphState:
        _validate_node_input(
            state,
            key_json=key_json,
            plan_digest=plan_digest,
            base_revision=base_revision,
        )
        record = await _call(invocation_store.get_invocation, plan.key)
        if record is None or record.plan != plan:
            raise OfflineRunInconsistent("registered invocation plan disappeared or changed")
        if record.receipt is not None:
            return _node_output(
                key_json,
                plan_digest,
                base_revision,
                "RECEIVED",
                record.receipt.fingerprint,
            )
        if record.phase == "DISPATCHED":
            return _node_output(
                key_json,
                plan_digest,
                base_revision,
                "NEEDS_RECONCILIATION",
            )
        if record.phase != "PLANNED":
            raise OfflineRunInconsistent("invocation phase is unsupported")
        _require_adapter_eligible(plan.request, adapter)
        if cancellation.is_set():
            return _node_output(
                key_json,
                plan_digest,
                base_revision,
                "CANCELLED_BEFORE_DISPATCH",
            )
        if adapter is None:
            raise AdapterEligibilityError("a supported test-only adapter is required for dispatch")

        snapshot = await _call(
            configuration_store.get_snapshot,
            plan.request.scope.project_id,
            plan.request.snapshot_id,
        )
        if snapshot is None:
            raise OfflineRunInconsistent("pinned configuration snapshot disappeared")
        current = await _call(execution_store.get_run_bundle, plan.key.scope)
        if current is None:
            raise OfflineRunInconsistent("Run bundle disappeared before provider dispatch")
        if current.storage_revision != base_revision:
            raise OfflineRunInconsistent("Run head changed before provider dispatch")
        current_attempt = _require_single_attempt(current.bundle, plan)
        _validate_new_dispatch_state(current.bundle, plan, current_attempt)
        if cancellation.is_set():
            return _node_output(
                key_json,
                plan_digest,
                base_revision,
                "CANCELLED_BEFORE_DISPATCH",
            )
        await _call(invocation_store.mark_dispatched, plan.key)
        response = await adapter.execute(
            plan.request,
            snapshot,
            current_attempt,
            cancellation=cancellation,
            authorizer=authorizer,
            actions=plan.actions,
        )
        receipt = await _call(invocation_store.record_response, plan.key, response)
        return _node_output(
            key_json,
            plan_digest,
            base_revision,
            "RECEIVED",
            receipt.fingerprint,
        )

    graph.add_node("invoke_provider", invoke_provider)
    graph.add_edge(START, "invoke_provider")
    graph.add_edge("invoke_provider", END)
    return graph


def _node_output(
    key_json: str,
    plan_digest: str,
    base_revision: int,
    status: RunStatus,
    receipt_fingerprint: str | None = None,
) -> _GraphState:
    output: _GraphState = {
        "invocation_key": key_json,
        "plan_digest": plan_digest,
        "projection_base_revision": base_revision,
        "status": status,
    }
    if receipt_fingerprint is not None:
        output["receipt_fingerprint"] = receipt_fingerprint
    return output


def _validate_node_input(
    state: _GraphState,
    *,
    key_json: str,
    plan_digest: str,
    base_revision: int,
) -> None:
    if (
        state.get("invocation_key") != key_json
        or state.get("plan_digest") != plan_digest
        or type(state.get("projection_base_revision")) is not int
        or state.get("projection_base_revision") != base_revision
    ):
        raise OfflineRunInconsistent("graph node input does not match the pinned plan identity")


def _require_adapter_eligible(
    request: ProviderExecutionRequest, adapter: ProviderAdapter | None
) -> None:
    if adapter is None:
        raise AdapterEligibilityError("a supported test-only adapter is required for dispatch")
    try:
        capabilities = adapter.capabilities
    except Exception as error:
        raise AdapterEligibilityError("adapter capabilities could not be read") from error
    if capabilities.provider != request.provider:
        raise AdapterEligibilityError("adapter provider identity does not match the pinned request")
    supported = [item for item in capabilities.capabilities if item.status == "SUPPORTED"]
    if not supported:
        raise AdapterEligibilityError("adapter has no supported test-only capability")
    for declaration in supported:
        evidence = declaration.evidence
        if evidence is None or evidence.source != "TEST" or evidence.test_only is not True:
            raise AdapterEligibilityError("supported adapter capability lacks test-only evidence")
    by_id = {item.capability_id: item for item in capabilities.capabilities}
    for capability_id in request.required_capability_ids:
        required_declaration = by_id.get(capability_id)
        if required_declaration is None or required_declaration.status != "SUPPORTED":
            raise AdapterEligibilityError("a required adapter capability is not supported")
        evidence = required_declaration.evidence
        if evidence is None or evidence.source != "TEST" or evidence.test_only is not True:
            raise AdapterEligibilityError("a required capability lacks test-only evidence")


def _require_single_attempt(bundle: ExecutionBundle, plan: ProviderInvocationPlan) -> AttemptRecord:
    if bundle.run.scope != plan.request.scope:
        raise UnsupportedFixtureState("provider plan belongs to another Run")
    if len(bundle.attempts) != 1:
        raise UnsupportedFixtureState("offline graph bridge requires exactly one stored Attempt")
    attempt = bundle.attempts[0]
    try:
        validate_request_lineage(plan.request, bundle.snapshot, attempt)
    except (ValueError, TypeError) as error:
        raise UnsupportedFixtureState("provider plan does not match the stored Attempt") from error
    action_ids = {item.intent.action_id: item.intent for item in bundle.actions}
    if any(action_ids.get(item.action_id) != item for item in plan.actions):
        raise UnsupportedFixtureState("provider plan contains an unjournaled ActionIntent")
    return attempt


def _validate_new_dispatch_state(
    bundle: ExecutionBundle, plan: ProviderInvocationPlan, attempt: AttemptRecord
) -> None:
    terminal = {"COMPLETED", "FAILED", "CANCELLED"}
    if (
        bundle.task.state in terminal
        or bundle.task.finished_at is not None
        or bundle.run.state in terminal
        or bundle.run.finished_at is not None
    ):
        raise UnsupportedFixtureState("terminal or finished Task/Run cannot start a new dispatch")
    step = next(item for item in bundle.steps if item.step_id == attempt.step_id)
    if step.state in terminal or step.finished_at is not None:
        raise UnsupportedFixtureState("terminal or finished Step cannot start a new dispatch")
    _validate_new_dispatch_state_from_attempt(attempt)
    action_ids = {item.action_id for item in plan.actions}
    for action in bundle.actions:
        if action.intent.action_id in action_ids and action.outcome != "PLANNED":
            raise UnsupportedFixtureState("non-planned action cannot be dispatched again")


def _validate_new_dispatch_state_from_attempt(attempt: AttemptRecord) -> None:
    if attempt.outcome not in {"PENDING", "RUNNING"} or attempt.finished_at is not None:
        raise UnsupportedFixtureState("Attempt is not in a dispatchable fixture state")


def _graph_config(key: ProviderInvocationKey) -> RunnableConfig:
    digest = _digest_json(key.model_dump(mode="json"))
    return {
        "configurable": {
            "thread_id": f"offline-run-v1-{digest}",
            "checkpoint_ns": "",
        }
    }


def _checkpoint_channels(snapshot: object) -> dict[str, object]:
    checkpoint = getattr(snapshot, "checkpoint", None)
    if not isinstance(checkpoint, dict):
        raise OfflineRunInconsistent("saver returned a malformed checkpoint")
    channels = checkpoint.get("channel_values")
    if not isinstance(channels, dict):
        raise OfflineRunInconsistent("checkpoint has malformed channel values")
    channel_values = cast(dict[str, object], channels)
    normalized: dict[str, object] = {}
    input_values = channel_values.get("__start__")
    if "__start__" in channel_values:
        if not isinstance(input_values, dict):
            raise OfflineRunInconsistent("checkpoint start input is malformed")
        allowed_input = {
            "invocation_key",
            "plan_digest",
            "projection_base_revision",
        }
        if set(input_values) != allowed_input:
            raise OfflineRunInconsistent("checkpoint start input has unsupported fields")
        normalized.update(cast(dict[str, object], input_values))

    allowed_state = {
        "invocation_key",
        "plan_digest",
        "projection_base_revision",
        "status",
        "receipt_fingerprint",
    }
    for channel, value in channel_values.items():
        if channel == "__start__":
            continue
        if channel == "branch:to:invoke_provider":
            if value is not None:
                raise OfflineRunInconsistent("checkpoint has malformed graph routing state")
            continue
        if channel not in allowed_state:
            raise OfflineRunInconsistent("checkpoint contains an unsupported state field")
        if channel in normalized and normalized[channel] != value:
            raise OfflineRunInconsistent("checkpoint repeats an identity with conflicting values")
        normalized[channel] = value
    return normalized


def _is_input_checkpoint(snapshot: object) -> bool:
    checkpoint = getattr(snapshot, "checkpoint", None)
    if not isinstance(checkpoint, dict):
        return False
    channels = checkpoint.get("channel_values")
    return isinstance(channels, dict) and "__start__" in channels


def _checkpoint_id(snapshot: object | None) -> str | None:
    if snapshot is None:
        return None
    config = getattr(snapshot, "config", None)
    if not isinstance(config, dict):
        raise OfflineRunInconsistent("saver checkpoint configuration is malformed")
    configurable = config.get("configurable")
    if not isinstance(configurable, dict):
        raise OfflineRunInconsistent("saver checkpoint identity is missing")
    checkpoint_id = configurable.get("checkpoint_id")
    return checkpoint_id if isinstance(checkpoint_id, str) and checkpoint_id else None


def _validate_identity_channels(
    channels: object,
    *,
    key_json: str,
    plan_digest: str,
    expected_revision: int | None,
) -> int:
    if not isinstance(channels, dict):
        raise OfflineRunInconsistent("checkpoint state is not a mapping")
    allowed = {
        "invocation_key",
        "plan_digest",
        "projection_base_revision",
        "status",
        "receipt_fingerprint",
    }
    if set(channels) - allowed:
        raise OfflineRunInconsistent("checkpoint contains an unsupported state field")
    stored_key = channels.get("invocation_key")
    if not isinstance(stored_key, str):
        raise OfflineRunInconsistent("checkpoint invocation key is missing")
    try:
        parsed_key = ProviderInvocationKey.model_validate_json(stored_key)
    except (ValidationError, ValueError, TypeError) as error:
        raise OfflineRunInconsistent("checkpoint invocation key is malformed") from error
    if parsed_key != ProviderInvocationKey.model_validate_json(key_json) or stored_key != key_json:
        raise OfflineRunInconsistent("checkpoint belongs to another invocation key")
    if channels.get("plan_digest") != plan_digest:
        raise OfflineRunInconsistent("checkpoint plan digest differs from the complete plan")
    base_revision = channels.get("projection_base_revision")
    if type(base_revision) is not int or base_revision < 1:
        raise OfflineRunInconsistent("checkpoint projection revision is malformed")
    if expected_revision is not None and base_revision != expected_revision:
        raise OfflineRunInconsistent("checkpoint projection revision changed")
    return base_revision


def _validate_state_claim(
    state: object,
    *,
    key_json: str,
    plan_digest: str,
    base_revision: int,
    record: ProviderInvocationRecord | None,
) -> None:
    if state is None:
        return
    if not isinstance(state, dict):
        raise OfflineRunInconsistent("graph state claim is malformed")
    if not state:
        return
    _validate_identity_channels(
        state,
        key_json=key_json,
        plan_digest=plan_digest,
        expected_revision=base_revision,
    )
    status = state.get("status")
    receipt_fingerprint = state.get("receipt_fingerprint")
    _validate_receipt_claim(status, receipt_fingerprint, record)


def _validate_receipt_claim(
    status: object,
    receipt_fingerprint: object,
    record: ProviderInvocationRecord | None,
) -> None:
    if status is None and receipt_fingerprint is None:
        return
    if not isinstance(status, str) or status not in {
        "RECEIVED",
        "NEEDS_RECONCILIATION",
        "CANCELLED_BEFORE_DISPATCH",
    }:
        raise OfflineRunInconsistent("graph contains an unsupported response status")
    if status == "RECEIVED":
        if (
            record is None
            or record.receipt is None
            or not isinstance(receipt_fingerprint, str)
            or receipt_fingerprint != record.receipt.fingerprint
        ):
            raise OfflineRunInconsistent("graph receipt claim has no exact retained response")
    elif receipt_fingerprint is not None:
        raise OfflineRunInconsistent("unresolved graph state cannot claim a receipt")
    elif status == "NEEDS_RECONCILIATION":
        if record is None or record.phase != "DISPATCHED" or record.receipt is not None:
            raise OfflineRunInconsistent("reconciliation status conflicts with invocation journal")
    elif record is None or record.phase != "PLANNED" or record.receipt is not None:
        raise OfflineRunInconsistent("pre-dispatch cancellation conflicts with invocation journal")


def _validate_pending_claims(
    pending_writes: object,
    *,
    key_json: str,
    plan_digest: str,
    base_revision: int,
    record: ProviderInvocationRecord | None,
    input_checkpoint: bool = False,
) -> None:
    if pending_writes is None:
        return
    if not isinstance(pending_writes, (list, tuple)):
        raise OfflineRunInconsistent("saver pending writes are malformed")
    claims: dict[str, dict[str, object]] = defaultdict(dict)
    claim_channels = {
        "invocation_key",
        "plan_digest",
        "projection_base_revision",
        "status",
        "receipt_fingerprint",
    }
    input_channels = {
        "invocation_key",
        "plan_digest",
        "projection_base_revision",
    }
    for pending in pending_writes:
        if not isinstance(pending, (tuple, list)) or len(pending) < 3:
            raise OfflineRunInconsistent("saver pending write is malformed")
        task_id, channel, value = pending[:3]
        if not isinstance(channel, str):
            raise OfflineRunInconsistent("pending graph channel is malformed")
        if channel == "branch:to:invoke_provider":
            if value is not None:
                raise OfflineRunInconsistent("pending graph routing state is malformed")
            continue
        if channel not in claim_channels:
            raise OfflineRunInconsistent("pending graph output contains an unsupported channel")
        if not isinstance(task_id, str) or not task_id:
            raise OfflineRunInconsistent("pending graph output has no node identity")
        claim = claims[task_id]
        if channel in claim:
            raise OfflineRunInconsistent("pending graph output repeats a state channel")
        if channel == "invocation_key":
            claim["invocation_key"] = value
        elif channel == "plan_digest":
            claim["plan_digest"] = value
        elif channel == "projection_base_revision":
            claim["projection_base_revision"] = value
        elif channel == "status":
            claim["status"] = value
        else:
            claim["receipt_fingerprint"] = value

    for claim in claims.values():
        if input_checkpoint and set(claim) == input_channels:
            _validate_identity_channels(
                claim,
                key_json=key_json,
                plan_digest=plan_digest,
                expected_revision=base_revision,
            )
            continue
        required = {
            "invocation_key",
            "plan_digest",
            "projection_base_revision",
            "status",
        }
        if not required.issubset(claim):
            raise OfflineRunInconsistent("pending node output has incomplete graph identity")
        _validate_identity_channels(
            claim,
            key_json=key_json,
            plan_digest=plan_digest,
            expected_revision=base_revision,
        )
        _validate_receipt_claim(claim.get("status"), claim.get("receipt_fingerprint"), record)


async def _validate_projected_checkpoint(
    checkpoint_ref: str | None,
    latest_snapshot: object,
    saver: AsyncSqliteSaver,
    base_config: RunnableConfig,
    *,
    key_json: str,
    plan_digest: str,
    base_revision: int,
    record: ProviderInvocationRecord | None,
) -> None:
    if checkpoint_ref is None:
        return
    try:
        checkpoint_id = decode_checkpoint_ref(checkpoint_ref)
    except ValueError as error:
        raise OfflineRunInconsistent("Run checkpoint reference has an invalid prefix") from error
    latest_id = _checkpoint_id(latest_snapshot)
    if latest_id != checkpoint_id:
        raise OfflineRunInconsistent(
            "Run checkpoint reference is stale or conflicts with graph head"
        )
    config = _checkpoint_lookup_config(base_config, checkpoint_id)
    pointed_snapshot = await saver.aget_tuple(config)
    if pointed_snapshot is None or _checkpoint_id(pointed_snapshot) != checkpoint_id:
        raise OfflineRunInconsistent("Run checkpoint reference does not resolve to saver state")
    _validate_identity_channels(
        _checkpoint_channels(pointed_snapshot),
        key_json=key_json,
        plan_digest=plan_digest,
        expected_revision=base_revision,
    )
    _validate_state_claim(
        _checkpoint_channels(pointed_snapshot),
        key_json=key_json,
        plan_digest=plan_digest,
        base_revision=base_revision,
        record=record,
    )
    pointed_channels = _checkpoint_channels(pointed_snapshot)
    if (
        pointed_channels.get("status") != "RECEIVED"
        or record is None
        or record.receipt is None
        or pointed_channels.get("receipt_fingerprint") != record.receipt.fingerprint
        or getattr(pointed_snapshot, "pending_writes", None)
    ):
        raise OfflineRunInconsistent(
            "Run checkpoint reference does not resolve to a completed receipt"
        )


def _checkpoint_lookup_config(config: RunnableConfig, checkpoint_id: str) -> RunnableConfig:
    current = config.get("configurable")
    if not isinstance(current, dict):
        raise OfflineRunInconsistent("graph configuration is malformed")
    return {"configurable": {**current, "checkpoint_id": checkpoint_id}}


def _is_completed_receipt_checkpoint(
    snapshot: object | None, record: ProviderInvocationRecord, state: object | None
) -> bool:
    if snapshot is None or record.receipt is None:
        return False
    channels = _checkpoint_channels(snapshot)
    if channels.get("status") != "RECEIVED":
        return False
    if channels.get("receipt_fingerprint") != record.receipt.fingerprint:
        raise OfflineRunInconsistent("completed checkpoint receipt differs from journal")
    return not getattr(state, "next", ()) and not getattr(snapshot, "pending_writes", None)


def _is_completed_wait_checkpoint(snapshot: object | None, state: object | None) -> bool:
    if snapshot is None:
        return False
    channels = _checkpoint_channels(snapshot)
    return (
        channels.get("status") == "NEEDS_RECONCILIATION"
        and not getattr(state, "next", ())
        and not getattr(snapshot, "pending_writes", None)
    )


def _has_pending_work(snapshot: object | None, state: object | None) -> bool:
    if snapshot is None:
        return False
    return bool(getattr(snapshot, "pending_writes", None) or getattr(state, "next", ()))


def _state_status(state: object) -> RunStatus | None:
    if not isinstance(state, dict):
        return None
    value = state.get("status")
    if value in {"RECEIVED", "NEEDS_RECONCILIATION", "CANCELLED_BEFORE_DISPATCH"}:
        return cast(RunStatus, value)
    return None


def _state_receipt_fingerprint(state: object) -> str | None:
    if not isinstance(state, dict):
        return None
    value = state.get("receipt_fingerprint")
    return value if isinstance(value, str) else None


def _verify_checkpoint_only_projection(original: ExecutionBundle, updated: ExecutionBundle) -> None:
    original_data = original.model_dump(mode="python")
    updated_data = updated.model_dump(mode="python")
    updated_run = dict(updated_data["run"])
    original_run = dict(original_data["run"])
    checkpoint_ref = updated_run.pop("checkpoint_ref")
    original_run.pop("checkpoint_ref")
    updated_data["run"] = updated_run
    original_data["run"] = original_run
    if updated_data != original_data or not isinstance(checkpoint_ref, str):
        raise OfflineRunInconsistent("Run projection changed fields outside checkpoint_ref")


def _projection_write_id(key: ProviderInvocationKey, checkpoint_id: str) -> str:
    payload = {
        "encoding": "agent-harness-offline-run-projection-v1",
        "key": key.model_dump(mode="json"),
        "checkpoint_id": checkpoint_id,
    }
    digest = hashlib.sha256(_canonical_json(payload).encode("ascii")).digest()
    return f"gp.{base64.b32encode(digest).decode('ascii').rstrip('=').lower()}"


def _initialize_graph_format(path: Path, fmt: _GraphFormat = _BRIDGE_GRAPH_FORMAT) -> None:
    connection = sqlite3.connect(path, isolation_level=None)
    try:
        connection.execute("BEGIN IMMEDIATE")
        app_id = connection.execute("PRAGMA application_id").fetchone()[0]
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        objects = _sqlite_objects(connection)
        if app_id == fmt.application_id and version == fmt.version:
            _validate_graph_schema(connection, objects, allow_partial=True, fmt=fmt)
            connection.rollback()
            return
        if app_id != 0 or version != 0 or objects:
            raise UnsupportedStorageFormat(
                "graph database format identity or version is unsupported"
            )
        connection.execute(_GRAPH_META_DDL)
        connection.executemany(
            "INSERT INTO metadata(key, value) VALUES (?, ?)",
            (("format_id", fmt.format_id), ("format_version", str(fmt.version))),
        )
        connection.execute(f"PRAGMA application_id={fmt.application_id}")
        connection.execute(f"PRAGMA user_version={fmt.version}")
        connection.commit()
    except Exception:
        if connection.in_transaction:
            connection.rollback()
        raise
    finally:
        connection.close()


def _validate_graph_file(path: Path, fmt: _GraphFormat = _BRIDGE_GRAPH_FORMAT) -> None:
    if path.is_symlink():
        raise UnsupportedStorageFormat("graph database path must not be a symbolic link")
    if not path.exists():
        raise UnsupportedStorageFormat("owned graph format marker is missing")
    try:
        connection = _open_read_only(path)
    except UnsupportedStorageFormat:
        raise
    except sqlite3.DatabaseError as error:
        raise UnsupportedStorageFormat("graph database is not SQLite") from error
    try:
        app_id = connection.execute("PRAGMA application_id").fetchone()[0]
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if app_id != fmt.application_id or version != fmt.version:
            raise UnsupportedStorageFormat("graph database format identity or version changed")
        _validate_graph_schema(connection, _sqlite_objects(connection), allow_partial=True, fmt=fmt)
    except sqlite3.DatabaseError as error:
        raise UnsupportedStorageFormat("graph database schema cannot be read") from error
    finally:
        connection.close()


def _validate_graph_schema(
    connection: sqlite3.Connection,
    objects: set[tuple[str, str]],
    *,
    allow_partial: bool,
    fmt: _GraphFormat = _BRIDGE_GRAPH_FORMAT,
) -> None:
    tables = {name for kind, name in objects if kind == "table"}
    allowed = _GRAPH_ALLOWED_OBJECTS
    if objects - allowed or (not allow_partial and tables != _GRAPH_TABLES):
        raise UnsupportedStorageFormat("graph database schema has unexpected objects")
    if "metadata" not in tables or (not allow_partial and tables != _GRAPH_TABLES):
        raise UnsupportedStorageFormat("graph database schema is incomplete")
    expected_ddl = {
        "metadata": _GRAPH_META_DDL,
        "checkpoints": _CHECKPOINTS_DDL,
        "writes": _WRITES_DDL,
    }
    for table in tables:
        row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        if row is None or _normalized_ddl(row[0]) != _normalized_ddl(expected_ddl[table]):
            raise UnsupportedStorageFormat("graph database table definition is unsupported")
    metadata = dict(connection.execute("SELECT key, value FROM metadata").fetchall())
    if metadata != {"format_id": fmt.format_id, "format_version": str(fmt.version)}:
        raise UnsupportedStorageFormat("graph database metadata is unsupported")


def _preflight_owned_databases(paths: dict[str, Path]) -> None:
    from agent_harness.state import sqlite_configuration, sqlite_execution, sqlite_invocations

    specs = {
        "configuration": (
            sqlite_configuration._FORMAT_APPLICATION_ID,
            sqlite_configuration._FORMAT_VERSION,
            sqlite_configuration._FORMAT_ID,
            sqlite_configuration._TABLES,
            sqlite_configuration._SCHEMA,
        ),
        "execution": (
            sqlite_execution._APPLICATION_ID,
            sqlite_execution._FORMAT_VERSION,
            sqlite_execution._FORMAT_ID,
            sqlite_execution._TABLES,
            sqlite_execution._DDL,
        ),
        "invocations": (
            sqlite_invocations._APPLICATION_ID,
            sqlite_invocations._FORMAT_VERSION,
            sqlite_invocations._FORMAT_ID,
            sqlite_invocations._TABLES,
            sqlite_invocations._DDL,
        ),
    }
    for name, path in paths.items():
        if path.is_symlink():
            raise UnsupportedStorageFormat(f"{name} database path must not be a symbolic link")
        if not path.exists():
            continue
        if not stat.S_ISREG(path.stat().st_mode):
            raise UnsupportedStorageFormat(f"{name} database path is not a regular file")
        if name == "graph":
            _preflight_graph_database(path)
            continue
        application_id, version, format_id, expected_tables, ddl_map = specs[name]
        _preflight_store_database(
            path,
            application_id=application_id,
            version=version,
            format_id=format_id,
            expected_tables=expected_tables,
            ddl_map=ddl_map,
        )


def _preflight_store_database(
    path: Path,
    *,
    application_id: int,
    version: int,
    format_id: str,
    expected_tables: set[str],
    ddl_map: dict[str, str],
) -> None:
    connection = _open_read_only(path)
    try:
        actual_application_id = connection.execute("PRAGMA application_id").fetchone()[0]
        actual_version = connection.execute("PRAGMA user_version").fetchone()[0]
        objects = _sqlite_objects(connection)
        if actual_application_id == 0 and actual_version == 0 and not objects:
            return
        if actual_application_id != application_id or actual_version != version:
            raise UnsupportedStorageFormat(
                "store database format identity or version is unsupported"
            )
        if objects != {("table", table) for table in expected_tables}:
            raise UnsupportedStorageFormat("store database schema has unexpected objects")
        for table, ddl in ddl_map.items():
            row = connection.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()
            if row is None or _normalized_ddl(row[0]) != _normalized_ddl(ddl):
                raise UnsupportedStorageFormat("store database table definition is unsupported")
        metadata = dict(connection.execute("SELECT key, value FROM metadata").fetchall())
        if metadata != {"format_id": format_id, "format_version": str(version)}:
            raise UnsupportedStorageFormat("store database metadata is unsupported")
    except sqlite3.DatabaseError as error:
        raise UnsupportedStorageFormat("store database schema cannot be read") from error
    finally:
        connection.close()


def _preflight_graph_database(path: Path, fmt: _GraphFormat = _BRIDGE_GRAPH_FORMAT) -> None:
    connection = _open_read_only(path)
    try:
        app_id = connection.execute("PRAGMA application_id").fetchone()[0]
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        objects = _sqlite_objects(connection)
        if app_id == 0 and version == 0 and not objects:
            return
        if app_id != fmt.application_id or version != fmt.version:
            raise UnsupportedStorageFormat(
                "graph database format identity or version is unsupported"
            )
        _validate_graph_schema(connection, objects, allow_partial=True, fmt=fmt)
    except sqlite3.DatabaseError as error:
        raise UnsupportedStorageFormat("graph database schema cannot be read") from error
    finally:
        connection.close()


def _sqlite_objects(connection: sqlite3.Connection) -> set[tuple[str, str]]:
    return {
        (row[0], row[1])
        for row in connection.execute(
            "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
        )
    }


def _open_read_only(path: Path) -> sqlite3.Connection:
    try:
        return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, isolation_level=None)
    except sqlite3.DatabaseError as error:
        raise UnsupportedStorageFormat("store path is not a SQLite database") from error


def _normalized_ddl(value: str) -> str:
    return " ".join(value.split()).upper()


def _root_lock(root: Path, name: str = _LOCK_NAME) -> AbstractContextManager[None]:
    @contextmanager
    def acquire() -> Iterator[None]:
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_CLOEXEC", 0)
        flags |= getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(root / name, flags, 0o600)
        except OSError as error:
            raise OfflineRunDriverError("could not open state-root owner lock") from error
        try:
            os.set_inheritable(descriptor, False)
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise OfflineRunDriverError("state-root owner lock is not a regular file")
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise DriverBusyError("another offline Run driver owns this state root") from error
            yield
        finally:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
            finally:
                os.close(descriptor)

    return acquire()


async def _call[T](function: Callable[..., T], *args: object) -> T:
    return cast(T, await asyncio.to_thread(function, *args))


async def _relay_cancellation(source: asyncio.Event, target: asyncio.Event) -> None:
    await source.wait()
    target.set()


async def _drain_owned_task(task: asyncio.Task[object] | asyncio.Task[None]) -> None:
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            continue
        except BaseException:
            break
    if task.done() and not task.cancelled():
        try:
            task.exception()
        except asyncio.CancelledError:
            pass


def _canonical_json(value: object) -> str:
    return json.dumps(
        value, ensure_ascii=True, separators=(",", ":"), sort_keys=True, allow_nan=False
    )


def _digest_json(value: object) -> str:
    return hashlib.sha256(_canonical_json(value).encode("ascii")).hexdigest()


def _is_completed_receipt_checkpoint_for_state(
    channels: object, record: ProviderInvocationRecord | None
) -> bool:
    if not isinstance(channels, dict) or record is None or record.receipt is None:
        return False
    return (
        channels.get("status") == "RECEIVED"
        and channels.get("receipt_fingerprint") == record.receipt.fingerprint
    )
