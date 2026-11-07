"""Format-4 capsule storage and v3 migration tests."""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import pytest
from test_live_action_journal import (
    allow_decision,
    live_intent,
    live_setup,
    raw_rows,
)

from agent_harness.contracts import ProviderEventBatch, ProviderExecutionResult
from agent_harness.providers import ProviderAdapterResult
from agent_harness.state import (
    InvocationStoreConflict,
    SQLiteConfigurationStore,
    SQLiteExecutionStore,
    SQLiteProviderInvocationStore,
    StorageCorruptionError,
    UnsupportedStorageFormat,
    migrate_provider_invocation_store_v2_to_v3,
    migrate_provider_invocation_store_v3_to_v4,
)
from agent_harness.state.invocations import (
    ProviderProcessUseEventInput,
    ProviderProcessUseIntent,
)

NOW = datetime(2026, 10, 23, 12, tzinfo=UTC)


def _make_v3_store(tmp_path: Path) -> tuple[Path, SQLiteExecutionStore]:
    plan, store, _ = live_setup(tmp_path)
    store.register_invocation(plan)
    store.mark_dispatched(plan.key)
    intent = live_intent(plan, "v4-migration")
    store.record_live_intent(plan.key, intent)
    store.record_live_decision(plan.key, intent, allow_decision())
    result = ProviderExecutionResult(
        request_id=plan.request.request_id,
        scope=plan.request.scope,
        attempt_id=plan.request.attempt_id,
        outcome="UNKNOWN",
        observed_at=NOW,
        effects="UNKNOWN",
        provider_session_ref="thread.v4-migration",
    )
    store.record_response(
        plan.key,
        ProviderAdapterResult(exchange=ProviderEventBatch(request=plan.request, result=result)),
    )
    config = SQLiteConfigurationStore(tmp_path / "config.sqlite")
    execution = SQLiteExecutionStore(tmp_path / "execution.sqlite", config)
    path = tmp_path / "live.sqlite"
    migrate_provider_invocation_store_v2_to_v3(path, execution)
    return path, execution


def _v4_store(tmp_path: Path) -> SQLiteProviderInvocationStore:
    configuration = SQLiteConfigurationStore(tmp_path / "config-v4.sqlite")
    execution = SQLiteExecutionStore(tmp_path / "execution-v4.sqlite", configuration)
    return SQLiteProviderInvocationStore(tmp_path / "v4.sqlite", execution, format_version=4)


def _store_process_capsule(
    store: SQLiteProviderInvocationStore, runtime_id: str, generation: int
) -> str:
    return store.store_generation_capsule(runtime_id, generation, b'"opaque-capsule"')


def _process_use_intent(
    store: SQLiteProviderInvocationStore,
    process_use_id: str,
    *,
    runtime_id: str = "runtime.process",
    generation: int = 1,
    unit_name: str | None = None,
    payload: bytes = b'{"purpose":"TASK"}',
) -> ProviderProcessUseIntent:
    capsule_digest = _store_process_capsule(store, runtime_id, generation)
    return ProviderProcessUseIntent(
        process_use_id=process_use_id,
        runtime_id=runtime_id,
        owner_generation=generation,
        capsule_digest=capsule_digest,
        provider_id="provider.codex",
        profile_id="profile.alpha",
        unit_name=unit_name or f"agent-harness-{process_use_id}.scope",
        intent_payload=payload,
        intent_at=NOW,
    )


def _process_use_event(
    process_use_id: str,
    sequence: int,
    event_kind: Literal["OBSERVED", "PROVEN_EMPTY"],
    payload: bytes,
    *,
    seconds: int = 0,
) -> ProviderProcessUseEventInput:
    return ProviderProcessUseEventInput(
        process_use_id=process_use_id,
        sequence=sequence,
        event_kind=event_kind,
        event_payload=payload,
        recorded_at=NOW + timedelta(seconds=seconds),
    )


def test_v3_to_v4_migration_preserves_existing_invocation_and_action_bytes(
    tmp_path: Path,
) -> None:
    path, execution = _make_v3_store(tmp_path)
    invocation_sql = (
        "SELECT project_id, task_id, run_id, attempt_id, request_id, plan_json, record_json, "
        "receipt_digest, provider_session_ref FROM invocations "
        "ORDER BY project_id, task_id, run_id, attempt_id"
    )
    action_sql = (
        "SELECT project_id, task_id, run_id, attempt_id, sequence, kind, action_id, intent_json, "
        "decision_source, decision, reason, answer_sent_json, recorded_at "
        "FROM invocation_live_actions ORDER BY project_id, task_id, run_id, attempt_id, sequence"
    )
    old_invocations = raw_rows(path, invocation_sql)
    old_actions = raw_rows(path, action_sql)
    migrate_provider_invocation_store_v3_to_v4(path, execution)
    assert raw_rows(path, invocation_sql) == old_invocations
    assert raw_rows(path, action_sql) == old_actions
    assert raw_rows(path, "PRAGMA user_version") == [(4,)]
    assert raw_rows(path, "SELECT value FROM metadata WHERE key='format_version'") == [("4",)]
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteProviderInvocationStore(path, execution, format_version=3)
    SQLiteProviderInvocationStore(path, execution, format_version=4)


def test_v3_to_v4_accepts_lowercase_sql_keywords_in_invocation_schema(
    tmp_path: Path,
) -> None:
    path, execution = _make_v3_store(tmp_path)
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA writable_schema=ON")
        connection.execute(
            "UPDATE sqlite_master SET sql=replace(sql, 'TEXT', 'text') "
            "WHERE type='table' AND name='invocations'"
        )
    SQLiteProviderInvocationStore(path, execution, format_version=3)
    migrate_provider_invocation_store_v3_to_v4(path, execution)
    SQLiteProviderInvocationStore(path, execution, format_version=4)


def test_v3_to_v4_failure_rolls_back_to_byte_identical_v3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path, execution = _make_v3_store(tmp_path)
    before = path.read_bytes()
    original_validate = SQLiteProviderInvocationStore._validate_format

    def fail_after_v4_ddl(
        connection: sqlite3.Connection,
        tables: set[str],
        objects: set[tuple[str, str]],
        version: int,
    ) -> None:
        if version == 4:
            raise StorageCorruptionError("injected v4 validation failure")
        original_validate(connection, tables, objects, version)

    monkeypatch.setattr(
        SQLiteProviderInvocationStore, "_validate_format", staticmethod(fail_after_v4_ddl)
    )
    with pytest.raises(StorageCorruptionError, match="injected"):
        migrate_provider_invocation_store_v3_to_v4(path, execution)
    assert path.read_bytes() == before
    SQLiteProviderInvocationStore(path, execution, format_version=3)


def test_v3_to_v4_corrupt_record_refuses_migration_without_rewrite(tmp_path: Path) -> None:
    path, execution = _make_v3_store(tmp_path)
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE invocations SET receipt_digest=?", ("0" * 64,))
    before = path.read_bytes()
    with pytest.raises(StorageCorruptionError):
        migrate_provider_invocation_store_v3_to_v4(path, execution)
    assert path.read_bytes() == before
    assert raw_rows(path, "PRAGMA user_version") == [(3,)]


def test_v3_and_v4_openers_refuse_opposite_formats_without_mutation(tmp_path: Path) -> None:
    configuration = SQLiteConfigurationStore(tmp_path / "config.sqlite")
    execution = SQLiteExecutionStore(tmp_path / "execution.sqlite", configuration)
    v3_path = tmp_path / "v3.sqlite"
    SQLiteProviderInvocationStore(v3_path, execution, format_version=3)
    v3_bytes = v3_path.read_bytes()
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteProviderInvocationStore(v3_path, execution, format_version=4)
    assert v3_path.read_bytes() == v3_bytes

    v4_path = tmp_path / "v4.sqlite"
    SQLiteProviderInvocationStore(v4_path, execution, format_version=4)
    v4_bytes = v4_path.read_bytes()
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteProviderInvocationStore(v4_path, execution, format_version=3)
    assert v4_path.read_bytes() == v4_bytes


def test_v4_schema_validation_preserves_event_kind_literal_case(tmp_path: Path) -> None:
    configuration = SQLiteConfigurationStore(tmp_path / "config.sqlite")
    execution = SQLiteExecutionStore(tmp_path / "execution.sqlite", configuration)
    path = tmp_path / "v4.sqlite"
    SQLiteProviderInvocationStore(path, execution, format_version=4)
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA writable_schema=ON")
        connection.execute(
            "UPDATE sqlite_master SET sql=replace(sql, 'OBSERVED', 'observed') "
            "WHERE type='table' AND name='provider_process_use_events'"
        )
    mutated = path.read_bytes()
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteProviderInvocationStore(path, execution, format_version=4)
    assert path.read_bytes() == mutated


def test_v4_schema_validation_preserves_trigger_literal_whitespace(tmp_path: Path) -> None:
    configuration = SQLiteConfigurationStore(tmp_path / "config.sqlite")
    execution = SQLiteExecutionStore(tmp_path / "execution.sqlite", configuration)
    path = tmp_path / "v4.sqlite"
    SQLiteProviderInvocationStore(path, execution, format_version=4)
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA writable_schema=ON")
        connection.execute(
            "UPDATE sqlite_master SET sql=replace(sql, 'is append-only', 'is  append-only') "
            "WHERE type='trigger' AND name='generation_capsules_no_update'"
        )
    mutated = path.read_bytes()
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteProviderInvocationStore(path, execution, format_version=4)
    assert path.read_bytes() == mutated


def test_capsule_storage_is_opaque_bounded_idempotent_and_conflict_checked(
    tmp_path: Path,
) -> None:
    store = _v4_store(tmp_path)
    payload = b'{"candidate_generation":1,"runtime_id":"runtime.capsule"}'
    digest = hashlib.sha256(payload).hexdigest()
    assert store.store_generation_capsule("runtime.capsule", 1, payload) == digest
    assert store.store_generation_capsule("runtime.capsule", 1, payload) == digest
    assert store.get_generation_capsule("runtime.capsule", 1) == payload
    with pytest.raises(InvocationStoreConflict):
        store.store_generation_capsule(
            "runtime.capsule", 1, b'{"candidate_generation":1,"runtime_id":"runtime.other"}'
        )
    with pytest.raises(ValueError, match="ASCII"):
        store.store_generation_capsule("runtime.capsule", 2, b"\xff")
    with pytest.raises(ValueError, match="byte bound"):
        store.store_generation_capsule("runtime.capsule", 2, b"x" * (1024 * 1024 + 1))


def test_capsule_read_detects_digest_corruption(tmp_path: Path) -> None:
    store = _v4_store(tmp_path)
    store.store_generation_capsule("runtime.capsule", 1, b"capsule")
    with sqlite3.connect(tmp_path / "v4.sqlite") as connection:
        connection.execute("DROP TRIGGER generation_capsules_no_update")
        connection.execute(
            "UPDATE generation_capsules SET payload=? WHERE runtime_id=? AND generation=?",
            (b"tampered", "runtime.capsule", 1),
        )
    with pytest.raises(StorageCorruptionError, match="digest does not match"):
        store.get_generation_capsule("runtime.capsule", 1)


def test_format_four_process_use_schema_has_frozen_keys_foreign_keys_and_triggers(
    tmp_path: Path,
) -> None:
    store = _v4_store(tmp_path)
    capsule = b"opaque-capsule"
    capsule_digest = store.store_generation_capsule("runtime.schema", 2, capsule)
    intent = (
        b'{"invocation_key":{"attempt_id":"attempt.one","project_id":"project.one",'
        b'"run_id":"run.one","task_id":"task.one"},"purpose":"TASK"}'
    )
    intent_digest = hashlib.sha256(intent).hexdigest()
    observed = b'{"control_group":"/user.slice/task","invocation_id":"invocation.one"}'
    observed_digest = hashlib.sha256(observed).hexdigest()
    with sqlite3.connect(tmp_path / "v4.sqlite") as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute(
            "INSERT INTO provider_process_uses VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "process.use.one",
                "runtime.schema",
                2,
                capsule_digest,
                "provider.codex",
                "profile.one",
                "agent-harness-profile-one-token.scope",
                intent,
                intent_digest,
                "2026-11-07T12:00:00Z",
            ),
        )
        connection.execute(
            "INSERT INTO provider_process_use_events VALUES (?, ?, ?, ?, ?, ?)",
            (
                "process.use.one",
                1,
                "OBSERVED",
                observed,
                observed_digest,
                "2026-11-07T12:00:01Z",
            ),
        )
        for table in (
            "generation_capsules",
            "provider_process_uses",
            "provider_process_use_events",
        ):
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                connection.execute(f"UPDATE {table} SET rowid=rowid")
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                connection.execute(f"DELETE FROM {table}")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO provider_process_use_events VALUES (?, ?, ?, ?, ?, ?)",
                (
                    "process.use.one",
                    2,
                    "STARTED",
                    b"{}",
                    hashlib.sha256(b"{}").hexdigest(),
                    "2026-11-07T12:00:02Z",
                ),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO provider_process_uses VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "process.use.orphan",
                    "runtime.schema",
                    2,
                    "0" * 64,
                    "provider.codex",
                    "profile.two",
                    "agent-harness-profile-two-token.scope",
                    intent,
                    intent_digest,
                    "2026-11-07T12:00:03Z",
                ),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO provider_process_uses VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "process.use.large",
                    "runtime.schema",
                    2,
                    capsule_digest,
                    "provider.codex",
                    "profile.large",
                    "agent-harness-profile-large-token.scope",
                    b"x" * (1024 * 1024 + 1),
                    hashlib.sha256(b"large").hexdigest(),
                    "2026-11-07T12:00:04Z",
                ),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO provider_process_use_events VALUES (?, ?, ?, ?, ?, ?)",
                (
                    "process.use.one",
                    2,
                    "OBSERVED",
                    b"x" * (1024 * 1024 + 1),
                    hashlib.sha256(b"large").hexdigest(),
                    "2026-11-07T12:00:05Z",
                ),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO provider_process_uses VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "process.use.two",
                    "runtime.schema",
                    2,
                    capsule_digest,
                    "provider.codex",
                    "profile.two",
                    "agent-harness-profile-one-token.scope",
                    intent,
                    intent_digest,
                    "2026-11-07T12:00:06Z",
                ),
            )
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert store.get_generation_capsule("runtime.schema", 2) == capsule


def test_process_use_intent_requires_and_binds_retained_capsule(tmp_path: Path) -> None:
    store = _v4_store(tmp_path)
    intent = _process_use_intent(store, "process.use.one")
    retained = store.create_process_use_intent(intent)
    assert retained.intent == intent
    assert retained.intent_digest == hashlib.sha256(intent.intent_payload).hexdigest()
    assert retained.events == ()
    assert store.create_process_use_intent(intent) == retained
    assert store.get_process_use(intent.process_use_id) == retained

    with pytest.raises(InvocationStoreConflict, match="different intent"):
        store.create_process_use_intent(intent.model_copy(update={"profile_id": "profile.other"}))
    other_id_same_unit = intent.model_copy(update={"process_use_id": "process.use.two"})
    with pytest.raises(InvocationStoreConflict, match="unit name"):
        store.create_process_use_intent(other_id_same_unit)

    unretained = intent.model_copy(
        update={
            "process_use_id": "process.use.missing",
            "owner_generation": 2,
            "unit_name": "agent-harness-missing-token.scope",
        }
    )
    with pytest.raises(InvocationStoreConflict, match="capsule reference"):
        store.create_process_use_intent(unretained)
    assert store.get_process_use("process.use.missing") is None


def test_process_use_event_transitions_and_exact_retries(tmp_path: Path) -> None:
    store = _v4_store(tmp_path)
    observed_intent = _process_use_intent(store, "process.use.observed")
    store.create_process_use_intent(observed_intent)
    observed = _process_use_event(
        observed_intent.process_use_id,
        1,
        "OBSERVED",
        b'{"control_group":"/user.slice/task","invocation_id":"invocation.one"}',
    )
    retained_observed = store.append_process_use_event(observed)
    assert retained_observed.event_digest == hashlib.sha256(observed.event_payload).hexdigest()
    assert store.append_process_use_event(observed) == retained_observed

    proven_empty = _process_use_event(
        observed_intent.process_use_id,
        2,
        "PROVEN_EMPTY",
        b'{"cgroup_empty":true,"unit_absent":false}',
        seconds=1,
    )
    retained_empty = store.append_process_use_event(proven_empty)
    observed_record = store.get_process_use(observed_intent.process_use_id)
    assert observed_record is not None
    assert retained_empty == observed_record.events[1]
    assert store.append_process_use_event(proven_empty) == retained_empty
    with pytest.raises(InvocationStoreConflict, match="already terminal"):
        store.append_process_use_event(
            _process_use_event(
                observed_intent.process_use_id,
                3,
                "PROVEN_EMPTY",
                b'{"cgroup_empty":true,"unit_absent":false}',
                seconds=2,
            )
        )
    with pytest.raises(InvocationStoreConflict, match="different data"):
        store.append_process_use_event(
            _process_use_event(
                observed_intent.process_use_id,
                1,
                "OBSERVED",
                b'{"control_group":"/user.slice/other","invocation_id":"invocation.one"}',
            )
        )

    direct_empty_intent = _process_use_intent(store, "process.use.direct-empty")
    store.create_process_use_intent(direct_empty_intent)
    direct_empty = _process_use_event(
        direct_empty_intent.process_use_id,
        1,
        "PROVEN_EMPTY",
        b'{"cgroup_empty":true,"unit_absent":true}',
    )
    retained_direct_empty = store.append_process_use_event(direct_empty)
    direct_empty_record = store.get_process_use(direct_empty_intent.process_use_id)
    assert direct_empty_record is not None
    assert retained_direct_empty == direct_empty_record.events[0]
    with pytest.raises(InvocationStoreConflict, match="transition is invalid"):
        store.append_process_use_event(
            _process_use_event(
                direct_empty_intent.process_use_id,
                2,
                "PROVEN_EMPTY",
                b'{"cgroup_empty":true,"unit_absent":true}',
                seconds=1,
            )
        )

    unresolved_intent = _process_use_intent(store, "process.use.unresolved")
    store.create_process_use_intent(unresolved_intent)
    with pytest.raises(InvocationStoreConflict, match="contiguous"):
        store.append_process_use_event(
            _process_use_event(
                unresolved_intent.process_use_id,
                2,
                "OBSERVED",
                b'{"control_group":"/user.slice/task","invocation_id":"invocation.two"}',
            )
        )


@pytest.mark.parametrize(
    "payload",
    [
        b'{"purpose":"TASK","purpose":"QUOTA"}',
        b'{ "purpose":"TASK"}',
        b'{"purpose":"TASK","bad":NaN}',
        b"[]",
        b'{"purpose":"TASK"}\xff',
        b'{"nested":' + b"[" * 20000 + b"0" + b"]" * 20000 + b"}",
        b"x" * (1024 * 1024 + 1),
    ],
)
def test_process_use_intent_rejects_noncanonical_payload_without_retaining_row(
    tmp_path: Path, payload: bytes
) -> None:
    store = _v4_store(tmp_path)
    intent = _process_use_intent(store, "process.use.invalid", payload=payload)
    with pytest.raises(ValueError):
        store.create_process_use_intent(intent)
    assert store.get_process_use(intent.process_use_id) is None


def test_process_use_pages_are_keyset_ordered_and_snapshot_stable(tmp_path: Path) -> None:
    store = _v4_store(tmp_path)
    for process_use_id in ("process.use.a", "process.use.c", "process.use.e"):
        intent = _process_use_intent(store, process_use_id)
        store.create_process_use_intent(intent)
    first = store.list_process_uses("runtime.process", 1, limit=1)
    assert [record.intent.process_use_id for record in first.records] == ["process.use.a"]
    assert first.next_cursor is not None

    inserted = _process_use_intent(store, "process.use.b")
    store.create_process_use_intent(inserted)
    second = store.list_process_uses("runtime.process", 1, limit=2, cursor=first.next_cursor)
    assert [record.intent.process_use_id for record in second.records] == [
        "process.use.c",
        "process.use.e",
    ]
    assert second.next_cursor is None
    with pytest.raises(ValueError, match="does not match"):
        store.list_process_uses("runtime.other", 1, cursor=first.next_cursor)
    with pytest.raises(ValueError, match="between 1 and 256"):
        store.list_process_uses("runtime.process", 1, limit=257)


def test_process_use_read_detects_stored_digest_corruption(tmp_path: Path) -> None:
    store = _v4_store(tmp_path)
    intent = _process_use_intent(store, "process.use.corrupt")
    store.create_process_use_intent(intent)
    with sqlite3.connect(tmp_path / "v4.sqlite") as connection:
        connection.execute("DROP TRIGGER provider_process_uses_no_update")
        connection.execute(
            "UPDATE provider_process_uses SET intent_digest=? WHERE process_use_id=?",
            ("0" * 64, intent.process_use_id),
        )
    with pytest.raises(StorageCorruptionError, match="stored process-use record is invalid"):
        store.get_process_use(intent.process_use_id)


def test_process_use_read_detects_event_digest_and_capsule_fk_corruption(
    tmp_path: Path,
) -> None:
    store = _v4_store(tmp_path)
    intent = _process_use_intent(store, "process.use.corrupt-event")
    store.create_process_use_intent(intent)
    store.append_process_use_event(
        _process_use_event(
            intent.process_use_id,
            1,
            "OBSERVED",
            b'{"control_group":"/user.slice/task","invocation_id":"invocation.one"}',
        )
    )
    with sqlite3.connect(tmp_path / "v4.sqlite") as connection:
        connection.execute("DROP TRIGGER provider_process_use_events_no_update")
        connection.execute(
            "UPDATE provider_process_use_events SET event_digest=? WHERE process_use_id=?",
            ("0" * 64, intent.process_use_id),
        )
    with pytest.raises(StorageCorruptionError, match="stored process-use record is invalid"):
        store.get_process_use(intent.process_use_id)

    with sqlite3.connect(tmp_path / "v4.sqlite") as connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("DROP TRIGGER provider_process_uses_no_update")
        connection.execute(
            "UPDATE provider_process_uses SET capsule_digest=? WHERE process_use_id=?",
            ("0" * 64, intent.process_use_id),
        )
    with pytest.raises(StorageCorruptionError, match="foreign key"):
        store.list_process_uses("runtime.process", 1)


def test_process_use_loader_caps_event_reads_and_rejects_overflow_before_decode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _v4_store(tmp_path)
    intent = _process_use_intent(store, "process.use.too-many-events")
    store.create_process_use_intent(intent)
    with sqlite3.connect(tmp_path / "v4.sqlite") as connection:
        for sequence, event_kind, payload in (
            (1, "OBSERVED", b'{"invocation_id":"invocation.one"}'),
            (2, "PROVEN_EMPTY", b'{"empty":true}'),
            (3, "PROVEN_EMPTY", b"not-json"),
        ):
            connection.execute(
                "INSERT INTO provider_process_use_events VALUES (?, ?, ?, ?, ?, ?)",
                (
                    intent.process_use_id,
                    sequence,
                    event_kind,
                    payload,
                    hashlib.sha256(payload).hexdigest(),
                    f"2026-10-23T12:00:0{sequence}+00:00",
                ),
            )

    statements: list[str] = []
    original_connect = sqlite3.connect

    class ObservedConnection(sqlite3.Connection):
        def set_trace_callback(self, callback: Callable[[str], object] | None) -> None:
            def observe(statement: str) -> None:
                statements.append(statement)
                if callback is not None:
                    callback(statement)

            super().set_trace_callback(observe)

    def observed_connect(database: str | Path, *args: Any, **kwargs: Any) -> sqlite3.Connection:
        connection = original_connect(database, *args, factory=ObservedConnection, **kwargs)
        connection.set_trace_callback(lambda _statement: None)
        return connection

    monkeypatch.setattr(sqlite3, "connect", observed_connect)
    with pytest.raises(StorageCorruptionError, match="exceeds the two-event limit"):
        store.get_process_use(intent.process_use_id)
    event_queries = [
        statement for statement in statements if "FROM provider_process_use_events" in statement
    ]
    assert len(event_queries) == 1
    assert "ORDER BY sequence LIMIT 3" in event_queries[0]
