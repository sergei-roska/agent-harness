from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fixture_task_specs import LedgerAdapter, make_spec, new_state, run_spec
from pydantic import ValidationError

from agent_harness.contracts.execution import RunScope
from agent_harness.contracts.runtime import RuntimeOwnerIdentity
from agent_harness.core import FixtureTaskObservation
from agent_harness.core.fixture_task import _RUNNER_LOCK_NAME
from agent_harness.core.offline_run import _root_lock
from agent_harness.state.dispatch import (
    FixtureDispatchIntent,
    FixtureDispatchIntentReceipt,
    StoredFixtureDispatchIntent,
)
from agent_harness.state.dispatch_observations import (
    FixtureDispatchObservation,
    FixtureDispatchObservationCursor,
    FixtureDispatchObservationPage,
    FixtureDispatchObservationReceipt,
    FixtureDispatchObservationSummary,
    FixtureRunnerObservationClaim,
)
from agent_harness.state.submissions import FixtureSubmissionReceipt


def _relative_root(runtime_id: str, project_id: str, task_id: str) -> str:
    mapping = {
        "mapping_version": 1,
        "runtime_id": runtime_id,
        "project_id": project_id,
        "task_id": task_id,
    }
    encoded = json.dumps(
        mapping, ensure_ascii=True, allow_nan=False, separators=(",", ":"), sort_keys=True
    ).encode("ascii")
    return f"fixture-tasks-v1/{hashlib.sha256(encoded).hexdigest()}"


def make_original(
    *,
    intent_id: str = "intent.observation",
    runtime_id: str = "runtime.observation",
    submission_id: str = "submission.observation",
    project_id: str = "project.observation",
    task_id: str = "task.observation",
    run_id: str = "run.observation",
    intent_sequence: int = 4,
    recorded_at: datetime | None = None,
    spec_digest: str = "2" * 64,
) -> StoredFixtureDispatchIntent:
    submission = FixtureSubmissionReceipt(
        runtime_id=runtime_id,
        submission_id=submission_id,
        scope=RunScope(project_id=project_id, task_id=task_id, run_id=run_id),
        sequence=3,
        request_sha256="1" * 64,
        recorded_at=datetime(2026, 10, 25, 7, tzinfo=UTC),
    )
    intent = FixtureDispatchIntent(
        test_only=True,
        intent_id=intent_id,
        submission_receipt=submission,
        owner_identity=RuntimeOwnerIdentity(
            runtime_id=runtime_id, generation=2, owner_token="a" * 64
        ),
        control_revision=3,
        start_command_id="command.original",
        requested_at=datetime(2026, 10, 25, 8, tzinfo=UTC),
        spec_sha256=spec_digest,
        history_sha256="3" * 64,
        prepared_project_revision=1,
        snapshot_id="snapshot.original",
        relative_task_root=_relative_root(runtime_id, project_id, task_id),
    )
    receipt = FixtureDispatchIntentReceipt(
        runtime_id=runtime_id,
        intent_id=intent_id,
        submission_id=submission_id,
        scope=submission.scope,
        intent_sha256=intent.intent_sha256,
        sequence=intent_sequence,
        recorded_at=recorded_at or datetime(2026, 10, 25, 8, 30, tzinfo=UTC),
    )
    return StoredFixtureDispatchIntent(intent=intent, receipt=receipt)


def make_observation(
    original: StoredFixtureDispatchIntent | None = None,
    observation_id: str = "observation.one",
    runner: FixtureRunnerObservationClaim | None = None,
    *,
    observer_generation: int = 7,
    observed_at: datetime | str = "2026-10-25T09:00:00Z",
) -> FixtureDispatchObservation:
    retained = original or make_original()
    claim = runner or FixtureRunnerObservationClaim(
        spec_digest=retained.intent.spec_sha256,
        status="CLOSED",
        task_state="COMPLETED",
        task_storage_revision=5,
        run_storage_revision=9,
    )
    observed_value = (
        datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
        if isinstance(observed_at, str)
        else observed_at
    )
    return FixtureDispatchObservation(
        test_only=True,
        observation_id=observation_id,
        original=retained,
        observer_identity=RuntimeOwnerIdentity(
            runtime_id=retained.receipt.runtime_id,
            generation=observer_generation,
            owner_token="b" * 64,
        ),
        control_revision=17,
        start_command_id="command.observer",
        observed_at=observed_value,
        runner_observation=claim,
    )


def test_runner_claim_has_exact_status_revision_and_terminal_shape() -> None:
    busy = FixtureRunnerObservationClaim(spec_digest="2" * 64, status="BUSY")
    waiting = FixtureRunnerObservationClaim(
        spec_digest="2" * 64,
        status="WAITING_RECONCILIATION",
        task_storage_revision=5,
        run_storage_revision=8,
    )
    closed = FixtureRunnerObservationClaim(
        spec_digest="2" * 64,
        status="CLOSED",
        task_state="FAILED",
        task_storage_revision=5,
        run_storage_revision=8,
    )
    cancelled = FixtureRunnerObservationClaim(
        spec_digest="2" * 64,
        status="CANCELLED_BEFORE_DISPATCH",
        task_storage_revision=5,
        run_storage_revision=8,
    )
    assert busy.task_state is None and waiting.task_state is None and cancelled.task_state is None
    assert closed.task_state == "FAILED"
    for values in (
        {"spec_digest": "2" * 64, "status": "BUSY", "task_storage_revision": 1},
        {"spec_digest": "2" * 64, "status": "WAITING_RECONCILIATION"},
        {
            "spec_digest": "2" * 64,
            "status": "CLOSED",
            "task_storage_revision": 1,
            "run_storage_revision": 1,
        },
        {
            "spec_digest": "2" * 64,
            "status": "CLOSED",
            "task_state": "RUNNING",
            "task_storage_revision": 1,
            "run_storage_revision": 1,
        },
        {
            "spec_digest": "2" * 64,
            "status": "BUSY",
            "task_state": None,
            "task_storage_revision": True,
        },
    ):
        with pytest.raises(ValidationError):
            FixtureRunnerObservationClaim.model_validate(values)


def test_observation_hashes_bind_full_original_and_caller_observer() -> None:
    first = make_observation()
    assert first.observer_identity.generation != first.original.intent.owner_identity.generation
    assert first.observer_identity.owner_token != first.original.intent.owner_identity.owner_token
    assert first.observation_sha256 != first.original_sha256
    assert "observation_sha256" not in FixtureDispatchObservation.model_fields
    assert "original_sha256" not in FixtureDispatchObservation.model_fields
    assert "observation_sha256" not in FixtureDispatchObservation.model_json_schema()["properties"]
    changed_receipt = make_original(intent_sequence=5)
    changed = make_observation(changed_receipt)
    assert first.original_sha256 != changed.original_sha256
    assert first.observation_sha256 != changed.observation_sha256
    parsed = FixtureDispatchObservation.model_validate_json(first.model_dump_json())
    assert parsed == first
    assert parsed.observation_sha256 == first.observation_sha256


def test_observation_rejects_invalid_flag_runtime_and_spec_binding() -> None:
    first = make_observation()
    for field, value in (
        ("test_only", 1),
        ("observation_id", "Bad ID"),
        ("control_revision", True),
        ("control_revision", 0),
        ("observed_at", "2026-10-25T09:00:00"),
        ("unknown", "extra"),
    ):
        with pytest.raises(ValidationError):
            FixtureDispatchObservation.model_validate(
                first.model_dump(mode="python") | {field: value}
            )
    with pytest.raises(ValidationError):
        FixtureDispatchObservation.model_validate(
            first.model_dump(mode="python")
            | {
                "observer_identity": {
                    "runtime_id": "runtime.other",
                    "generation": 8,
                    "owner_token": "b" * 64,
                }
            }
        )
    with pytest.raises(ValidationError):
        FixtureDispatchObservation.model_validate(
            first.model_dump(mode="python")
            | {
                "runner_observation": {
                    **first.runner_observation.model_dump(mode="python"),
                    "spec_digest": "4" * 64,
                }
            }
        )


def test_receipt_and_page_validate_original_identity_filter_and_cursor() -> None:
    observation = make_observation()
    receipt = FixtureDispatchObservationReceipt(
        runtime_id="runtime.observation",
        observation_id=observation.observation_id,
        intent_receipt=observation.original.receipt,
        observation_sha256=observation.observation_sha256,
        sequence=1,
        recorded_at=datetime(2026, 10, 25, 9, 1, tzinfo=UTC),
    )
    summary = FixtureDispatchObservationSummary(
        receipt=receipt,
        observer_generation=observation.observer_identity.generation,
        observed_at=observation.observed_at,
        runner_observation=observation.runner_observation,
    )
    cursor = FixtureDispatchObservationCursor(
        runtime_id="runtime.observation",
        intent_id="intent.observation",
        after_sequence=1,
        through_sequence=2,
    )
    page = FixtureDispatchObservationPage(
        runtime_id="runtime.observation",
        intent_id="intent.observation",
        summaries=(summary,),
        through_sequence=2,
        next_cursor=cursor,
    )
    assert page.next_cursor == cursor
    with pytest.raises(ValidationError, match="filter"):
        FixtureDispatchObservationPage(
            runtime_id="runtime.observation",
            intent_id="intent.other",
            summaries=(summary,),
            through_sequence=2,
            next_cursor=None,
        )
    with pytest.raises(ValidationError):
        FixtureDispatchObservationReceipt(
            runtime_id="runtime.other",
            observation_id=observation.observation_id,
            intent_receipt=observation.original.receipt,
            observation_sha256=observation.observation_sha256,
            sequence=1,
            recorded_at=datetime(2026, 10, 25, 9, 1, tzinfo=UTC),
        )


def test_real_runner_returns_interoperate_without_schema_or_duplicate_calls(
    tmp_path: Path,
) -> None:
    spec = make_spec()
    original_schema = FixtureTaskObservation.model_json_schema()

    closed_adapter = LedgerAdapter()
    closed = run_spec(spec, new_state(tmp_path, "closed"), closed_adapter)
    assert closed_adapter.calls == 1 and closed.status == "CLOSED"

    waiting_adapter = LedgerAdapter("UNKNOWN_OUTCOME")
    waiting = run_spec(spec, new_state(tmp_path, "waiting"), waiting_adapter)
    assert waiting_adapter.calls == 1 and waiting.status == "WAITING_RECONCILIATION"

    busy_adapter = LedgerAdapter()
    busy_state = new_state(tmp_path, "busy")
    with _root_lock(busy_state, _RUNNER_LOCK_NAME):
        busy = run_spec(spec, busy_state, busy_adapter)
    assert busy_adapter.calls == 0 and busy.status == "BUSY"

    for actual in (closed, waiting, busy):
        compatible = FixtureRunnerObservationClaim.model_validate_json(actual.model_dump_json())
        assert compatible.model_dump(mode="json") == actual.model_dump(mode="json")
        assert (
            FixtureRunnerObservationClaim.model_fields.keys()
            == FixtureTaskObservation.model_fields.keys()
        )
    assert FixtureTaskObservation.model_json_schema() == original_schema
