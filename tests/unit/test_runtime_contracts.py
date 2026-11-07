from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import TypeAdapter, ValidationError

import agent_harness.contracts as contracts
from agent_harness.contracts import (
    LocalProcessIdentity,
    RuntimeCommand,
    RuntimeCommandRecord,
    RuntimeOwnerIdentity,
    RuntimeOwnerRecord,
)
from agent_harness.contracts.runtime import (
    MAX_RUNTIME_COMMAND_SECONDS,
    MAX_RUNTIME_GENERATION,
    ProviderRecoveryCapsuleDigest,
    RuntimeCommandOperation,
    RuntimeCommandOutcome,
    RuntimeGeneration,
    RuntimeOwnerToken,
    RuntimeState,
)

NOW = datetime(2026, 10, 25, 4, 0, tzinfo=UTC)
BOOT_ID = "00112233-4455-6677-8899-aabbccddeeff"
TOKEN = "a" * 64


def process(**changes: object) -> LocalProcessIdentity:
    return LocalProcessIdentity.model_validate(
        {"boot_id": BOOT_ID, "pid": 1, "start_time_ticks": 0, **changes}
    )


def owner_identity(**changes: object) -> RuntimeOwnerIdentity:
    return RuntimeOwnerIdentity.model_validate(
        {"runtime_id": "runtime.local", "generation": 1, "owner_token": TOKEN, **changes}
    )


def command(
    operation: RuntimeCommandOperation = "START",
    target_generation: int = 0,
    **changes: object,
) -> RuntimeCommand:
    return RuntimeCommand.model_validate(
        {
            "command_id": "command.start",
            "runtime_id": "runtime.local",
            "actor_ref": "actor.operator",
            "operation": operation,
            "target_generation": target_generation,
            "requested_at": NOW,
            "deadline": NOW + timedelta(seconds=60),
            **changes,
        }
    )


def owner_record(state: RuntimeState, **changes: object) -> RuntimeOwnerRecord:
    values: dict[str, object] = {
        "identity": owner_identity(),
        "process": process(),
        "state": state,
        "created_at": NOW,
        "updated_at": NOW,
    }
    if state in ("STOPPED", "FAILED"):
        values["finished_at"] = NOW
    if state in ("FAILED", "RECOVERY_REQUIRED"):
        values["reason"] = "worker ended with an unresolved condition"
    values.update(changes)
    return RuntimeOwnerRecord.model_validate(values)


def command_record(
    operation: RuntimeCommandOperation,
    outcome: RuntimeCommandOutcome,
    *,
    target_generation: int,
    runtime_state: RuntimeState | None = None,
    identity: RuntimeOwnerIdentity | None = None,
    **changes: object,
) -> RuntimeCommandRecord:
    values: dict[str, object] = {
        "command": command(operation, target_generation),
        "outcome": outcome,
        "acknowledged_at": NOW + timedelta(seconds=60),
    }
    if runtime_state is not None:
        values["runtime_state"] = runtime_state
    if identity is not None:
        values["acknowledged_by"] = identity
    if outcome in ("REJECTED", "FAILED", "UNKNOWN"):
        values["reason"] = "request was not completed as requested"
    values.update(changes)
    return RuntimeCommandRecord.model_validate(values)


def test_generation_token_and_process_boundaries_are_strict() -> None:
    assert TypeAdapter(RuntimeGeneration).validate_python(0) == 0
    assert TypeAdapter(RuntimeGeneration).validate_python(MAX_RUNTIME_GENERATION) == (
        MAX_RUNTIME_GENERATION
    )
    assert owner_identity(generation=MAX_RUNTIME_GENERATION).generation == MAX_RUNTIME_GENERATION
    assert process(pid=2**31 - 1, start_time_ticks=2**63 - 1).pid == 2**31 - 1
    assert process(start_time_ticks=0).start_time_ticks == 0
    assert TypeAdapter(RuntimeOwnerToken).validate_python(TOKEN) == TOKEN
    assert TypeAdapter(ProviderRecoveryCapsuleDigest).validate_python("b" * 64) == "b" * 64
    assert owner_record("RUNNING", reason="r" * 1024).reason == "r" * 1024

    for invalid in (True, 1.0, "1", -1, MAX_RUNTIME_GENERATION + 1):
        with pytest.raises(ValidationError):
            TypeAdapter(RuntimeGeneration).validate_python(invalid)
    for invalid_digest in ("A" * 64, "b" * 63, "b" * 65, "b" * 63 + "g"):
        with pytest.raises(ValidationError):
            TypeAdapter(ProviderRecoveryCapsuleDigest).validate_python(invalid_digest)
    for invalid in (True, 0, 2**31, 1.0):
        with pytest.raises(ValidationError):
            process(pid=invalid)
    for invalid in (True, -1, 2**63, 1.0):
        with pytest.raises(ValidationError):
            process(start_time_ticks=invalid)
    for invalid in ("A" * 64, "g" * 64, "a" * 63, "a" * 65, 7):
        with pytest.raises(ValidationError):
            owner_identity(owner_token=invalid)
    for invalid in ("00112233445566778899aabbccddeeff", BOOT_ID.upper(), "runtime.local"):
        with pytest.raises(ValidationError):
            process(boot_id=invalid)


def test_owner_identity_and_lifecycle_states_have_coherent_chronology() -> None:
    for state in ("STARTING", "RUNNING", "STOPPING", "RECOVERY_REQUIRED", "STOPPED", "FAILED"):
        assert owner_record(state).state == state
    assert owner_record(
        "STOPPED",
        finished_at=NOW + timedelta(seconds=1),
        updated_at=NOW + timedelta(seconds=1),
    ).finished_at == NOW + timedelta(seconds=1)

    for changes in (
        {"generation": 0},
        {"generation": True},
        {"runtime_id": "Runtime"},
        {"owner_token": "not-a-token"},
    ):
        with pytest.raises(ValidationError):
            owner_identity(**changes)
    with pytest.raises(ValidationError):
        owner_record("RUNNING", finished_at=NOW)
    with pytest.raises(ValidationError):
        owner_record("STOPPED", finished_at=None)
    with pytest.raises(ValidationError):
        owner_record("STOPPED", finished_at=NOW - timedelta(seconds=1))
    with pytest.raises(ValidationError):
        owner_record("STOPPED", updated_at=NOW - timedelta(seconds=1))
    with pytest.raises(ValidationError):
        owner_record("FAILED", reason=None)
    with pytest.raises(ValidationError):
        owner_record("RECOVERY_REQUIRED", reason=None)
    for reason in ("", " \t\n", "r" * 1025, 5):
        with pytest.raises(ValidationError):
            owner_record("RUNNING", reason=reason)
    for field in ("created_at", "updated_at", "finished_at"):
        with pytest.raises(ValidationError):
            owner_record("STOPPED", **{field: 1_798_000_000})
    unicode_reason = "Reason preserved: \u03c0."
    assert owner_record("RUNNING", reason=unicode_reason).reason == unicode_reason
    offset = timezone(timedelta(hours=3))
    normalized = owner_record(
        "RUNNING",
        created_at=datetime(2026, 10, 25, 7, 0, tzinfo=offset),
        updated_at=datetime(2026, 10, 25, 7, 0, tzinfo=offset),
    )
    assert normalized.created_at == NOW
    assert normalized.created_at.tzinfo is UTC


def test_commands_enforce_operations_generation_and_deadline_edges() -> None:
    assert command(target_generation=0).target_generation == 0
    assert (
        command(
            target_generation=MAX_RUNTIME_GENERATION - 1,
            requested_at=NOW - timedelta(days=2),
            deadline=NOW - timedelta(days=1),
        ).target_generation
        == MAX_RUNTIME_GENERATION - 1
    )
    stop = command("STOP", 1)
    assert stop.operation == "STOP"
    exact_limit = command(deadline=NOW + timedelta(seconds=MAX_RUNTIME_COMMAND_SECONDS))
    assert exact_limit.deadline == NOW + timedelta(seconds=MAX_RUNTIME_COMMAND_SECONDS)
    max_start = command("START", MAX_RUNTIME_GENERATION - 1)
    max_record = command_record(
        "START",
        "SUCCEEDED",
        target_generation=max_start.target_generation,
        runtime_state="RUNNING",
        identity=owner_identity(generation=MAX_RUNTIME_GENERATION),
    )
    assert max_record.acknowledged_by is not None
    assert max_record.acknowledged_by.generation == MAX_RUNTIME_GENERATION

    for changes in (
        {"target_generation": True},
        {"target_generation": -1},
        {"target_generation": MAX_RUNTIME_GENERATION + 1},
        {"target_generation": MAX_RUNTIME_GENERATION},
        {"operation": "RESTART"},
        {"deadline": NOW},
        {"deadline": NOW + timedelta(seconds=MAX_RUNTIME_COMMAND_SECONDS + 1)},
        {"requested_at": 1_798_000_000},
    ):
        with pytest.raises(ValidationError):
            command(**changes)
    with pytest.raises(ValidationError):
        command("STOP", 0)
    with pytest.raises(ValidationError):
        command(actor_ref="not an OpaqueId")
    for field in ("requested_at", "deadline"):
        values: dict[str, object] = {
            "command_id": "command.start",
            "runtime_id": "runtime.local",
            "actor_ref": "actor.operator",
            "operation": "START",
            "target_generation": 0,
            "requested_at": NOW,
            "deadline": NOW + timedelta(seconds=60),
        }
        with pytest.raises(ValidationError):
            RuntimeCommand.model_validate({**values, field: datetime(2026, 10, 25, 4, 0)})
        with pytest.raises(ValidationError):
            RuntimeCommand.model_validate({**values, field: 1_798_000_000})


def test_command_record_outcomes_bind_identity_state_and_operation() -> None:
    assert RuntimeCommandRecord(command=command(), outcome="PENDING").outcome == "PENDING"
    assert (
        command_record(
            "START",
            "SUCCEEDED",
            target_generation=0,
            runtime_state="RUNNING",
            identity=owner_identity(),
        ).outcome
        == "SUCCEEDED"
    )
    stop_identity = owner_identity(generation=2)
    assert (
        command_record(
            "STOP",
            "SUCCEEDED",
            target_generation=2,
            runtime_state="STOPPED",
            identity=stop_identity,
        ).runtime_state
        == "STOPPED"
    )
    late = command_record(
        "START",
        "SUCCEEDED",
        target_generation=0,
        runtime_state="RUNNING",
        identity=owner_identity(),
        acknowledged_at=NOW + timedelta(days=2),
    )
    assert late.acknowledged_at is not None
    assert late.acknowledged_at > late.command.deadline
    assert command_record(
        "START",
        "FAILED",
        target_generation=0,
        runtime_state="FAILED",
        identity=owner_identity(),
    ).reason
    assert command_record("STOP", "REJECTED", target_generation=2).acknowledged_by is None
    assert command_record("STOP", "UNKNOWN", target_generation=2).reason
    max_reason = "r" * 1024
    assert (
        command_record("STOP", "FAILED", target_generation=2, reason=max_reason).reason
        == max_reason
    )

    pending = RuntimeCommandRecord(command=command(), outcome="PENDING")
    pending_values = pending.model_dump(mode="python")
    for field, value in (
        ("acknowledged_by", owner_identity()),
        ("runtime_state", "RUNNING"),
        ("acknowledged_at", NOW),
        ("reason", "pending"),
    ):
        with pytest.raises(ValidationError, match="PENDING records"):
            RuntimeCommandRecord.model_validate({**pending_values, field: value})

    def changed(record: RuntimeCommandRecord, **changes: object) -> dict[str, object]:
        values = record.model_dump(mode="python")
        values.update(changes)
        return values

    wrong_records = (
        (
            changed(
                command_record("STOP", "REJECTED", target_generation=2),
                acknowledged_by=stop_identity,
                runtime_state="STOPPED",
            ),
            "REJECTED records must not claim",
        ),
        (
            changed(command_record("START", "FAILED", target_generation=0), reason=None),
            "require reason",
        ),
        (
            changed(command_record("START", "UNKNOWN", target_generation=0), reason=" \t"),
            "reason must not be blank",
        ),
        (
            changed(command_record("START", "FAILED", target_generation=0), reason="r" * 1025),
            "at most 1024",
        ),
        (
            changed(
                command_record(
                    "START",
                    "SUCCEEDED",
                    target_generation=0,
                    runtime_state="RUNNING",
                    identity=owner_identity(),
                ),
                acknowledged_by=None,
                runtime_state=None,
            ),
            "SUCCEEDED records require",
        ),
        (
            changed(
                command_record(
                    "START",
                    "SUCCEEDED",
                    target_generation=0,
                    runtime_state="RUNNING",
                    identity=owner_identity(),
                ),
                runtime_state=None,
            ),
            "must appear together",
        ),
        (
            changed(
                command_record(
                    "START",
                    "SUCCEEDED",
                    target_generation=0,
                    runtime_state="RUNNING",
                    identity=owner_identity(),
                ),
                runtime_state="STOPPED",
            ),
            "does not match the command operation",
        ),
        (
            changed(
                command_record(
                    "START",
                    "FAILED",
                    target_generation=0,
                    runtime_state="FAILED",
                    identity=owner_identity(),
                ),
                runtime_state="RUNNING",
            ),
            "must not claim the successful operation state",
        ),
        (
            changed(
                command_record(
                    "STOP",
                    "UNKNOWN",
                    target_generation=2,
                    runtime_state="STOPPING",
                    identity=stop_identity,
                ),
                runtime_state="STOPPED",
            ),
            "must not claim the successful operation state",
        ),
        (
            changed(
                command_record(
                    "START",
                    "UNKNOWN",
                    target_generation=0,
                    runtime_state="STARTING",
                    identity=owner_identity(),
                ),
                acknowledged_by=owner_identity(generation=2),
            ),
            "generation does not match",
        ),
        (
            changed(
                command_record(
                    "START",
                    "FAILED",
                    target_generation=0,
                    runtime_state="FAILED",
                    identity=owner_identity(),
                ),
                acknowledged_by=owner_identity(runtime_id="runtime.other"),
            ),
            "must belong to the command Runtime",
        ),
        (
            changed(
                command_record("START", "FAILED", target_generation=0),
                acknowledged_at=NOW - timedelta(seconds=1),
            ),
            "must not precede requested_at",
        ),
    )
    for values, message in wrong_records:
        with pytest.raises(ValidationError, match=message):
            RuntimeCommandRecord.model_validate(values)
    with pytest.raises(ValidationError):
        command_record(
            "STOP",
            "SUCCEEDED",
            target_generation=2,
            runtime_state="STOPPED",
            identity=owner_identity(generation=3),
        )
    with pytest.raises(ValidationError):
        command_record(
            "STOP",
            "FAILED",
            target_generation=2,
            runtime_state="STOPPED",
            identity=stop_identity,
        )


def test_contract_exports_json_schemas_extra_fields_and_nested_immutability() -> None:
    models = (
        process(),
        owner_identity(),
        owner_record("RUNNING"),
        command(),
        RuntimeCommandRecord(command=command(), outcome="PENDING"),
    )
    for model in models:
        restored = type(model).model_validate_json(model.model_dump_json())
        assert restored == model
        assert type(model).model_json_schema()["additionalProperties"] is False
        with pytest.raises(ValidationError):
            type(model).model_validate({**model.model_dump(mode="python"), "unexpected": True})
        with pytest.raises(ValidationError):
            type(model).model_validate({**model.model_dump(mode="python"), "schema_version": 2})

    assert contracts.RuntimeGeneration is RuntimeGeneration
    assert contracts.RuntimeOwnerToken is RuntimeOwnerToken
    assert contracts.RuntimeState is RuntimeState
    assert contracts.RuntimeCommandOperation is RuntimeCommandOperation
    assert contracts.RuntimeCommandOutcome is RuntimeCommandOutcome
    with pytest.raises(ValidationError):
        models[1].generation = 2
    with pytest.raises(ValidationError):
        models[4].command = command("STOP", 1)
    nested_owner = owner_record("RUNNING")
    nested_command = RuntimeCommandRecord(command=command(), outcome="PENDING")
    with pytest.raises(ValidationError):
        nested_owner.identity.generation = 2
    with pytest.raises(ValidationError):
        nested_command.command.command_id = "command.changed"
