"""Run bundle edits the PRODUCT runner makes itself (compare-and-swap, chronology-safe).

The product projection (`product_projection`) owns every Attempt outcome, Step decision and Run
end. This module only adds what exists before them: the Run, a Step, a pending Attempt, and the
live Actions journaled during a turn. Each function returns a new validated bundle; the caller
writes it with one compare-and-swap.
"""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime
from typing import Any

from pydantic import ValidationError

from agent_harness.contracts import (
    ActionIntent,
    ActionRecord,
    ArtifactRecord,
    ConfigurationSnapshot,
    ExecutionBundle,
    RunRecord,
    RunScope,
    StepRecord,
    TaskRecord,
)
from agent_harness.contracts.execution import StepEndReason
from agent_harness.core.product_runner_types import RunnerConflict
from agent_harness.state import ExecutionWriteRequest

_ENCODING = "agent-harness-product-runner-bundle-v1"


def initial_bundle(
    snapshot: ConfigurationSnapshot, task: TaskRecord, scope: RunScope, now: datetime
) -> ExecutionBundle:
    """The Run before any Step: RUNNING, bundled with the PENDING Task copy."""
    stamp = max(now, task.created_at)
    return _validated(
        {
            "snapshot": snapshot.model_dump(mode="python"),
            "task": task.model_copy(update={"updated_at": max(task.updated_at, stamp)}).model_dump(
                mode="python"
            ),
            "run": RunRecord(
                scope=scope,
                snapshot_id=snapshot.snapshot_id,
                state="RUNNING",
                created_at=stamp,
                updated_at=stamp,
            ).model_dump(mode="python"),
        }
    )


def with_step(
    bundle: ExecutionBundle, *, step_id: str, agent_id: str, description: str, now: datetime
) -> ExecutionBundle:
    """Append a PENDING Step for an Agent (the first Step of a Run)."""
    stamp = max(now, bundle.task.updated_at, bundle.run.updated_at)
    data = _dump(bundle)
    step = StepRecord(
        step_id=step_id,
        scope=bundle.run.scope,
        description=description,
        agent_id=agent_id,
        state="PENDING",
        created_at=stamp,
        updated_at=stamp,
    )
    data["steps"] = [*data["steps"], step.model_dump(mode="python")]
    _restamp(data, stamp)
    return _validated(data)


def with_handoff(
    bundle: ExecutionBundle,
    *,
    record: ArtifactRecord,
    step_id: str,
    agent_id: str,
    description: str,
    now: datetime,
) -> ExecutionBundle:
    """Append a handoff ArtifactRecord and exactly one PENDING target Step in one bundle.

    The caller writes the result with a single compare-and-swap, so the record and the Step
    exist together or not at all.
    """
    if any(item.artifact_id == record.artifact_id for item in bundle.artifacts):
        raise RunnerConflict("the handoff artifact is already in the Run")
    if any(item.step_id == step_id for item in bundle.steps):
        raise RunnerConflict("the handoff target Step already exists")
    stamp = max(now, bundle.task.updated_at, bundle.run.updated_at, record.created_at)
    data = _dump(bundle)
    step = StepRecord(
        step_id=step_id,
        scope=bundle.run.scope,
        description=description,
        agent_id=agent_id,
        state="PENDING",
        created_at=stamp,
        updated_at=stamp,
    )
    data["steps"] = [*data["steps"], step.model_dump(mode="python")]
    data["artifacts"] = [*data["artifacts"], record.model_dump(mode="python")]
    _restamp(data, stamp)
    return _validated(data)


def with_attempt(
    bundle: ExecutionBundle,
    *,
    step_id: str,
    attempt_id: str,
    number: int,
    now: datetime,
) -> ExecutionBundle:
    """Append a PENDING Attempt to a Step and move a PENDING Step to RUNNING.

    The Attempt stays PENDING until the product projection sets its outcome and times from the
    retained receipt, so no start time is invented here.
    """
    step = next((item for item in bundle.steps if item.step_id == step_id), None)
    if step is None:
        raise RunnerConflict("the Step of the new Attempt does not exist")
    agent = next(item for item in bundle.snapshot.agents if item.agent_id == step.agent_id)
    stamp = max(now, bundle.task.updated_at, bundle.run.updated_at, step.updated_at)
    data = _dump(bundle)
    attempt = {
        "attempt_id": attempt_id,
        "scope": bundle.run.scope.model_dump(mode="python"),
        "step_id": step_id,
        "agent_id": agent.agent_id,
        "provider_id": agent.provider_id,
        "profile_id": agent.profile_id,
        "attempt_number": number,
        "outcome": "PENDING",
        "created_at": stamp,
        "updated_at": stamp,
    }
    data["attempts"] = [*data["attempts"], attempt]
    for item in data["steps"]:
        if item["step_id"] == step_id:
            if item["state"] == "PENDING":
                item["state"] = "RUNNING"
            item["updated_at"] = max(item["updated_at"], stamp)
    _restamp(data, stamp)
    return _validated(data)


def with_live_actions(
    bundle: ExecutionBundle, attempt_id: str, actions: tuple[tuple[ActionIntent, datetime], ...]
) -> ExecutionBundle:
    """Add journaled live intents (PLANNED, with their creation time) missing from the Run.

    The journal wins: an intent already present is left untouched. Attempt, Step, Run and the
    bundled Task update stamps are raised so every Action fits its Attempt.
    """
    attempt = next((item for item in bundle.attempts if item.attempt_id == attempt_id), None)
    if attempt is None:
        raise RunnerConflict("the Attempt of the live actions does not exist")
    present = {item.intent.action_id: item for item in bundle.actions}
    data = _dump(bundle)
    latest = attempt.updated_at
    added = False
    for intent, created in actions:
        known = present.get(intent.action_id)
        if known is not None:
            if known.intent != intent:
                raise RunnerConflict("a Run Action differs from its journaled intent")
            continue
        stamp = max(created, attempt.created_at)
        record = ActionRecord(intent=intent, created_at=stamp, updated_at=stamp)
        data["actions"] = [*data["actions"], record.model_dump(mode="python")]
        latest = max(latest, stamp)
        added = True
    if not added:
        return bundle
    for item in data["attempts"]:
        if item["attempt_id"] == attempt_id:
            item["updated_at"] = max(item["updated_at"], latest)
    for item in data["steps"]:
        if item["step_id"] == attempt.step_id:
            item["updated_at"] = max(item["updated_at"], latest)
    _restamp(data, latest)
    return _validated(data)


def with_unknown_attempt(
    bundle: ExecutionBundle,
    attempt_id: str,
    actions: tuple[tuple[ActionIntent, datetime], ...],
    now: datetime,
) -> ExecutionBundle:
    """Close an interrupted Attempt as UNKNOWN and copy the journal rows missing from the Run.

    One bundle write (R3, D3): the Attempt becomes UNKNOWN and every journaled intent the Run does
    not hold yet is added with outcome UNKNOWN, its update stamp the restart's time and no
    dispatch or completion stamp (the journal wins; an intent already present is left untouched).
    An already UNKNOWN Attempt only receives the missing rows. A known Attempt is refused.
    """
    attempt = next((item for item in bundle.attempts if item.attempt_id == attempt_id), None)
    if attempt is None:
        raise RunnerConflict("the interrupted Attempt does not exist")
    if attempt.outcome not in {"PENDING", "RUNNING", "UNKNOWN"}:
        raise RunnerConflict("only an unfinished Attempt can be closed as UNKNOWN")
    present = {item.intent.action_id: item for item in bundle.actions}
    data = _dump(bundle)
    latest = attempt.updated_at
    changed = attempt.outcome != "UNKNOWN"
    for intent, recorded in actions:
        known = present.get(intent.action_id)
        if known is not None:
            if known.intent != intent:
                raise RunnerConflict("a Run Action differs from its journaled intent")
            continue
        created = max(recorded, attempt.created_at)
        stamp = max(now, created)
        record = ActionRecord(
            intent=intent, outcome="UNKNOWN", created_at=created, updated_at=stamp
        )
        data["actions"] = [*data["actions"], record.model_dump(mode="python")]
        latest = max(latest, stamp)
        changed = True
    if not changed:
        return bundle
    for item in data["attempts"]:
        if item["attempt_id"] == attempt_id:
            item["outcome"] = "UNKNOWN"
            item["updated_at"] = max(item["updated_at"], latest)
    for item in data["steps"]:
        if item["step_id"] == attempt.step_id:
            item["updated_at"] = max(item["updated_at"], latest)
    _restamp(data, latest)
    return _validated(data)


def with_retired_empty_step(
    bundle: ExecutionBundle,
    *,
    step_id: str,
    end_reason: StepEndReason,
    now: datetime,
    next_step_id: str | None = None,
    next_agent_id: str | None = None,
    next_description: str | None = None,
) -> ExecutionBundle:
    """End a Step that never got an Attempt as FAILED and optionally open the next Step.

    The product projection decides Steps only from an Attempt, so a SWITCH target that cannot run
    (a Step with no Attempt) is retired here, in the same write that opens its replacement. Only
    the last Step of the Run, with no Attempt and not yet terminal, can be retired.
    """
    step = bundle.steps[-1] if bundle.steps else None
    if step is None or step.step_id != step_id:
        raise RunnerConflict("only the last Step of a Run can be retired")
    if any(item.step_id == step_id for item in bundle.attempts):
        raise RunnerConflict("a Step with an Attempt cannot be retired")
    if step.state in {"COMPLETED", "FAILED", "CANCELLED"}:
        raise RunnerConflict("the Step is already terminal")
    stamp = max(now, bundle.task.updated_at, bundle.run.updated_at, step.updated_at)
    data = _dump(bundle)
    for item in data["steps"]:
        if item["step_id"] == step_id:
            item["state"] = "FAILED"
            item["end_reason"] = end_reason
            item["finished_at"] = stamp
            item["updated_at"] = stamp
    if next_step_id is not None:
        if next_agent_id is None or next_description is None:
            raise RunnerConflict("the replacement Step needs an Agent and a description")
        replacement = StepRecord(
            step_id=next_step_id,
            scope=bundle.run.scope,
            description=next_description,
            agent_id=next_agent_id,
            state="PENDING",
            created_at=stamp,
            updated_at=stamp,
        )
        data["steps"] = [*data["steps"], replacement.model_dump(mode="python")]
    _restamp(data, stamp)
    return _validated(data)


def with_cancelled_final_step(
    bundle: ExecutionBundle,
    *,
    step_id: str,
    now: datetime,
) -> ExecutionBundle:
    """Record Task cancellation on the final Step without changing Attempt facts."""
    if bundle.task.runner_kind != "PRODUCT":
        raise RunnerConflict("only a PRODUCT Run can be cancelled")
    step = bundle.steps[-1] if bundle.steps else None
    if step is None or step.step_id != step_id:
        raise RunnerConflict("only the final Step of a Run can be cancelled")
    if bundle.run.state in {"COMPLETED", "FAILED", "CANCELLED"}:
        raise RunnerConflict("a terminal Run cannot be rewritten for cancellation")
    attempts = tuple(item for item in bundle.attempts if item.step_id == step_id)
    if any(item.outcome not in {"SUCCEEDED", "FAILED", "CANCELLED"} for item in attempts):
        raise RunnerConflict("a Step with an unresolved Attempt cannot be cancelled")
    if step.state == "CANCELLED":
        return bundle
    stamp = max(
        now,
        bundle.task.updated_at,
        bundle.run.updated_at,
        step.updated_at,
        *(item.updated_at for item in attempts),
    )
    data = _dump(bundle)
    for item in data["steps"]:
        if item["step_id"] == step_id:
            item["state"] = "CANCELLED"
            item["end_reason"] = None
            item["finished_at"] = stamp
            item["updated_at"] = stamp
    _restamp(data, stamp)
    return _validated(data)


def write_request(
    scope: RunScope, expected_revision: int | None, target: ExecutionBundle
) -> ExecutionWriteRequest:
    """A deterministic compare-and-swap request: the same facts give the same write id."""
    payload = {
        "encoding": _ENCODING,
        "scope": scope.model_dump(mode="json"),
        "expected_revision": expected_revision,
        "bundle": target.model_dump(mode="json"),
    }
    encoded = json.dumps(
        payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True, allow_nan=False
    ).encode("ascii")
    digest = base64.b32encode(hashlib.sha256(encoded).digest()).decode("ascii").rstrip("=").lower()
    return ExecutionWriteRequest(
        write_id=f"rb.{digest}", bundle=target, expected_revision=expected_revision
    )


def _restamp(data: dict[str, Any], stamp: datetime) -> None:
    """Raise the Run and bundled Task stamps so Step <= Run <= Task chronology holds."""
    for step in data["steps"]:
        step["updated_at"] = max(step["updated_at"], step["created_at"])
    run = data["run"]
    run["updated_at"] = max(
        run["updated_at"], stamp, *(item["updated_at"] for item in data["steps"])
    )
    task = data["task"]
    task["updated_at"] = max(task["updated_at"], run["updated_at"])


def _dump(bundle: ExecutionBundle) -> dict[str, Any]:
    data = bundle.model_dump(mode="python")
    for name in ("steps", "attempts", "actions", "approvals", "artifacts"):
        data[name] = list(data[name])
    return data


def _validated(data: dict[str, Any]) -> ExecutionBundle:
    try:
        return ExecutionBundle.model_validate(data)
    except (ValidationError, ValueError) as error:
        raise RunnerConflict("the runner could not form a valid Run bundle") from error


__all__ = [
    "initial_bundle",
    "with_attempt",
    "with_handoff",
    "with_live_actions",
    "with_retired_empty_step",
    "with_step",
    "with_unknown_attempt",
    "write_request",
]
