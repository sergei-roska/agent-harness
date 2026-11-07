"""Format-4 capsule storage and v3 migration tests."""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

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
