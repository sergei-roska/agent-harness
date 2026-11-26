"""Find a Task Attempt's process use across owner generations and judge host boot changes."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from agent_harness.providers.codex.process_use import (
    TaskAttemptProcessUseIntentV2,
    decode_process_use_intent_v2,
)
from agent_harness.providers.codex.recovery_capsule import RecoveryCapsuleV2, capsule_sha256
from agent_harness.state.invocations import ProcessUseJournalStore, ProviderInvocationKey


class ProcessUseLookupError(Exception):
    """The Attempt does not select exactly one retained process use."""


@dataclass(frozen=True)
class LocatedProcessUse:
    generation: int
    capsule: RecoveryCapsuleV2
    record: Any
    intent: TaskAttemptProcessUseIntentV2


def locate_task_process_use(
    journal: ProcessUseJournalStore,
    runtime_id: str,
    from_generation: int,
    invocation_key: ProviderInvocationKey,
    capsule_for: Callable[[int], RecoveryCapsuleV2 | None],
    *,
    below_generation: int = 0,
) -> LocatedProcessUse:
    """Scan generations from `from_generation` down to `below_generation + 1`.

    Exactly one generation may hold the Attempt's TASK_ATTEMPT intent.
    """
    found: list[LocatedProcessUse] = []
    for generation in range(from_generation, below_generation, -1):
        capsule = capsule_for(generation)
        if capsule is None:
            continue
        capsule_digest = capsule_sha256(capsule)
        cursor = None
        while True:
            page = journal.list_process_uses(runtime_id, generation, limit=64, cursor=cursor)
            for record in page.records:
                parent = record.intent
                if (
                    parent.runtime_id != runtime_id
                    or parent.owner_generation != generation
                    or parent.capsule_digest != capsule_digest
                ):
                    raise ProcessUseLookupError(
                        "a retained process-use record is inconsistent with its generation"
                    )
                intent = decode_process_use_intent_v2(parent.intent_payload, parent, capsule)
                if (
                    type(intent) is TaskAttemptProcessUseIntentV2
                    and intent.invocation_key == invocation_key
                ):
                    found.append(LocatedProcessUse(generation, capsule, record, intent))
            next_cursor = page.next_cursor
            if next_cursor is None:
                break
            if (
                cursor is not None
                and next_cursor.after_process_use_id <= cursor.after_process_use_id
            ):
                raise ProcessUseLookupError("the process-use pagination cursor is inconsistent")
            cursor = next_cursor
    if len(found) != 1:
        raise ProcessUseLookupError("the Attempt does not select one exact process-use record")
    return found[0]


def boot_change_since(
    control: Any,
    runtime_id: str,
    generation: int,
    current_boot_id: str | None,
) -> tuple[str, str] | None:
    """Return (recorded, current) when the generation's owner ran in a different host boot.

    Unknown boot identity on either side returns None, so the caller keeps its fresh-observation
    requirement.
    """
    if current_boot_id is None:
        return None
    owner = control.get_owner_revision(generation, 1)
    if (
        owner is None
        or owner.identity.runtime_id != runtime_id
        or owner.identity.generation != generation
        or not owner.process.boot_id
    ):
        return None
    recorded = owner.process.boot_id
    return (recorded, current_boot_id) if recorded != current_boot_id else None
