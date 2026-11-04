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
    ConfigurationSnapshot,
    ExecutionBundle,
    RunRecord,
    RunScope,
    StepRecord,
    TaskRecord,
)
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
    "with_live_actions",
    "with_step",
    "write_request",
]
