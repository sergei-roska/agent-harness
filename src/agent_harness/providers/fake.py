"""Explicitly opted-in, in-process fake provider for offline tests only."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any, Literal

from agent_harness.contracts.configuration import ConfigurationSnapshot
from agent_harness.contracts.execution import ActionIntent, ActionRecord, AttemptRecord
from agent_harness.contracts.providers import (
    CapabilityDeclaration,
    CapabilityEvidence,
    CapabilitySet,
    ProviderError,
    ProviderErrorKind,
    ProviderEvent,
    ProviderEventBatch,
    ProviderExecutionRequest,
    ProviderExecutionResult,
    ProviderIdentity,
    ProviderObservationEvidence,
    ProviderProgressPayload,
    ProviderTerminalPayload,
    QuotaObservation,
    validate_request_capabilities,
    validate_request_lineage,
)
from agent_harness.providers.base import (
    ActionAuthorizer,
    ActionPolicyDecision,
    DispatchAmbiguous,
    DispatchHandoffResult,
    DispatchNotStarted,
    DispatchSubmit,
    PolicyDenialKind,
    ProviderAdapterResult,
)

FakeScenario = Literal[
    "SUCCESS",
    "AUTHENTICATION",
    "VERIFIED_QUOTA",
    "TRANSIENT_FAILURE",
    "TIMEOUT",
    "CANCELLATION",
    "UNKNOWN_OUTCOME",
]


class FakeProviderAdapter:
    """Deterministic fake implementation; construction requires test-only opt-in."""

    identity = ProviderIdentity(
        provider_id="provider.fake",
        adapter_id="adapter.fake",
        adapter_version="1.0.0-fixture.1",
    )

    def __init__(
        self,
        *,
        fixture_test_only: bool = False,
        scenario: FakeScenario = "SUCCESS",
        execution_gate: asyncio.Event | None = None,
    ) -> None:
        if fixture_test_only is not True:
            raise ValueError("FakeProviderAdapter requires fixture_test_only=True")
        if scenario not in {
            "SUCCESS",
            "AUTHENTICATION",
            "VERIFIED_QUOTA",
            "TRANSIENT_FAILURE",
            "TIMEOUT",
            "CANCELLATION",
            "UNKNOWN_OUTCOME",
        }:
            raise ValueError("scenario must be a supported fake fixture scenario")
        self._scenario = scenario
        self.execution_gate = execution_gate
        self.effect_calls = 0
        self._effects: list[str] = []
        self._capabilities = CapabilitySet(
            provider=self.identity,
            capabilities=(
                CapabilityDeclaration(
                    capability_id="execution.fake_fixture",
                    status="SUPPORTED",
                    evidence=CapabilityEvidence(
                        source="TEST",
                        reference="fake adapter fixture v1",
                        observed_at=datetime.now(UTC),
                        test_only=True,
                    ),
                ),
            ),
        )

    @property
    def capabilities(self) -> CapabilitySet:
        return self._capabilities

    @property
    def scenario(self) -> FakeScenario:
        return self._scenario

    async def execute(
        self,
        request: ProviderExecutionRequest,
        snapshot: ConfigurationSnapshot,
        attempt: AttemptRecord,
        *,
        cancellation: asyncio.Event | None = None,
        authorizer: ActionAuthorizer | None = None,
        actions: tuple[ActionIntent, ...] = (),
        dispatch_handoff: DispatchSubmit | None = None,
    ) -> ProviderAdapterResult:
        """Run one local fixture. Caller task cancellation is propagated after cleanup."""
        now = datetime.now(UTC)
        try:
            validate_request_lineage(request, snapshot, attempt)
            self._validate_actions(request, actions)
        except (ValueError, TypeError) as error:
            return self._result(
                request,
                "FAILED",
                "INVALID_REQUEST",
                str(error),
                now,
                started=False,
            )

        if request.provider != self.identity:
            return self._result(
                request,
                "FAILED",
                "INVALID_REQUEST",
                "request does not identify provider.fake / adapter.fake",
                now,
                started=False,
            )
        try:
            validate_request_capabilities(request, self.capabilities)
        except ValueError as error:
            return self._result(
                request,
                "FAILED",
                "UNSUPPORTED_CAPABILITY",
                str(error),
                now,
                started=False,
            )
        if cancellation is not None and cancellation.is_set():
            return self._result(
                request,
                "CANCELLED",
                "CANCELLATION",
                "fixture cancelled before execution start",
                now,
                started=False,
            )

        if dispatch_handoff is not None:
            receipt = await dispatch_handoff(self._submit_fake_request)
            if receipt.status == "NOT_STARTED":
                raise DispatchNotStarted(receipt.detail)
            if receipt.status != "ACKNOWLEDGED":
                raise DispatchAmbiguous(receipt.detail)

        if self.scenario == "AUTHENTICATION":
            return self._result(
                request,
                "FAILED",
                "AUTHENTICATION",
                "fixture authentication rejected",
                now,
                started=False,
            )
        if self.scenario == "VERIFIED_QUOTA":
            evidence = ProviderObservationEvidence(
                source="TEST_FIXTURE",
                reference="fixture exhausted quota",
                observed_at=now,
                test_only=True,
            )
            quota = QuotaObservation(
                availability="EXHAUSTED",
                observed_at=now,
                quota_evidence=evidence,
            )
            return self._result(
                request,
                "FAILED",
                "VERIFIED_QUOTA",
                "fixture reports exhausted quota",
                now,
                started=False,
                quota=quota,
            )

        started = datetime.now(UTC)
        deadline = asyncio.get_running_loop().time() + request.timeout_seconds
        try:
            await self._wait_for_gate(request, cancellation, deadline)
        except TimeoutError:
            return self._result(
                request,
                "FAILED",
                "TIMEOUT",
                "fixture execution gate exceeded request timeout",
                datetime.now(UTC),
                started=True,
                started_at=started,
                effects="NONE",
                process_terminated=True,
            )
        except _FixtureCancelled:
            return self._result(
                request,
                "CANCELLED",
                "CANCELLATION",
                "fixture cancelled while waiting",
                datetime.now(UTC),
                started=True,
                started_at=started,
                effects="NONE",
                process_terminated=True,
            )

        if self.scenario == "CANCELLATION":
            return self._result(
                request,
                "CANCELLED",
                "CANCELLATION",
                "fixture cancellation scenario",
                datetime.now(UTC),
                started=True,
                started_at=started,
                effects="NONE",
            )
        if self.scenario == "TRANSIENT_FAILURE":
            return self._result(
                request,
                "FAILED",
                "TRANSIENT_FAILURE",
                "fixture transient failure",
                datetime.now(UTC),
                started=True,
                started_at=started,
                effects="NONE",
            )
        if self.scenario == "TIMEOUT":
            return self._result(
                request,
                "FAILED",
                "TIMEOUT",
                "fixture timeout scenario",
                datetime.now(UTC),
                started=True,
                started_at=started,
                effects="NONE",
            )
        if self.scenario == "UNKNOWN_OUTCOME":
            return self._result(
                request,
                "UNKNOWN",
                "UNKNOWN_OUTCOME",
                "fixture outcome and effects are unresolved",
                datetime.now(UTC),
                started=True,
                started_at=started,
                effects="UNKNOWN",
                finished=False,
                process_terminated=None,
            )

        action_records: list[ActionRecord] = []
        policy_denials: list[PolicyDenialKind] = []
        for intent in actions:
            decision: ActionPolicyDecision | None = None
            denial: PolicyDenialKind = "POLICY_ABSENT" if authorizer is None else "POLICY_MALFORMED"
            if authorizer is not None:
                try:
                    response = await self._authorize(intent, authorizer, cancellation, deadline)
                    if isinstance(response, ActionPolicyDecision):
                        decision = response
                        denial = (
                            "POLICY_DENIED"
                            if type(response.allowed) is bool
                            else "POLICY_MALFORMED"
                        )
                    else:
                        denial = "POLICY_MALFORMED"
                except TimeoutError:
                    denied_at = datetime.now(UTC)
                    action_records.append(
                        ActionRecord(
                            intent=intent,
                            outcome="FAILED",
                            created_at=denied_at,
                            updated_at=denied_at,
                            finished_at=denied_at,
                        )
                    )
                    return self._result(
                        request,
                        "FAILED",
                        "TIMEOUT",
                        "fixture action policy exceeded request timeout",
                        denied_at,
                        started=True,
                        started_at=started,
                        effects=(
                            "PARTIAL"
                            if any(record.outcome == "SUCCEEDED" for record in action_records)
                            else "NONE"
                        ),
                        actions=tuple(action_records),
                    )
                except _FixtureCancelled:
                    policy_denials.append("POLICY_CANCELLED")
                    cancelled_at = datetime.now(UTC)
                    action_records.append(
                        ActionRecord(
                            intent=intent,
                            outcome="CANCELLED",
                            created_at=cancelled_at,
                            updated_at=cancelled_at,
                            finished_at=cancelled_at,
                        )
                    )
                    return self._cancelled_result(
                        request, started, cancelled_at, tuple(action_records), tuple(policy_denials)
                    )
                except Exception:
                    denial = "POLICY_ERROR"
                    decision = None
            if decision is None or decision.allowed is not True:
                policy_denials.append(denial)
                denied_at = datetime.now(UTC)
                action_records.append(
                    ActionRecord(
                        intent=intent,
                        outcome="FAILED",
                        created_at=denied_at,
                        updated_at=denied_at,
                        finished_at=denied_at,
                    )
                )
                effect_state: Literal["PARTIAL", "NONE"] = (
                    "PARTIAL"
                    if any(record.outcome == "SUCCEEDED" for record in action_records)
                    else "NONE"
                )
                return self._result(
                    request,
                    "FAILED",
                    "PROVIDER_FAILURE",
                    "simulated action denied by live policy",
                    datetime.now(UTC),
                    started=True,
                    started_at=started,
                    effects=effect_state,
                    actions=tuple(action_records),
                    policy_denials=tuple(policy_denials),
                )
            if cancellation is not None and cancellation.is_set():
                policy_denials.append("POLICY_CANCELLED")
                cancelled_at = datetime.now(UTC)
                action_records.append(
                    ActionRecord(
                        intent=intent,
                        outcome="CANCELLED",
                        created_at=cancelled_at,
                        updated_at=cancelled_at,
                        finished_at=cancelled_at,
                    )
                )
                return self._cancelled_result(
                    request, started, cancelled_at, tuple(action_records), tuple(policy_denials)
                )
            self._simulate_effect(intent)
            dispatched = datetime.now(UTC)
            action_records.append(
                ActionRecord(
                    intent=intent,
                    outcome="SUCCEEDED",
                    created_at=dispatched,
                    updated_at=dispatched,
                    dispatched_at=dispatched,
                    finished_at=dispatched,
                )
            )

        return self._result(
            request,
            "SUCCEEDED",
            None,
            None,
            datetime.now(UTC),
            started=True,
            started_at=started,
            effects="COMPLETE" if actions else "NONE",
            actions=tuple(action_records),
        )

    @staticmethod
    async def _submit_fake_request() -> DispatchHandoffResult:
        """The fake handoff boundary is entry to its deterministic local exchange."""
        await asyncio.sleep(0)
        return DispatchHandoffResult(status="ACKNOWLEDGED")

    def _validate_actions(
        self, request: ProviderExecutionRequest, actions: tuple[ActionIntent, ...]
    ) -> None:
        action_ids: set[str] = set()
        for action in actions:
            if (
                action.scope != request.scope
                or action.step_id != request.step_id
                or action.attempt_id != request.attempt_id
                or action.agent_id != request.agent_id
                or action.snapshot_id != request.snapshot_id
            ):
                raise ValueError("simulated ActionIntent binding does not match request")
            if action.action_id in action_ids:
                raise ValueError("simulated ActionIntent IDs must be unique")
            action_ids.add(action.action_id)

    async def _wait_for_gate(
        self,
        request: ProviderExecutionRequest,
        cancellation: asyncio.Event | None,
        deadline: float,
    ) -> None:
        if cancellation is not None and cancellation.is_set():
            raise _FixtureCancelled
        if self.execution_gate is None:
            return
        waits: list[asyncio.Task[bool]] = []
        waits.append(asyncio.create_task(self.execution_gate.wait()))
        if cancellation is not None:
            waits.append(asyncio.create_task(cancellation.wait()))
        if not waits:
            return
        try:
            done, _ = await asyncio.wait(
                waits,
                timeout=max(0.0, deadline - asyncio.get_running_loop().time()),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if cancellation is not None and cancellation.is_set():
                raise _FixtureCancelled
            if not done or asyncio.get_running_loop().time() >= deadline:
                raise TimeoutError
        finally:
            for task in waits:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*waits, return_exceptions=True)

    async def _authorize(
        self,
        intent: ActionIntent,
        authorizer: ActionAuthorizer,
        cancellation: asyncio.Event | None,
        deadline: float,
    ) -> ActionPolicyDecision:
        if cancellation is not None and cancellation.is_set():
            raise _FixtureCancelled
        policy_task: asyncio.Future[ActionPolicyDecision] = asyncio.ensure_future(
            authorizer(intent)
        )
        waits: list[asyncio.Future[Any]] = [policy_task]
        if cancellation is not None:
            waits.append(asyncio.ensure_future(cancellation.wait()))
        try:
            done, _ = await asyncio.wait(
                waits,
                timeout=max(0.0, deadline - asyncio.get_running_loop().time()),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if cancellation is not None and cancellation.is_set():
                raise _FixtureCancelled
            if not done or asyncio.get_running_loop().time() >= deadline:
                raise TimeoutError
            return policy_task.result()
        finally:
            for task in waits:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*waits, return_exceptions=True)

    def _simulate_effect(self, intent: ActionIntent) -> None:
        self.effect_calls += 1
        self._effects.append(intent.fingerprint)

    def _cancelled_result(
        self,
        request: ProviderExecutionRequest,
        started: datetime,
        observed: datetime,
        actions: tuple[ActionRecord, ...],
        policy_denials: tuple[PolicyDenialKind, ...],
    ) -> ProviderAdapterResult:
        return self._result(
            request,
            "CANCELLED",
            "CANCELLATION",
            "fixture cancelled during simulated action policy",
            observed,
            started=True,
            started_at=started,
            effects=(
                "PARTIAL" if any(record.outcome == "SUCCEEDED" for record in actions) else "NONE"
            ),
            actions=actions,
            policy_denials=policy_denials,
        )

    def _result(
        self,
        request: ProviderExecutionRequest,
        outcome: Literal["SUCCEEDED", "FAILED", "CANCELLED", "UNKNOWN"],
        error_kind: ProviderErrorKind | None,
        message: str | None,
        observed: datetime,
        *,
        started: bool,
        started_at: datetime | None = None,
        effects: Literal["NONE", "COMPLETE", "PARTIAL", "UNKNOWN"] = "NONE",
        finished: bool = True,
        process_terminated: bool | None = True,
        quota: QuotaObservation | None = None,
        actions: tuple[ActionRecord, ...] = (),
        policy_denials: tuple[PolicyDenialKind, ...] = (),
    ) -> ProviderAdapterResult:
        error = (
            ProviderError(kind=error_kind, message=message, observed_at=observed)
            if error_kind is not None and message is not None
            else None
        )
        result = ProviderExecutionResult(
            request_id=request.request_id,
            scope=request.scope,
            attempt_id=request.attempt_id,
            outcome=outcome,
            started_at=started_at if started else None,
            finished_at=observed if finished else None,
            observed_at=observed,
            process_terminated=process_terminated,
            effects=effects,
            error=error,
            quota=quota,
        )
        events: list[ProviderEvent] = []
        if started:
            events.append(
                ProviderEvent(
                    request_id=request.request_id,
                    scope=request.scope,
                    attempt_id=request.attempt_id,
                    sequence=0,
                    occurred_at=started_at or observed,
                    payload=ProviderProgressPayload(message="fake fixture started"),
                )
            )
        events.append(
            ProviderEvent(
                request_id=request.request_id,
                scope=request.scope,
                attempt_id=request.attempt_id,
                sequence=len(events),
                occurred_at=observed,
                payload=ProviderTerminalPayload(outcome=outcome),
            )
        )
        return ProviderAdapterResult(
            exchange=ProviderEventBatch(request=request, events=tuple(events), result=result),
            actions=actions,
            policy_denials=policy_denials,
        )


class _FixtureCancelled(Exception):
    """Internal signal for cancellation events, distinct from caller cancellation."""
