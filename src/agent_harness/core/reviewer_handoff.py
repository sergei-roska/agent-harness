"""Cross-Role handoff writer of the Reviewer/Tester workflow (M2-W2).

One compare-and-swap Run-bundle write appends the handoff ArtifactRecord and exactly one PENDING
target Step, so the pair exists together or not at all. A repeat with the same identity reads the
Run back and compares the exact record, source Step, target Agent and target Step: a committed
write whose acknowledgement was lost returns the same Step and appends nothing; any other
difference raises `HandoffConflict`. The Task validation reference is declared afterwards by the
ordinary artifact publication (the Task store accepts a reference only for an artifact that the
Run history already holds), and a crash before it is repaired on the next visit.

The same-Role quota SWITCH of the projection is not used and not changed.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime

from agent_harness.contracts import ArtifactRecord, RunScope, StepRecord
from agent_harness.contracts.reviewer_artifacts import (
    HandoffDocument,
    encode_document,
    handoff_artifact_id,
)
from agent_harness.core.product_runner_bundle import with_handoff, write_request
from agent_harness.state import (
    ArtifactContentConflict,
    ArtifactContentStore,
    ExecutionStore,
    ExecutionStoreConflict,
    TaskKey,
    TaskStore,
    artifact_locator,
    validate_execution_write_receipt,
)

_KNOWN_OUTCOMES = frozenset({"SUCCEEDED", "FAILED", "CANCELLED"})


class HandoffConflict(Exception):
    """The handoff cannot be written or replayed: stored facts differ or the Run head moved."""


@dataclass(frozen=True)
class HandoffWrite:
    step: StepRecord
    record: ArtifactRecord
    replayed: bool


def write_handoff(
    *,
    execution_store: ExecutionStore,
    content_store: ArtifactContentStore,
    task_store: TaskStore,
    scope: RunScope,
    document: HandoffDocument,
    now: datetime,
) -> HandoffWrite:
    """Write the handoff and its target Step once; an exact committed replay returns that Step."""
    if document.scope != scope:
        raise HandoffConflict("the handoff belongs to another Run")
    content = encode_document(document)
    digest = hashlib.sha256(content).hexdigest()
    artifact_id = handoff_artifact_id(document.direction, document.round_number)
    stored = execution_store.get_run_bundle(scope)
    if stored is None:
        raise HandoffConflict("the Run has no execution bundle")
    bundle = stored.bundle
    steps = bundle.steps
    source = next((item for item in steps if item.step_id == document.source_step_id), None)
    if source is None:
        raise HandoffConflict("the handoff source Step does not exist")
    agents = {item.agent_id: item for item in bundle.snapshot.agents}
    target_agent = agents.get(document.target_agent_id)
    source_agent = agents.get(source.agent_id or "")
    if (
        target_agent is None
        or source_agent is None
        or target_agent.revision != document.target_agent_revision
        or target_agent.role_id == source_agent.role_id
    ):
        raise HandoffConflict("the handoff target Agent is not another pinned Role's Agent")
    created_at = max(bundle.run.created_at, source.updated_at)
    existing = next((item for item in bundle.artifacts if item.artifact_id == artifact_id), None)
    if existing is not None:
        created_at = existing.created_at
    record = ArtifactRecord(
        artifact_id=artifact_id,
        scope=scope,
        locator=artifact_locator(digest),
        content_sha256=digest,
        byte_count=len(content),
        media_type="application/json",
        created_at=created_at,
    )
    target = next((item for item in steps if item.step_id == document.target_step_id), None)
    if existing is not None:
        position = steps.index(source)
        if (
            existing != record
            or target is None
            or target.agent_id != document.target_agent_id
            or position + 1 >= len(steps)
            or steps[position + 1].step_id != target.step_id
        ):
            raise HandoffConflict("a different handoff already holds this identity")
        _save(content_store, record, content)
        return HandoffWrite(step=target, record=record, replayed=True)

    head = task_store.get_task(TaskKey(project_id=scope.project_id, task_id=scope.task_id))
    if head is None or head.task.state != "RUNNING" or head.current_run != scope:
        raise HandoffConflict("a handoff needs a RUNNING Task on this Run")
    if target is not None or steps[-1].step_id != source.step_id:
        raise HandoffConflict("the Run head is not the handoff source Step")
    if source.state != "COMPLETED" or any(
        item.outcome not in _KNOWN_OUTCOMES for item in bundle.attempts
    ):
        raise HandoffConflict("the handoff source is not a COMPLETED Step with terminal Attempts")
    if document.target_step_id != f"step.{len(steps) + 1}":
        raise HandoffConflict("the handoff target Step identity is not the next Step")
    _save(content_store, record, content)
    description = (
        f"Review the Developer result of round {document.round_number} "
        f"with Agent {target_agent.agent_id}"
        if document.direction == "TO_REVIEWER"
        else f"Rework the Developer result after the round {document.round_number} REJECT "
        f"with Agent {target_agent.agent_id}"
    )
    updated = with_handoff(
        bundle,
        record=record,
        step_id=document.target_step_id,
        agent_id=document.target_agent_id,
        description=description,
        now=now,
    )
    request = write_request(scope, stored.storage_revision, updated)
    try:
        receipt = execution_store.write_run_bundle(request)
    except ExecutionStoreConflict as error:
        raise HandoffConflict("the Run bundle write was rejected") from error
    validate_execution_write_receipt(request, receipt)
    return HandoffWrite(step=updated.steps[-1], record=record, replayed=False)


def _save(content_store: ArtifactContentStore, record: ArtifactRecord, content: bytes) -> None:
    try:
        content_store.save_artifact(record, content)
    except ArtifactContentConflict as error:
        raise HandoffConflict("the handoff identity already holds different bytes") from error


__all__ = ["HandoffConflict", "HandoffWrite", "write_handoff"]
