"""Offline process-use recovery coordination tests with injected observations."""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import os
import select
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from test_codex_process_use import (
    NOW,
    _empty_evidence,
    _observation_v2,
    _parent_v2,
    _present_unit_observation,
    _pruned_unit_observation,
    _stored_process_use_event,
    _typed_intent_v2,
)
from test_codex_recovery_capsule import _make_v2_capsule

from agent_harness.providers.codex.cgroup_v2 import (
    CgroupV2ProfileScopeEntry,
    CgroupV2ProfileScopeInventory,
    CgroupV2SubtreeSnapshot,
)
from agent_harness.providers.codex.launch import try_lock_profile
from agent_harness.providers.codex.manager_context import (
    ManagerAnchorSnapshot,
    PinnedManagerAnchor,
)
from agent_harness.providers.codex.process_use import (
    INITIAL_CGROUP_NAMESPACE_INODE,
    CgroupSubtreeAbsent,
    CgroupSubtreePopulatedEmpty,
    NamespaceDeviceInode,
    UnitAbsentObservation,
    UnitPresentActiveObservation,
    encode_observed_process_use_v2,
    encode_proven_empty_process_use,
    expected_unit_description,
    proven_empty_event_input,
)
from agent_harness.providers.codex.process_use_recovery import (
    ProcessUseRecoveryError,
    recover_profile_process_use_session,
    recover_profile_process_uses,
    validate_process_use_record,
)
from agent_harness.providers.codex.profile_recovery_lock import (
    ProfileRecoveryLockBusy,
    acquire_profile_recovery_lock,
)
from agent_harness.providers.codex.recovery_capsule import capsule_sha256
from agent_harness.providers.codex.unit_stopper import UnitStopResult
from agent_harness.state.invocations import (
    ProviderInvocationKey,
    ProviderProcessUseCursor,
    ProviderProcessUseEvent,
    ProviderProcessUseEventInput,
    ProviderProcessUseIntent,
    ProviderProcessUsePage,
    ProviderProcessUseRecord,
)


class _Journal:
    def __init__(self, record: ProviderProcessUseRecord) -> None:
        self.record = record
        self.records = {record.intent.process_use_id: record}
        self.lock_path: Path | None = None
        self.fence_held = False
        self.appended: list[ProviderProcessUseEventInput] = []
        self.fail_append_at: int | None = None
        self.lose_append_ack_at: int | None = None
        self.page_calls = 0

    def add_record(self, record: ProviderProcessUseRecord) -> None:
        self.records[record.intent.process_use_id] = record

    def create_process_use_intent(
        self, intent: ProviderProcessUseIntent
    ) -> ProviderProcessUseRecord:
        raise AssertionError("recovery must not create or replay an intent")

    def append_process_use_event(
        self, event: ProviderProcessUseEventInput
    ) -> ProviderProcessUseEvent:
        assert self.fence_held
        assert self.lock_path is not None
        fd = os.open(self.lock_path, os.O_RDONLY | os.O_CLOEXEC)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(fd)
        if self.fail_append_at == len(self.appended):
            raise OSError("injected append failure")
        stored = ProviderProcessUseEvent(
            process_use_id=event.process_use_id,
            sequence=event.sequence,
            event_kind=event.event_kind,
            event_payload=event.event_payload,
            event_digest=hashlib.sha256(event.event_payload).hexdigest(),
            recorded_at=event.recorded_at,
        )
        record = self.records[event.process_use_id]
        updated = record.model_copy(update={"events": (*record.events, stored)})
        self.records[event.process_use_id] = updated
        if self.record.intent.process_use_id == event.process_use_id:
            self.record = updated
        self.appended.append(event)
        if self.lose_append_ack_at == len(self.appended) - 1:
            raise OSError("injected lost append acknowledgement")
        return stored

    def get_process_use(self, process_use_id: str) -> ProviderProcessUseRecord | None:
        return self.records.get(process_use_id)

    def list_process_uses(
        self,
        runtime_id: str,
        owner_generation: int,
        *,
        limit: int = 64,
        cursor: ProviderProcessUseCursor | None = None,
    ) -> ProviderProcessUsePage:
        self.page_calls += 1
        records = sorted(
            (
                record
                for record in self.records.values()
                if record.intent.runtime_id == runtime_id
                and record.intent.owner_generation == owner_generation
                and (cursor is None or record.intent.process_use_id > cursor.after_process_use_id)
            ),
            key=lambda record: record.intent.process_use_id,
        )
        if not records:
            return ProviderProcessUsePage(records=())
        first = records[0]
        next_cursor = None
        if len(records) > 1:
            next_cursor = ProviderProcessUseCursor(
                runtime_id=runtime_id,
                owner_generation=owner_generation,
                after_process_use_id=first.intent.process_use_id,
                snapshot_rowid=1,
            )
        return ProviderProcessUsePage(records=(first,), next_cursor=next_cursor)


class _StopGuard:
    @asynccontextmanager
    async def _hold(self) -> AsyncIterator[None]:
        yield None

    def hold_stop(self, **_identity: Any) -> Any:
        return self._hold()


def _manager_snapshot(intent: Any, capsule: Any, observed_at: datetime) -> ManagerAnchorSnapshot:
    root = intent.manager_control_group_root
    namespace = NamespaceDeviceInode(device=4, inode=INITIAL_CGROUP_NAMESPACE_INODE)
    mount_namespace = NamespaceDeviceInode(device=4, inode=4026531840)
    return ManagerAnchorSnapshot(
        manager_control_group=root,
        user_service_control_group=root,
        user_manager_init_scope_control_group=f"{root}/init.scope",
        user_service_unit_name=f"user@{capsule.runtime_uid}.service",
        user_service_main_pid=1234,
        main_pid_start_time=98765,
        proc_main_pid_cgroup=f"{root}/init.scope",
        observer_cgroup_namespace=namespace,
        observer_mount_namespace=mount_namespace,
        manager_control_group_root_identity=intent.manager_control_group_root_identity,
        cgroup2_mount_id=72,
        cgroup2_mount_point=capsule.cgroup_root.path,
        mount_id_set_sha256=hashlib.sha256(b"1\n2\n").hexdigest(),
        mount_count=2,
        mountinfo_attempts=1,
        observed_at=observed_at,
    )


def _snapshot(
    capsule: Any,
    intent: Any,
    start: datetime,
    end: datetime,
    *,
    absent: bool = False,
) -> CgroupV2SubtreeSnapshot:
    return CgroupV2SubtreeSnapshot(
        observation=(
            CgroupSubtreeAbsent(status="ABSENT", control_group=intent.expected_control_group)
            if absent
            else CgroupSubtreePopulatedEmpty(
                status="POPULATED", control_group=intent.expected_control_group, populated=0
            )
        ),
        cgroup2_mount_id=72,
        cgroup2_mount_point_identity=capsule.cgroup_root,
        started_at=start,
        completed_at=end,
    )


def _inventory(
    capsule: Any,
    intent: Any,
    *,
    foreign: bool = False,
    known_units: tuple[str, ...] = (),
) -> CgroupV2ProfileScopeInventory:
    names = list(known_units)
    if foreign:
        names.append(f"agent-harness-{intent.profile_id}-unowned.scope")
    names.sort()
    entries = tuple(
        CgroupV2ProfileScopeEntry(
            unit_name=name,
            identity=capsule.cgroup_root.model_copy(
                update={"path": f"{intent.manager_control_group_root}/codex.slice/{name}"}
            ),
        )
        for name in names
    )
    return CgroupV2ProfileScopeInventory(
        profile_id=intent.profile_id,
        entries=entries,
        codex_slice_identity=None
        if not entries
        else entries[0].identity.model_copy(
            update={"path": f"{intent.manager_control_group_root}/codex.slice"}
        ),
        cgroup2_mount_id=72,
        cgroup2_mount_point_identity=capsule.cgroup_root,
        started_at=NOW + timedelta(seconds=7),
        completed_at=NOW + timedelta(seconds=8),
    )


def _active(intent: Any, observed_at: datetime) -> UnitPresentActiveObservation:
    return UnitPresentActiveObservation(
        status="PRESENT_ACTIVE",
        unit_id=intent.unit_name,
        unit_name=intent.unit_name,
        description=expected_unit_description(
            intent.process_use_id, intent.launch_token, intent.capsule_digest
        ),
        slice="codex.slice",
        invocation_id="1234567890abcdef1234567890abcdef",
        load_state="loaded",
        active_state="active",
        sub_state="running",
        job_id=0,
        job_path="/",
        control_group=intent.expected_control_group,
        observed_at=observed_at,
    )


def _setup(tmp_path: Path) -> tuple[Any, Any, Any, _Journal]:
    capsule = _make_v2_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    record = ProviderProcessUseRecord(
        intent=parent,
        intent_digest=hashlib.sha256(parent.intent_payload).hexdigest(),
        events=(),
    )
    journal = _Journal(record)
    journal.lock_path = Path(capsule.profiles[0].lock.path)
    return capsule, intent, parent, journal


def _expect_child_ack(child: subprocess.Popen[str], expected: str) -> None:
    if child.stdout is None:
        raise AssertionError("delayed launcher has no acknowledgement stream")
    readable, _, _ = select.select([child.stdout], [], [], 3.0)
    if not readable:
        raise AssertionError(f"delayed launcher did not acknowledge {expected!r} in time")
    actual = child.stdout.readline().strip()
    if actual != expected:
        raise AssertionError(f"delayed launcher acknowledged {actual!r}, expected {expected!r}")


def _make_terminal_record(
    capsule: Any,
    intent: Any,
    journal: _Journal,
    *,
    with_observed: bool,
) -> Any:
    record = journal.record
    previous_observed = _observation_v2(intent, capsule) if with_observed else None
    if previous_observed is not None:
        observed_input = ProviderProcessUseEventInput(
            process_use_id=record.intent.process_use_id,
            sequence=1,
            event_kind="OBSERVED",
            event_payload=encode_observed_process_use_v2(
                previous_observed, record.intent, intent, capsule
            ),
            recorded_at=NOW + timedelta(seconds=1),
        )
        observed_event = _stored_process_use_event(observed_input)
        record = record.model_copy(update={"events": (observed_event,)})
    evidence = _empty_evidence(intent, capsule, previous_observed=previous_observed)
    proof_input = proven_empty_event_input(
        record,
        record.intent,
        intent,
        capsule,
        evidence,
        NOW + timedelta(seconds=10),
    )
    proof_event = _stored_process_use_event(proof_input)
    terminal = record.model_copy(update={"events": (*record.events, proof_event)})
    journal.record = terminal
    journal.records[intent.process_use_id] = terminal
    return previous_observed


def _replace_direct_terminal_evidence(
    capsule: Any,
    intent: Any,
    journal: _Journal,
    evidence: Any,
) -> None:
    record = journal.record
    proof_payload = encode_proven_empty_process_use(evidence, record.intent, intent, capsule, None)
    proof_input = ProviderProcessUseEventInput(
        process_use_id=record.intent.process_use_id,
        sequence=1,
        event_kind="PROVEN_EMPTY",
        event_payload=proof_payload,
        recorded_at=NOW + timedelta(seconds=10),
    )
    terminal = record.model_copy(update={"events": (_stored_process_use_event(proof_input),)})
    journal.record = terminal
    journal.records[intent.process_use_id] = terminal


def _add_use(capsule: Any, journal: _Journal) -> Any:
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    journal.add_record(
        ProviderProcessUseRecord(
            intent=parent,
            intent_digest=hashlib.sha256(parent.intent_payload).hexdigest(),
            events=(),
        )
    )
    return intent


def _add_other_profile_record(capsule: Any, journal: _Journal) -> None:
    parent = ProviderProcessUseIntent(
        process_use_id="codex.process-use.p" + "f" * 32,
        runtime_id=capsule.runtime_id,
        owner_generation=capsule.candidate_generation,
        capsule_digest=capsule_sha256(capsule),
        provider_id="provider.codex",
        profile_id="beta",
        unit_name="agent-harness-beta-untracked.scope",
        intent_payload=b"opaque other-profile intent",
        intent_at=NOW,
    )
    journal.add_record(
        ProviderProcessUseRecord(
            intent=parent,
            intent_digest=hashlib.sha256(parent.intent_payload).hexdigest(),
            events=(),
        )
    )


def _batch_observers(
    capsule: Any,
    intents: tuple[Any, ...],
    operations: list[str],
    *,
    terminal_ids: frozenset[str] = frozenset(),
) -> tuple[Any, Any, Any]:
    unit_counts: dict[str, int] = {}
    snapshot_counts: dict[str, int] = {}

    async def unit_observer(intent: Any, *_args: Any) -> UnitAbsentObservation:
        unit_id = intent.process_use_id
        unit_counts[unit_id] = unit_counts.get(unit_id, 0) + 1
        call = unit_counts[unit_id]
        times = (20, 23) if unit_id in terminal_ids else (1, 2, 20, 23)
        observed_at = NOW + timedelta(seconds=times[call - 1])
        operations.append(f"unit-{unit_id}-{call}")
        return UnitAbsentObservation(
            status="ABSENT",
            unit_name=intent.unit_name,
            load_state="not-found",
            observed_at=observed_at,
        )

    def subtree(intent: Any, *_args: Any) -> CgroupV2SubtreeSnapshot:
        unit_id = intent.process_use_id
        snapshot_counts[unit_id] = snapshot_counts.get(unit_id, 0) + 1
        call = snapshot_counts[unit_id]
        operations.append(f"subtree-{unit_id}-{call}")
        seconds = 21 if unit_id in terminal_ids else (10, 21)[call - 1]
        start = NOW + timedelta(seconds=seconds)
        return _snapshot(capsule, intent, start, start + timedelta(seconds=1))

    names = tuple(item.unit_name for item in intents)

    def inventory(intent: Any, *_args: Any) -> CgroupV2ProfileScopeInventory:
        operations.append("inventory")
        return _inventory(capsule, intent, known_units=names)

    return unit_observer, subtree, inventory


def _factory(
    intent: Any,
    capsule: Any,
    operations: list[str],
) -> Any:
    before = _manager_snapshot(intent, capsule, NOW)

    async def revalidate() -> ManagerAnchorSnapshot:
        operations.append("manager")
        return before.model_copy(update={"observed_at": NOW + timedelta(seconds=9)})

    @asynccontextmanager
    async def manager_factory(*_args: Any) -> AsyncIterator[PinnedManagerAnchor]:
        anchor = PinnedManagerAnchor(
            before=before,
            _capsule_digest=capsule_sha256(capsule),
            _revalidator=revalidate,
            _held_fds=(),
        )
        try:
            yield anchor
        except BaseException:
            raise
        else:
            anchor.after = await anchor.revalidate()

    return manager_factory


def _fence(journal: _Journal, operations: list[str]) -> Any:
    @asynccontextmanager
    async def held() -> AsyncIterator[None]:
        journal.fence_held = True
        operations.append("fence-enter")
        try:
            yield None
        finally:
            operations.append("fence-exit")
            journal.fence_held = False

    return held()


@pytest.mark.asyncio
async def test_recovery_stops_exact_active_unit_then_appends_under_lock_and_fence(
    tmp_path: Path,
) -> None:
    capsule, intent, _parent, journal = _setup(tmp_path)
    operations: list[str] = []
    times = iter((0, 1, 4, 8))
    unit_calls = 0

    async def unit_observer(*_args: Any) -> Any:
        nonlocal unit_calls
        unit_calls += 1
        step = next(times)
        operations.append(f"unit-{unit_calls}")
        if unit_calls == 1:
            return _active(intent, NOW + timedelta(seconds=step))
        return UnitAbsentObservation(
            status="ABSENT",
            unit_name=intent.unit_name,
            load_state="not-found",
            observed_at=NOW + timedelta(seconds=step),
        )

    async def stopper(*args: Any) -> UnitStopResult:
        assert args[4] is stop_guard
        operations.append("stop")
        return UnitStopResult(status="COMMAND_COMPLETED", unit_name=intent.unit_name)

    def subtree(*_args: Any) -> CgroupV2SubtreeSnapshot:
        index = sum(1 for item in operations if item == "subtree")
        operations.append("subtree")
        start = NOW + timedelta(seconds=2 + index * 3)
        return _snapshot(capsule, intent, start, start + timedelta(seconds=1))

    def inventory(*_args: Any) -> CgroupV2ProfileScopeInventory:
        operations.append("inventory")
        return _inventory(capsule, intent)

    def acquire(checked_capsule: Any, profile_id: str) -> Any:
        operations.append("lock")
        return acquire_profile_recovery_lock(checked_capsule, profile_id)

    stop_guard = _StopGuard()
    result = await recover_profile_process_uses(
        intent.runtime_id,
        intent.owner_generation,
        intent.profile_id,
        capsule,
        journal,
        recovery_fence=_fence(journal, operations),
        stop_guard=stop_guard,
        _manager_factory=_factory(intent, capsule, operations),
        _lock_acquirer=acquire,
        _stopper=stopper,
        _unit_observer=unit_observer,
        _subtree_observer=subtree,
        _inventory_observer=inventory,
        _clock=lambda: NOW + timedelta(seconds=20),
    )

    assert result.events[0].event_kind == "PROVEN_EMPTY"
    assert result.events[0].sequence == 1
    assert result.recovered_process_use_ids == (intent.process_use_id,)
    assert journal.record.events == result.events
    assert operations.index("stop") < operations.index("subtree") < operations.index("lock")
    assert operations.index("inventory") < max(
        i for i, value in enumerate(operations) if value == "manager"
    )
    assert operations[-1] == "fence-exit"
    lock = acquire_profile_recovery_lock(capsule, intent.profile_id)
    lock.release()


@pytest.mark.asyncio
async def test_exact_task_recovery_keeps_profile_lock_through_result_consumer(
    tmp_path: Path,
) -> None:
    capsule, intent, _parent, journal = _setup(tmp_path)
    operations: list[str] = []
    unit_observer, subtree, inventory = _batch_observers(capsule, (intent,), operations)
    consumed: list[Any] = []

    async def consume(result: Any, held_lock: Any) -> bool:
        assert result.recovered_process_use_ids == (intent.process_use_id,)
        assert journal.lock_path is not None
        held_lock.revalidate()
        fd = os.open(journal.lock_path, os.O_RDONLY | os.O_CLOEXEC)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(fd)
        consumed.append(result)
        return True

    result = await recover_profile_process_uses(
        intent.runtime_id,
        intent.owner_generation,
        intent.profile_id,
        capsule,
        journal,
        recovery_fence=_fence(journal, operations),
        stop_guard=_StopGuard(),
        _manager_factory=_factory(intent, capsule, operations),
        _unit_observer=unit_observer,
        _subtree_observer=subtree,
        _inventory_observer=inventory,
        _clock=lambda: NOW + timedelta(seconds=30),
        target_invocation_key=intent.invocation_key,
        _locked_result_consumer=consume,
    )

    assert consumed == [result]
    assert result.events[0].event_kind == "PROVEN_EMPTY"
    lock = acquire_profile_recovery_lock(capsule, intent.profile_id)
    lock.release()


@pytest.mark.asyncio
async def test_exact_task_recovery_refuses_missing_invocation_before_observation(
    tmp_path: Path,
) -> None:
    capsule, intent, _parent, journal = _setup(tmp_path)
    operations: list[str] = []
    wrong_key = ProviderInvocationKey.model_validate(
        {
            **intent.invocation_key.model_dump(mode="python"),
            "request_id": "request.other",
        }
    )

    async def consume(_result: Any, _held_lock: Any) -> bool:
        raise AssertionError("missing invocation must not reach the consumer")

    with pytest.raises(ProcessUseRecoveryError, match="does not select one"):
        await recover_profile_process_uses(
            intent.runtime_id,
            intent.owner_generation,
            intent.profile_id,
            capsule,
            journal,
            recovery_fence=_fence(journal, operations),
            stop_guard=_StopGuard(),
            target_invocation_key=wrong_key,
            _locked_result_consumer=consume,
        )

    assert journal.appended == []


@pytest.mark.asyncio
async def test_exact_task_recovery_does_not_stop_active_unit(tmp_path: Path) -> None:
    capsule, intent, _parent, journal = _setup(tmp_path)
    operations: list[str] = []

    async def unit_observer(*_args: Any) -> Any:
        return _active(intent, NOW)

    async def consume(_result: Any, _held_lock: Any) -> bool:
        raise AssertionError("active unit must not reach the consumer")

    async def stopper(*_args: Any) -> UnitStopResult:
        raise AssertionError("active exact-target recovery must not stop the unit")

    with pytest.raises(ProcessUseRecoveryError, match="prior owner cleanup"):
        await recover_profile_process_uses(
            intent.runtime_id,
            intent.owner_generation,
            intent.profile_id,
            capsule,
            journal,
            recovery_fence=_fence(journal, operations),
            stop_guard=_StopGuard(),
            _manager_factory=_factory(intent, capsule, operations),
            _stopper=stopper,
            _unit_observer=unit_observer,
            target_invocation_key=intent.invocation_key,
            _locked_result_consumer=consume,
        )

    assert journal.appended == []


@pytest.mark.asyncio
async def test_exact_task_recovery_rejects_duplicate_invocation_in_generation(
    tmp_path: Path,
) -> None:
    capsule, intent, _parent, journal = _setup(tmp_path)
    duplicate = _typed_intent_v2(capsule)
    duplicate_parent = _parent_v2(duplicate)
    journal.add_record(
        ProviderProcessUseRecord(
            intent=duplicate_parent,
            intent_digest=hashlib.sha256(duplicate_parent.intent_payload).hexdigest(),
            events=(),
        )
    )
    operations: list[str] = []

    async def consume(_result: Any, _held_lock: Any) -> bool:
        raise AssertionError("duplicate invocation must not reach the consumer")

    with pytest.raises(ProcessUseRecoveryError, match="does not select one"):
        await recover_profile_process_uses(
            intent.runtime_id,
            intent.owner_generation,
            intent.profile_id,
            capsule,
            journal,
            recovery_fence=_fence(journal, operations),
            stop_guard=_StopGuard(),
            target_invocation_key=intent.invocation_key,
            _locked_result_consumer=consume,
        )

    assert journal.appended == []


@pytest.mark.asyncio
async def test_exact_task_recovery_rechecks_complete_journal_after_append(
    tmp_path: Path,
) -> None:
    capsule, intent, _parent, journal = _setup(tmp_path)
    other = _typed_intent_v2(capsule).model_copy(
        update={
            "invocation_key": ProviderInvocationKey.model_validate(
                {
                    **intent.invocation_key.model_dump(mode="python"),
                    "request_id": "request.other",
                }
            )
        }
    )
    other_parent = _parent_v2(other)
    journal.add_record(
        ProviderProcessUseRecord(
            intent=other_parent,
            intent_digest=hashlib.sha256(other_parent.intent_payload).hexdigest(),
            events=(),
        )
    )
    original_append = journal.append_process_use_event

    def append_then_change_other_record(
        event: ProviderProcessUseEventInput,
    ) -> ProviderProcessUseEvent:
        stored = original_append(event)
        other_record = journal.records[other.process_use_id]
        changed_parent = other_record.intent.model_copy(
            update={"intent_at": NOW + timedelta(seconds=1)}
        )
        journal.records[other.process_use_id] = other_record.model_copy(
            update={"intent": changed_parent}
        )
        return stored

    journal.append_process_use_event = append_then_change_other_record  # type: ignore[method-assign]
    operations: list[str] = []
    unit_observer, subtree, inventory = _batch_observers(capsule, (intent,), operations)

    async def consume(_result: Any, _held_lock: Any) -> bool:
        raise AssertionError("changed generation journal must not reach the consumer")

    with pytest.raises(ProcessUseRecoveryError, match="changed during proof persistence"):
        await recover_profile_process_uses(
            intent.runtime_id,
            intent.owner_generation,
            intent.profile_id,
            capsule,
            journal,
            recovery_fence=_fence(journal, operations),
            stop_guard=_StopGuard(),
            _manager_factory=_factory(intent, capsule, operations),
            _unit_observer=unit_observer,
            _subtree_observer=subtree,
            _inventory_observer=inventory,
            _clock=lambda: NOW + timedelta(seconds=30),
            target_invocation_key=intent.invocation_key,
            _locked_result_consumer=consume,
        )

    assert journal.appended[0].event_kind == "PROVEN_EMPTY"


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ("refusal", "exception", "cancellation"))
async def test_exact_task_recovery_releases_lock_after_consumer_failure(
    tmp_path: Path, failure: str
) -> None:
    capsule, intent, _parent, journal = _setup(tmp_path)
    operations: list[str] = []
    unit_observer, subtree, inventory = _batch_observers(capsule, (intent,), operations)

    async def consume(_result: Any, _held_lock: Any) -> bool:
        if failure == "exception":
            raise RuntimeError("injected consumer failure")
        if failure == "cancellation":
            raise asyncio.CancelledError
        return False

    expected_error = (
        ProcessUseRecoveryError
        if failure == "refusal"
        else asyncio.CancelledError
        if failure == "cancellation"
        else RuntimeError
    )
    with pytest.raises(expected_error):
        await recover_profile_process_uses(
            intent.runtime_id,
            intent.owner_generation,
            intent.profile_id,
            capsule,
            journal,
            recovery_fence=_fence(journal, operations),
            stop_guard=_StopGuard(),
            _manager_factory=_factory(intent, capsule, operations),
            _unit_observer=unit_observer,
            _subtree_observer=subtree,
            _inventory_observer=inventory,
            _clock=lambda: NOW + timedelta(seconds=30),
            target_invocation_key=intent.invocation_key,
            _locked_result_consumer=consume,
        )

    assert journal.appended[0].event_kind == "PROVEN_EMPTY"
    lock = acquire_profile_recovery_lock(capsule, intent.profile_id)
    lock.release()


@pytest.mark.asyncio
@pytest.mark.parametrize("exit_mode", ("success", "exception", "cancellation"))
async def test_exact_task_recovery_session_holds_lock_until_context_exit(
    tmp_path: Path, exit_mode: str
) -> None:
    capsule, intent, _parent, journal = _setup(tmp_path)
    operations: list[str] = []
    unit_observer, subtree, inventory = _batch_observers(capsule, (intent,), operations)

    async def consume(_result: Any, held_lock: Any) -> bool:
        held_lock.revalidate()
        return True

    expected_error = (
        RuntimeError
        if exit_mode == "exception"
        else asyncio.CancelledError
        if exit_mode == "cancellation"
        else None
    )
    if expected_error is None:
        async with recover_profile_process_use_session(
            intent.runtime_id,
            intent.owner_generation,
            intent.profile_id,
            capsule,
            journal,
            recovery_fence=_fence(journal, operations),
            stop_guard=_StopGuard(),
            _manager_factory=_factory(intent, capsule, operations),
            _unit_observer=unit_observer,
            _subtree_observer=subtree,
            _inventory_observer=inventory,
            _clock=lambda: NOW + timedelta(seconds=30),
            target_invocation_key=intent.invocation_key,
            _locked_result_consumer=consume,
        ) as session:
            assert session.result.events[0].event_kind == "PROVEN_EMPTY"
            session.profile_lock.revalidate()
            await asyncio.sleep(0)
    else:
        with pytest.raises(expected_error):
            async with recover_profile_process_use_session(
                intent.runtime_id,
                intent.owner_generation,
                intent.profile_id,
                capsule,
                journal,
                recovery_fence=_fence(journal, operations),
                stop_guard=_StopGuard(),
                _manager_factory=_factory(intent, capsule, operations),
                _unit_observer=unit_observer,
                _subtree_observer=subtree,
                _inventory_observer=inventory,
                _clock=lambda: NOW + timedelta(seconds=30),
                target_invocation_key=intent.invocation_key,
                _locked_result_consumer=consume,
            ) as session:
                session.profile_lock.revalidate()
                if exit_mode == "cancellation":
                    raise asyncio.CancelledError
                raise RuntimeError("injected session user failure")

    lock = acquire_profile_recovery_lock(capsule, intent.profile_id)
    lock.release()


@pytest.mark.asyncio
async def test_unknown_profile_scope_refuses_without_event_and_releases_lock(
    tmp_path: Path,
) -> None:
    capsule, intent, _parent, journal = _setup(tmp_path)
    operations: list[str] = []
    unit_calls = 0

    async def unit_observer(*_args: Any) -> UnitAbsentObservation:
        nonlocal unit_calls
        unit_calls += 1
        observed_at = NOW + timedelta(seconds=(0, 1, 4, 8)[unit_calls - 1])
        return UnitAbsentObservation(
            status="ABSENT",
            unit_name=intent.unit_name,
            load_state="not-found",
            observed_at=observed_at,
        )

    snapshots = iter(
        (
            _snapshot(capsule, intent, NOW + timedelta(seconds=1), NOW + timedelta(seconds=2)),
            _snapshot(capsule, intent, NOW + timedelta(seconds=5), NOW + timedelta(seconds=6)),
        )
    )

    with pytest.raises(ProcessUseRecoveryError, match="unknown or unmatched"):
        await recover_profile_process_uses(
            intent.runtime_id,
            intent.owner_generation,
            intent.profile_id,
            capsule,
            journal,
            recovery_fence=_fence(journal, operations),
            stop_guard=_StopGuard(),
            _manager_factory=_factory(intent, capsule, operations),
            _unit_observer=unit_observer,
            _subtree_observer=lambda *_args: next(snapshots),
            _inventory_observer=lambda *_args: _inventory(capsule, intent, foreign=True),
            _clock=lambda: NOW + timedelta(seconds=20),
        )
    assert journal.record.events == ()
    lock = acquire_profile_recovery_lock(capsule, intent.profile_id)
    lock.release()


@pytest.mark.asyncio
async def test_lock_contention_after_initial_empty_snapshot_leaves_record_unresolved(
    tmp_path: Path,
) -> None:
    capsule, intent, _parent, journal = _setup(tmp_path)
    operations: list[str] = []
    assert journal.lock_path is not None
    fd = os.open(journal.lock_path, os.O_RDONLY | os.O_CLOEXEC)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    snapshots = iter(
        (_snapshot(capsule, intent, NOW + timedelta(seconds=1), NOW + timedelta(seconds=2)),)
    )

    async def unit_observer(*_args: Any) -> UnitAbsentObservation:
        return UnitAbsentObservation(
            status="ABSENT", unit_name=intent.unit_name, load_state="not-found", observed_at=NOW
        )

    try:
        with pytest.raises(ProfileRecoveryLockBusy):
            await recover_profile_process_uses(
                intent.runtime_id,
                intent.owner_generation,
                intent.profile_id,
                capsule,
                journal,
                recovery_fence=_fence(journal, operations),
                stop_guard=_StopGuard(),
                _manager_factory=_factory(intent, capsule, operations),
                _unit_observer=unit_observer,
                _subtree_observer=lambda *_args: next(snapshots),
                _inventory_observer=lambda *_args: pytest.fail(
                    "contended recovery lock must fence before final inventory"
                ),
                _clock=lambda: NOW + timedelta(seconds=20),
            )
    finally:
        os.close(fd)
    assert journal.record.events == ()
    assert "lock" not in operations


@pytest.mark.asyncio
async def test_delayed_launcher_inherited_lock_fences_after_initial_empty_snapshot(
    tmp_path: Path,
) -> None:
    capsule, intent, _parent, journal = _setup(tmp_path)
    operations: list[str] = []
    active_marker = tmp_path / "delayed-launch-active"
    launcher_lock = try_lock_profile(Path(capsule.profiles_root.path), intent.profile_id)
    assert launcher_lock is not None
    child_code = (
        "import pathlib, sys\n"
        "marker = pathlib.Path(sys.argv[1])\n"
        "print('ready', flush=True)\n"
        "for line in sys.stdin:\n"
        "    if line.strip() == 'activate':\n"
        "        marker.write_text('active', encoding='ascii')\n"
        "        print('active', flush=True)\n"
        "    elif line.strip() == 'release':\n"
        "        break\n"
    )
    child = subprocess.Popen(
        [sys.executable, "-c", child_code, str(active_marker)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="ascii",
        pass_fds=(launcher_lock.fd,),
    )
    try:
        _expect_child_ack(child, "ready")
        launcher_lock.release()

        async def unit_observer(*_args: Any) -> UnitAbsentObservation:
            assert not active_marker.exists()
            operations.append("initial-absent")
            return UnitAbsentObservation(
                status="ABSENT",
                unit_name=intent.unit_name,
                load_state="not-found",
                observed_at=NOW,
            )

        def subtree_observer(*_args: Any) -> CgroupV2SubtreeSnapshot:
            snapshot = _snapshot(
                capsule, intent, NOW + timedelta(seconds=1), NOW + timedelta(seconds=2)
            )
            assert child.stdin is not None
            child.stdin.write("activate\n")
            child.stdin.flush()
            _expect_child_ack(child, "active")
            assert active_marker.read_text(encoding="ascii") == "active"
            operations.append("delayed-active-after-empty-snapshot")
            return snapshot

        with pytest.raises(ProfileRecoveryLockBusy):
            await recover_profile_process_uses(
                intent.runtime_id,
                intent.owner_generation,
                intent.profile_id,
                capsule,
                journal,
                recovery_fence=_fence(journal, operations),
                stop_guard=_StopGuard(),
                _manager_factory=_factory(intent, capsule, operations),
                _unit_observer=unit_observer,
                _subtree_observer=subtree_observer,
                _inventory_observer=lambda *_args: pytest.fail(
                    "delayed launcher lock contention must fence before inventory"
                ),
                _clock=lambda: NOW + timedelta(seconds=20),
            )
    finally:
        if launcher_lock.held:
            launcher_lock.release()
        if child.poll() is None:
            if child.stdin is not None:
                try:
                    child.stdin.write("release\n")
                    child.stdin.flush()
                except (BrokenPipeError, OSError):
                    pass
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:
                    child.terminate()
                except ProcessLookupError:
                    pass
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    try:
                        child.kill()
                    except ProcessLookupError:
                        pass
                    child.wait(timeout=2)
        if child.stdin is not None:
            try:
                child.stdin.close()
            except (BrokenPipeError, OSError):
                pass
        if child.stdout is not None:
            child.stdout.close()
    assert operations[0] == "fence-enter"
    assert operations.index("initial-absent") < operations.index(
        "delayed-active-after-empty-snapshot"
    )
    assert operations[-1] == "fence-exit"
    assert "inventory" not in operations
    assert active_marker.exists()
    assert journal.record.events == ()


@pytest.mark.asyncio
async def test_invalid_history_is_rejected_before_manager_or_unit_observation(
    tmp_path: Path,
) -> None:
    capsule, intent, _parent, journal = _setup(tmp_path)
    journal.records[intent.process_use_id] = journal.record.model_copy(
        update={"intent_digest": "0" * 64}
    )
    operations: list[str] = []

    def manager_factory(*_args: Any) -> Any:
        pytest.fail("invalid history must be rejected before manager observation")

    with pytest.raises(ProcessUseRecoveryError, match="identity is inconsistent"):
        await recover_profile_process_uses(
            intent.runtime_id,
            intent.owner_generation,
            intent.profile_id,
            capsule,
            journal,
            recovery_fence=_fence(journal, operations),
            stop_guard=_StopGuard(),
            _manager_factory=manager_factory,
        )
    assert operations == ["fence-enter", "fence-exit"]


@pytest.mark.asyncio
async def test_terminal_fresh_unit_must_match_retained_observed_invocation(
    tmp_path: Path,
) -> None:
    capsule, intent, _parent, journal = _setup(tmp_path)
    previous_observed = _make_terminal_record(capsule, intent, journal, with_observed=True)
    assert previous_observed is not None
    operations: list[str] = []
    unit_calls = 0

    async def unit_observer(*_args: Any) -> Any:
        nonlocal unit_calls
        unit_calls += 1
        return _present_unit_observation(
            intent,
            NOW + timedelta(seconds=20 if unit_calls == 1 else 23),
            invocation_id="abcdefabcdefabcdefabcdefabcdefab",
        )

    with pytest.raises(ProcessUseRecoveryError, match="fresh profile observations"):
        await recover_profile_process_uses(
            intent.runtime_id,
            intent.owner_generation,
            intent.profile_id,
            capsule,
            journal,
            recovery_fence=_fence(journal, operations),
            stop_guard=_StopGuard(),
            _manager_factory=_factory(intent, capsule, operations),
            _unit_observer=unit_observer,
            _subtree_observer=lambda *_args: _snapshot(
                capsule,
                intent,
                NOW + timedelta(seconds=21),
                NOW + timedelta(seconds=22),
            ),
            _inventory_observer=lambda *_args: pytest.fail(
                "mismatched terminal unit must fail before inventory"
            ),
        )
    assert unit_calls == 2
    assert len(journal.record.events) == 2


@pytest.mark.asyncio
async def test_terminal_pruned_unit_rejects_populated_empty_cgroup(
    tmp_path: Path,
) -> None:
    capsule, intent, _parent, journal = _setup(tmp_path)
    _make_terminal_record(capsule, intent, journal, with_observed=False)
    operations: list[str] = []
    unit_calls = 0

    async def unit_observer(*_args: Any) -> Any:
        nonlocal unit_calls
        unit_calls += 1
        return _pruned_unit_observation(
            intent, NOW + timedelta(seconds=20 if unit_calls == 1 else 23)
        )

    with pytest.raises(ProcessUseRecoveryError, match="fresh profile observations"):
        await recover_profile_process_uses(
            intent.runtime_id,
            intent.owner_generation,
            intent.profile_id,
            capsule,
            journal,
            recovery_fence=_fence(journal, operations),
            stop_guard=_StopGuard(),
            _manager_factory=_factory(intent, capsule, operations),
            _unit_observer=unit_observer,
            _subtree_observer=lambda *_args: _snapshot(
                capsule,
                intent,
                NOW + timedelta(seconds=21),
                NOW + timedelta(seconds=22),
            ),
            _inventory_observer=lambda *_args: pytest.fail(
                "pruned unit with a populated cgroup result must fail before inventory"
            ),
        )
    assert len(journal.record.events) == 1


@pytest.mark.asyncio
async def test_direct_terminal_unit_must_match_retained_proven_empty_identity(
    tmp_path: Path,
) -> None:
    capsule, intent, _parent, journal = _setup(tmp_path)
    _make_terminal_record(capsule, intent, journal, with_observed=False)
    operations: list[str] = []
    unit_calls = 0

    async def unit_observer(*_args: Any) -> Any:
        nonlocal unit_calls
        unit_calls += 1
        return _present_unit_observation(
            intent,
            NOW + timedelta(seconds=20 if unit_calls == 1 else 23),
            invocation_id="abcdefabcdefabcdefabcdefabcdefab",
        )

    with pytest.raises(ProcessUseRecoveryError, match="fresh profile observations"):
        await recover_profile_process_uses(
            intent.runtime_id,
            intent.owner_generation,
            intent.profile_id,
            capsule,
            journal,
            recovery_fence=_fence(journal, operations),
            stop_guard=_StopGuard(),
            _manager_factory=_factory(intent, capsule, operations),
            _unit_observer=unit_observer,
            _subtree_observer=lambda *_args: _snapshot(
                capsule,
                intent,
                NOW + timedelta(seconds=21),
                NOW + timedelta(seconds=22),
            ),
            _inventory_observer=lambda *_args: pytest.fail(
                "replacement exact unit must fail before inventory"
            ),
        )
    assert len(journal.record.events) == 1


@pytest.mark.asyncio
async def test_direct_terminal_pruned_unit_can_remain_pruned_idempotently(
    tmp_path: Path,
) -> None:
    capsule, intent, _parent, journal = _setup(tmp_path)
    _make_terminal_record(capsule, intent, journal, with_observed=False)
    evidence = _empty_evidence(intent, capsule).model_copy(
        update={
            "unit_observation_before": _pruned_unit_observation(intent, NOW),
            "unit_observation_after": _pruned_unit_observation(intent, NOW + timedelta(seconds=3)),
            "subtree_result": CgroupSubtreeAbsent(
                status="ABSENT", control_group=intent.expected_control_group
            ),
        }
    )
    _replace_direct_terminal_evidence(capsule, intent, journal, evidence)
    operations: list[str] = []
    unit_calls = 0

    async def unit_observer(*_args: Any) -> Any:
        nonlocal unit_calls
        unit_calls += 1
        return _pruned_unit_observation(
            intent, NOW + timedelta(seconds=20 if unit_calls == 1 else 23)
        )

    result = await recover_profile_process_uses(
        intent.runtime_id,
        intent.owner_generation,
        intent.profile_id,
        capsule,
        journal,
        recovery_fence=_fence(journal, operations),
        stop_guard=_StopGuard(),
        _manager_factory=_factory(intent, capsule, operations),
        _unit_observer=unit_observer,
        _subtree_observer=lambda *_args: _snapshot(
            capsule,
            intent,
            NOW + timedelta(seconds=21),
            NOW + timedelta(seconds=22),
            absent=True,
        ),
        _inventory_observer=lambda *_args: _inventory(
            capsule, intent, known_units=(intent.unit_name,)
        ),
    )
    assert result.already_proven_empty_ids == (intent.process_use_id,)
    assert result.events == ()
    assert len(journal.record.events) == 1


@pytest.mark.asyncio
async def test_direct_terminal_absent_unit_cannot_reappear(
    tmp_path: Path,
) -> None:
    capsule, intent, _parent, journal = _setup(tmp_path)
    _make_terminal_record(capsule, intent, journal, with_observed=False)
    evidence = _empty_evidence(intent, capsule).model_copy(
        update={
            "unit_observation_before": UnitAbsentObservation(
                status="ABSENT",
                unit_name=intent.unit_name,
                load_state="not-found",
                observed_at=NOW,
            ),
            "unit_observation_after": UnitAbsentObservation(
                status="ABSENT",
                unit_name=intent.unit_name,
                load_state="not-found",
                observed_at=NOW + timedelta(seconds=3),
            ),
            "subtree_result": CgroupSubtreeAbsent(
                status="ABSENT", control_group=intent.expected_control_group
            ),
        }
    )
    _replace_direct_terminal_evidence(capsule, intent, journal, evidence)
    operations: list[str] = []
    unit_calls = 0

    async def unit_observer(*_args: Any) -> Any:
        nonlocal unit_calls
        unit_calls += 1
        return _present_unit_observation(
            intent,
            NOW + timedelta(seconds=20 if unit_calls == 1 else 23),
        )

    with pytest.raises(ProcessUseRecoveryError, match="fresh profile observations"):
        await recover_profile_process_uses(
            intent.runtime_id,
            intent.owner_generation,
            intent.profile_id,
            capsule,
            journal,
            recovery_fence=_fence(journal, operations),
            stop_guard=_StopGuard(),
            _manager_factory=_factory(intent, capsule, operations),
            _unit_observer=unit_observer,
            _subtree_observer=lambda *_args: _snapshot(
                capsule,
                intent,
                NOW + timedelta(seconds=21),
                NOW + timedelta(seconds=22),
            ),
            _inventory_observer=lambda *_args: pytest.fail(
                "reappeared exact unit must fail before inventory"
            ),
        )
    assert len(journal.record.events) == 1


@pytest.mark.asyncio
async def test_terminal_process_use_id_is_not_replayed(tmp_path: Path) -> None:
    capsule, intent, _parent, journal = _setup(tmp_path)
    operations: list[str] = []

    def dependencies(*, terminal_ids: frozenset[str] = frozenset()) -> dict[str, Any]:
        unit, filesystem, scope_inventory = _batch_observers(
            capsule, (intent,), operations, terminal_ids=terminal_ids
        )
        return {
            "recovery_fence": _fence(journal, operations),
            "stop_guard": _StopGuard(),
            "_manager_factory": _factory(intent, capsule, operations),
            "_unit_observer": unit,
            "_subtree_observer": filesystem,
            "_inventory_observer": scope_inventory,
            "_clock": lambda: NOW + timedelta(seconds=30),
        }

    first = await recover_profile_process_uses(
        intent.runtime_id,
        intent.owner_generation,
        intent.profile_id,
        capsule,
        journal,
        **dependencies(),
    )
    second = await recover_profile_process_uses(
        intent.runtime_id,
        intent.owner_generation,
        intent.profile_id,
        capsule,
        journal,
        **dependencies(terminal_ids=frozenset({intent.process_use_id})),
    )
    assert len(journal.record.events) == 1
    assert first.recovered_process_use_ids == (intent.process_use_id,)
    assert second.events == ()
    assert second.already_proven_empty_ids == (intent.process_use_id,)
    assert operations.count("fence-enter") == 2
    assert (
        sum(operation.startswith(f"unit-{intent.process_use_id}-") for operation in operations) == 6
    )


@pytest.mark.asyncio
async def test_reboot_manager_identity_is_written_and_replayed(tmp_path: Path) -> None:
    capsule, intent, _parent, journal = _setup(tmp_path)
    operations: list[str] = []
    stored_boot = "01234567-89ab-cdef-0123-456789abcdef"
    current_boot = "fedcba98-7654-3210-fedc-ba9876543210"
    new_root = intent.manager_control_group_root_identity.model_copy(
        update={"inode": intent.manager_control_group_root_identity.inode + 1}
    )
    observed_intent = intent.model_copy(update={"manager_control_group_root_identity": new_root})

    def dependencies(*, terminal: bool) -> dict[str, Any]:
        unit, filesystem, inventory = _batch_observers(
            capsule,
            (intent,),
            operations,
            terminal_ids=frozenset({intent.process_use_id}) if terminal else frozenset(),
        )
        return {
            "recovery_fence": _fence(journal, operations),
            "stop_guard": _StopGuard(),
            "_manager_factory": _factory(observed_intent, capsule, operations),
            "_unit_observer": unit,
            "_subtree_observer": filesystem,
            "_inventory_observer": inventory,
            "_clock": lambda: NOW + timedelta(seconds=30),
            "stored_boot_id": stored_boot,
            "current_boot_id": current_boot,
        }

    first = await recover_profile_process_uses(
        intent.runtime_id,
        intent.owner_generation,
        intent.profile_id,
        capsule,
        journal,
        **dependencies(terminal=False),
    )
    assert first.recovered_process_use_ids == (intent.process_use_id,)
    assert len(journal.record.events) == 1
    assert journal.record.events[0].event_kind == "PROVEN_EMPTY"
    validated = validate_process_use_record(
        journal.record,
        capsule,
        intent.runtime_id,
        intent.owner_generation,
        intent.profile_id,
        stored_boot_id=stored_boot,
        current_boot_id=current_boot,
    )
    assert validated.terminal
    with pytest.raises((ValueError, ProcessUseRecoveryError)):
        validate_process_use_record(
            journal.record,
            capsule,
            intent.runtime_id,
            intent.owner_generation,
            intent.profile_id,
            stored_boot_id=stored_boot,
            current_boot_id=stored_boot,
        )

    second = await recover_profile_process_uses(
        intent.runtime_id,
        intent.owner_generation,
        intent.profile_id,
        capsule,
        journal,
        **dependencies(terminal=True),
    )
    assert second.events == ()
    assert second.already_proven_empty_ids == (intent.process_use_id,)
    assert len(journal.record.events) == 1


@pytest.mark.asyncio
async def test_profile_batch_pages_records_and_matches_all_known_scope_units(
    tmp_path: Path,
) -> None:
    capsule, first, _parent, journal = _setup(tmp_path)
    second = _add_use(capsule, journal)
    _add_other_profile_record(capsule, journal)
    intents = (first, second)
    operations: list[str] = []
    unit_observer, subtree, inventory = _batch_observers(capsule, intents, operations)

    def acquire(checked_capsule: Any, profile_id: str) -> Any:
        operations.append("lock")
        return acquire_profile_recovery_lock(checked_capsule, profile_id)

    result = await recover_profile_process_uses(
        first.runtime_id,
        first.owner_generation,
        first.profile_id,
        capsule,
        journal,
        recovery_fence=_fence(journal, operations),
        stop_guard=_StopGuard(),
        _manager_factory=_factory(first, capsule, operations),
        _lock_acquirer=acquire,
        _unit_observer=unit_observer,
        _subtree_observer=subtree,
        _inventory_observer=inventory,
        _clock=lambda: NOW + timedelta(seconds=40),
    )

    assert set(result.recovered_process_use_ids) == {item.process_use_id for item in intents}
    assert len(result.events) == 2
    assert {item.unit_name for item in result.profile_inventory.entries} == {
        item.unit_name for item in intents
    }
    assert journal.page_calls >= 6
    lock_position = operations.index("lock") if "lock" in operations else len(operations)
    first_snapshots = [
        index
        for index, operation in enumerate(operations)
        if operation.startswith("subtree-") and operation.endswith("-1")
    ]
    assert len(first_snapshots) == 2
    assert max(first_snapshots) < lock_position


@pytest.mark.asyncio
async def test_partial_append_retry_skips_proven_record_and_rechecks_it(
    tmp_path: Path,
) -> None:
    capsule, first, _parent, journal = _setup(tmp_path)
    second = _add_use(capsule, journal)
    intents = (first, second)
    journal.fail_append_at = 1

    def run_once(terminal_ids: frozenset[str], operations: list[str]) -> Any:
        unit_observer, subtree, inventory = _batch_observers(
            capsule, intents, operations, terminal_ids=terminal_ids
        )
        return recover_profile_process_uses(
            first.runtime_id,
            first.owner_generation,
            first.profile_id,
            capsule,
            journal,
            recovery_fence=_fence(journal, operations),
            stop_guard=_StopGuard(),
            _manager_factory=_factory(first, capsule, operations),
            _unit_observer=unit_observer,
            _subtree_observer=subtree,
            _inventory_observer=inventory,
            _clock=lambda: NOW + timedelta(seconds=50),
        )

    first_operations: list[str] = []
    with pytest.raises(OSError, match="injected append failure"):
        await run_once(frozenset(), first_operations)
    terminal_id = min(record.intent.process_use_id for record in journal.records.values())
    assert len(journal.records[terminal_id].events) == 1
    journal.fail_append_at = None

    retry_operations: list[str] = []
    retry = await run_once(frozenset({terminal_id}), retry_operations)
    assert retry.already_proven_empty_ids == (terminal_id,)
    assert len(retry.events) == 1
    assert len(journal.records[first.process_use_id].events) == 1
    assert len(journal.records[second.process_use_id].events) == 1
    assert any(operation.startswith(f"unit-{terminal_id}-") for operation in retry_operations)


@pytest.mark.asyncio
async def test_committed_proven_empty_append_with_lost_ack_retries_without_duplicate(
    tmp_path: Path,
) -> None:
    capsule, first, _parent, journal = _setup(tmp_path)
    second = _add_use(capsule, journal)
    intents = (first, second)
    journal.lose_append_ack_at = 0

    def run_once(terminal_ids: frozenset[str], operations: list[str]) -> Any:
        unit_observer, subtree, inventory = _batch_observers(
            capsule, intents, operations, terminal_ids=terminal_ids
        )
        return recover_profile_process_uses(
            first.runtime_id,
            first.owner_generation,
            first.profile_id,
            capsule,
            journal,
            recovery_fence=_fence(journal, operations),
            stop_guard=_StopGuard(),
            _manager_factory=_factory(first, capsule, operations),
            _unit_observer=unit_observer,
            _subtree_observer=subtree,
            _inventory_observer=inventory,
            _clock=lambda: NOW + timedelta(seconds=60),
        )

    first_operations: list[str] = []
    with pytest.raises(OSError, match="injected lost append acknowledgement"):
        await run_once(frozenset(), first_operations)

    terminal_ids = {
        process_use_id
        for process_use_id, record in journal.records.items()
        if any(event.event_kind == "PROVEN_EMPTY" for event in record.events)
    }
    assert len(terminal_ids) == 1
    terminal_id = next(iter(terminal_ids))
    assert len(journal.records[terminal_id].events) == 1
    assert journal.records[terminal_id].events[0].event_kind == "PROVEN_EMPTY"
    assert [event.process_use_id for event in journal.appended] == [terminal_id]

    journal.lose_append_ack_at = None
    retry_operations: list[str] = []
    retry = await run_once(frozenset({terminal_id}), retry_operations)

    assert retry.already_proven_empty_ids == (terminal_id,)
    assert len(retry.events) == 1
    assert {event.process_use_id for event in retry.events} == {
        first.process_use_id,
        second.process_use_id,
    } - {terminal_id}
    assert f"unit-{terminal_id}-1" in retry_operations
    assert f"unit-{terminal_id}-2" in retry_operations

    for intent in intents:
        history = journal.records[intent.process_use_id].events
        assert sum(event.event_kind == "PROVEN_EMPTY" for event in history) == 1
        assert (
            sum(
                event.event_kind == "PROVEN_EMPTY" and event.process_use_id == intent.process_use_id
                for event in journal.appended
            )
            == 1
        )
