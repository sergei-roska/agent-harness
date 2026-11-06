import os
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from multiprocessing import get_context
from pathlib import Path
from typing import Any

import pytest

from agent_harness.contracts.runtime import (
    LocalProcessIdentity,
    RuntimeCommand,
    RuntimeOwnerIdentity,
)
from agent_harness.runtime import EmptyOwnerController, EmptyOwnerStorageError
from agent_harness.state import (
    RuntimeControlWriteRequest,
    SQLiteRuntimeControlStore,
    StorageUnavailable,
    UnsupportedStorageFormat,
)
from agent_harness.state.runtime_control import ClaimStart, RegisterCommand


def _command() -> RuntimeCommand:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    return RuntimeCommand.model_validate(
        {
            "command_id": "command.start",
            "runtime_id": "runtime.test",
            "actor_ref": "actor.test",
            "operation": "START",
            "target_generation": 0,
            "requested_at": now,
            "deadline": now + timedelta(seconds=60),
        }
    )


class _CommitProxy:
    def __init__(self, connection: sqlite3.Connection, phase: str) -> None:
        self._connection = connection
        self._phase = phase

    def __getattr__(self, name: str) -> Any:
        return getattr(self._connection, name)

    def commit(self) -> None:
        if self._phase == "before":
            os._exit(71)
        self._connection.commit()
        os._exit(72)


class _InitializationExitStore(SQLiteRuntimeControlStore):
    exit_phase = "before"

    @contextmanager
    def _connection(self, *, validate: bool = True) -> Iterator[sqlite3.Connection]:
        with super()._connection(validate=validate) as connection:
            if validate:
                yield connection
            else:
                yield _CommitProxy(connection, self.exit_phase)  # type: ignore[misc]


class _MutationExitStore(SQLiteRuntimeControlStore):
    exit_phase = "before"

    @contextmanager
    def _connection(self, *, validate: bool = True) -> Iterator[sqlite3.Connection]:
        with super()._connection(validate=validate) as connection:
            if validate:
                yield _CommitProxy(connection, self.exit_phase)  # type: ignore[misc]
            else:
                yield connection


class _ModeStringEnum(StrEnum):
    EMPTY = "EMPTY_OWNER_ONLY"


class _ModeString(str):
    pass


def _initialize_and_exit(path: str, mode: str, phase: str) -> None:
    _InitializationExitStore.exit_phase = phase
    _InitializationExitStore(Path(path), "runtime.test", mode=mode)


def _initialize(path: str, mode: str, start_event: Any, result_queue: Any) -> None:
    start_event.wait()
    try:
        store = SQLiteRuntimeControlStore(Path(path), "runtime.test", mode=mode)
    except Exception as error:
        result_queue.put(type(error).__name__)
    else:
        result_queue.put(store.mode)


def _mutate_and_exit(path: str, mode: str, phase: str) -> None:
    _MutationExitStore.exit_phase = phase
    store = _MutationExitStore(
        Path(path),
        "runtime.test",
        mode=mode,
        clock=lambda: datetime(2026, 10, 25, tzinfo=UTC),
    )
    request = RuntimeControlWriteRequest(
        write_id="fixture.process.register",
        runtime_id="runtime.test",
        expected_revision=0,
        operation=RegisterCommand(command=_command()),
    )
    store.apply(request)


def _request() -> RuntimeControlWriteRequest:
    return RuntimeControlWriteRequest(
        write_id="write.fixture.register",
        runtime_id="runtime.test",
        expected_revision=0,
        operation=RegisterCommand(command=_command()),
    )


def _set_metadata(path: Path, key: str, value: str) -> None:
    with sqlite3.connect(path) as db:
        db.execute("UPDATE metadata SET value=? WHERE key=?", (value, key))


@pytest.mark.parametrize("corruption", ["missing", "extra", "oversized"])
def test_constructor_rejects_malformed_metadata_without_repair(
    tmp_path: Path, corruption: str
) -> None:
    path = tmp_path / "runtime.sqlite"
    SQLiteRuntimeControlStore(path, "runtime.test")
    with sqlite3.connect(path) as db:
        if corruption == "missing":
            db.execute("DELETE FROM metadata WHERE key='mode'")
        elif corruption == "extra":
            db.execute("INSERT INTO metadata VALUES ('unknown', 'value')")
        else:
            db.execute("PRAGMA ignore_check_constraints=ON")
            db.execute("UPDATE metadata SET value=? WHERE key='mode'", ("x" * 129,))
    before = path.read_bytes()

    with pytest.raises(UnsupportedStorageFormat):
        SQLiteRuntimeControlStore(path, "runtime.test")

    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "mode",
    [
        "",
        "fixture_dispatch",
        "EMPTY_OWNER_ONLY ",
        None,
        b"EMPTY_OWNER_ONLY",
        _ModeString("EMPTY_OWNER_ONLY"),
        _ModeStringEnum.EMPTY,
        True,
        1,
        [],
    ],
)
def test_invalid_mode_fails_before_path_or_clock_io(tmp_path: Path, mode: object) -> None:
    path = tmp_path / "not-created.sqlite"
    clock_calls = 0

    def clock() -> datetime:
        nonlocal clock_calls
        clock_calls += 1
        raise AssertionError("invalid mode must fail before clock use")

    with pytest.raises(
        ValueError,
        match="mode must be EMPTY_OWNER_ONLY, FIXTURE_DISPATCH, or PRODUCT_DISPATCH",
    ):
        SQLiteRuntimeControlStore(path, "runtime.test", mode=mode, clock=clock)  # type: ignore[arg-type]

    assert not path.exists()
    assert clock_calls == 0


def test_mode_is_keyword_only_read_only_and_default_remains_empty_owner(tmp_path: Path) -> None:
    path = tmp_path / "runtime.sqlite"
    store = SQLiteRuntimeControlStore(path, "runtime.test")

    assert store.mode == "EMPTY_OWNER_ONLY"
    with pytest.raises(AttributeError):
        store.mode = "FIXTURE_DISPATCH"  # type: ignore[misc]
    with pytest.raises(TypeError):
        SQLiteRuntimeControlStore(tmp_path / "other.sqlite", "runtime.test", "FIXTURE_DISPATCH")  # type: ignore[misc]
    with sqlite3.connect(path) as db:
        assert dict(db.execute("SELECT key,value FROM metadata"))["mode"] == "EMPTY_OWNER_ONLY"


def test_fixture_mode_reopens_and_replays_original_receipt(tmp_path: Path) -> None:
    path = tmp_path / "runtime.sqlite"
    now = datetime(2026, 10, 25, tzinfo=UTC)
    request = _request()
    store = SQLiteRuntimeControlStore(
        path, "runtime.test", mode="FIXTURE_DISPATCH", clock=lambda: now
    )
    receipt = store.apply(request)

    reopened = SQLiteRuntimeControlStore(
        path, "runtime.test", mode="FIXTURE_DISPATCH", clock=lambda: now
    )
    assert reopened.mode == "FIXTURE_DISPATCH"
    assert reopened.get_head().revision == 1
    assert reopened.get_receipt(request.write_id) == receipt
    assert reopened.apply(request) == receipt


@pytest.mark.parametrize(
    "key,value", [("mode", "EMPTY_OWNER_ONLY"), ("runtime_id", "runtime.other")]
)
@pytest.mark.parametrize(
    "operation",
    [
        "get_head",
        "get_command",
        "get_command_revision",
        "get_owner_revision",
        "get_receipt",
        "list_commands",
        "apply_new",
        "apply_replay",
    ],
)
def test_cached_store_rejects_identity_drift_without_mutation(
    tmp_path: Path, key: str, value: str, operation: str
) -> None:
    path = tmp_path / "runtime.sqlite"
    now = datetime(2026, 10, 25, tzinfo=UTC)
    store = SQLiteRuntimeControlStore(
        path, "runtime.test", mode="FIXTURE_DISPATCH", clock=lambda: now
    )
    request = _request()
    original = store.apply(request)
    _set_metadata(path, key, value)
    changed_bytes = path.read_bytes()
    calls = 0

    def clock() -> datetime:
        nonlocal calls
        calls += 1
        return now

    store._clock = clock
    calls_before = calls
    with pytest.raises(UnsupportedStorageFormat):
        if operation == "get_head":
            store.get_head()
        elif operation == "get_command":
            store.get_command("command.start")
        elif operation == "get_command_revision":
            store.get_command_revision("command.start", 1)
        elif operation == "get_owner_revision":
            store.get_owner_revision(1, 1)
        elif operation == "get_receipt":
            store.get_receipt(request.write_id)
        elif operation == "list_commands":
            store.list_commands()
        elif operation == "apply_new":
            store.apply(
                request.model_copy(update={"write_id": "write.new", "expected_revision": 1})
            )
        else:
            store.apply(request)

    assert calls == calls_before
    assert path.read_bytes() == changed_bytes
    assert original.revision == 1


def test_identity_validation_runs_inside_each_read_and_write_transaction(
    tmp_path: Path,
) -> None:
    class TransactionCheckingStore(SQLiteRuntimeControlStore):
        checks: list[bool] = []

        def _validate_identity(self, db: sqlite3.Connection) -> None:
            self.checks.append(db.in_transaction)
            super()._validate_identity(db)

    store = TransactionCheckingStore(tmp_path / "runtime.sqlite", "runtime.test")
    store.checks.clear()
    store.get_head()
    store.get_command("missing")
    store.get_command_revision("missing", 1)
    store.get_owner_revision(1, 1)
    store.get_receipt("missing")
    store.list_commands()
    store.apply(_request())

    assert store.checks == [True] * 7


@pytest.mark.parametrize("operation", ["read", "write"])
def test_transaction_rechecks_header_changed_after_connection_preflight(
    tmp_path: Path, operation: str
) -> None:
    class HeaderChangingStore(SQLiteRuntimeControlStore):
        change_header = False

        @contextmanager
        def _connection(self, *, validate: bool = True) -> Iterator[sqlite3.Connection]:
            with super()._connection(validate=validate) as db:
                if self.change_header:
                    db.execute("PRAGMA application_id=123456")
                    self.change_header = False
                yield db

    path = tmp_path / "runtime.sqlite"
    now = datetime(2026, 10, 25, tzinfo=UTC)
    store = HeaderChangingStore(path, "runtime.test", clock=lambda: now)
    store.change_header = True
    clock_calls = 0

    def clock() -> datetime:
        nonlocal clock_calls
        clock_calls += 1
        return now

    store._clock = clock
    if operation == "read":
        with pytest.raises(UnsupportedStorageFormat):
            store.get_head()
    else:
        with pytest.raises(UnsupportedStorageFormat):
            store.apply(_request())
    assert clock_calls == 0
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA application_id").fetchone()[0] == 123456
        assert db.execute("SELECT revision FROM control_head WHERE singleton=1").fetchone()[0] == 0


@pytest.mark.parametrize("mode", ["EMPTY_OWNER_ONLY", "FIXTURE_DISPATCH"])
def test_cross_mode_constructor_refusal_preserves_database(tmp_path: Path, mode: str) -> None:
    path = tmp_path / "runtime.sqlite"
    selected = "FIXTURE_DISPATCH" if mode == "EMPTY_OWNER_ONLY" else "EMPTY_OWNER_ONLY"
    SQLiteRuntimeControlStore(path, "runtime.test", mode=mode)
    before = path.read_bytes()

    with pytest.raises(UnsupportedStorageFormat):
        SQLiteRuntimeControlStore(path, "runtime.test", mode=selected)

    assert path.read_bytes() == before


@pytest.mark.parametrize("mode", ["EMPTY_OWNER_ONLY", "FIXTURE_DISPATCH"])
def test_absent_product_digest_preserves_exact_request_and_owner_payloads(
    tmp_path: Path, mode: str
) -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    path = tmp_path / f"runtime-{mode}.sqlite"
    store = SQLiteRuntimeControlStore(path, "runtime.test", mode=mode, clock=lambda: now)
    start = _command()
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register",
            runtime_id="runtime.test",
            expected_revision=0,
            operation=RegisterCommand(command=start),
        )
    )
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="a" * 64)
    claim = RuntimeControlWriteRequest(
        write_id="write.claim",
        runtime_id="runtime.test",
        expected_revision=1,
        operation=ClaimStart(
            command_id=start.command_id,
            owner_identity=identity,
            process_identity=LocalProcessIdentity(
                boot_id="01234567-89ab-cdef-0123-456789abcdef",
                pid=8,
                start_time_ticks=1,
            ),
        ),
    )
    store.apply(claim)
    with sqlite3.connect(path) as db:
        request_payload = db.execute(
            "SELECT request_json FROM write_receipts WHERE write_id='write.claim'"
        ).fetchone()[0]
        owner_payload = db.execute(
            "SELECT payload FROM owner_revisions WHERE generation=1 AND entity_revision=1"
        ).fetchone()[0]

    assert request_payload == (
        '{"expected_revision":1,"operation":{"command_id":"command.start",'
        '"operation":"CLAIM_START","owner_identity":{"generation":1,'
        '"owner_token":"aaaaaaaaaaaaaaaa'
        "aaaaaaaaaaaaaaaa"
        "aaaaaaaaaaaaaaaa"
        'aaaaaaaaaaaaaaaa","runtime_id":"runtime.test",'
        '"schema_version":1},"process_identity":{"boot_id":'
        '"01234567-89ab-cdef-0123-456789abcdef","pid":8,"schema_version":1,'
        '"start_time_ticks":1},"schema_version":1},"runtime_id":"runtime.test",'
        '"schema_version":1,"write_id":"write.claim"}'
    )
    assert owner_payload == (
        '{"schema_version":1,"identity":{"schema_version":1,"runtime_id":"runtime.test",'
        '"generation":1,"owner_token":"' + "a" * 64 + '"},"process":{"schema_version":1,'
        '"boot_id":"01234567-89ab-cdef-0123-456789abcdef","pid":8,"start_time_ticks":1},'
        '"state":"STARTING","created_at":"2026-10-25T00:00:00Z",'
        '"updated_at":"2026-10-25T00:00:00Z","finished_at":null,"reason":null}'
    )
    assert "resource_digest" not in request_payload
    assert "resource_digest" not in owner_payload


def test_empty_owner_controller_refuses_fixture_journal_before_mutation_or_spawn(
    tmp_path: Path,
) -> None:
    path = tmp_path / "runtime-control.sqlite"
    SQLiteRuntimeControlStore(path, "runtime.test", mode="FIXTURE_DISPATCH")
    before = path.read_bytes()

    with pytest.raises(EmptyOwnerStorageError):
        EmptyOwnerController(tmp_path, "runtime.test")

    assert path.read_bytes() == before
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT revision FROM control_head WHERE singleton=1").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM write_receipts").fetchone()[0] == 0


def test_backend_import_remains_inactive_and_provider_neutral(tmp_path: Path) -> None:
    code = (
        "import sys; import agent_harness.state.sqlite_runtime_control; "
        "forbidden = ('langgraph', 'agent_harness.providers', "
        "'agent_harness.control_plane.fixture_preparation', 'agent_harness.core'); "
        "assert not any(name == item or name.startswith(item + '.') "
        "for name in sys.modules for item in forbidden)"
    )
    root = Path(__file__).parents[2]
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(root / "src")},
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "modes",
    [
        ("EMPTY_OWNER_ONLY", "EMPTY_OWNER_ONLY"),
        ("FIXTURE_DISPATCH", "FIXTURE_DISPATCH"),
        ("EMPTY_OWNER_ONLY", "FIXTURE_DISPATCH"),
    ],
)
def test_two_process_initialization_is_atomic_for_selected_modes(
    tmp_path: Path, modes: tuple[str, str]
) -> None:
    path = tmp_path / "runtime.sqlite"
    context = get_context("fork")
    event = context.Event()
    result_queue = context.Queue()
    processes = [
        context.Process(
            target=_initialize,
            args=(str(path), mode, event, result_queue),
        )
        for mode in modes
    ]
    for process in processes:
        process.start()
    event.set()
    results = sorted(result_queue.get(timeout=10) for _ in processes)
    for process in processes:
        process.join(timeout=10)
        if process.is_alive():
            process.kill()
            process.join()
        assert process.exitcode == 0

    if modes[0] == modes[1]:
        assert results == [modes[0], modes[0]]
    else:
        accepted = [result for result in results if result in modes]
        assert len(accepted) == 1
        assert results.count("UnsupportedStorageFormat") == 1
        winner = SQLiteRuntimeControlStore(path, "runtime.test", mode=accepted[0])
        assert winner.mode == accepted[0]


@pytest.mark.parametrize("mode", ["EMPTY_OWNER_ONLY", "FIXTURE_DISPATCH"])
@pytest.mark.parametrize("phase,exit_code", [("before", 71), ("after", 72)])
def test_process_exit_at_initialization_commit_preserves_one_complete_identity(
    tmp_path: Path, mode: str, phase: str, exit_code: int
) -> None:
    path = tmp_path / f"runtime-{mode}-{phase}.sqlite"
    process = get_context("fork").Process(
        target=_initialize_and_exit,
        args=(str(path), mode, phase),
    )
    process.start()
    process.join(timeout=10)
    if process.is_alive():
        process.kill()
        process.join()

    assert process.exitcode == exit_code
    if phase == "before":
        SQLiteRuntimeControlStore(path, "runtime.test", mode=mode)
    reopened = SQLiteRuntimeControlStore(path, "runtime.test", mode=mode)
    assert reopened.mode == mode


@pytest.mark.parametrize("mode", ["EMPTY_OWNER_ONLY", "FIXTURE_DISPATCH"])
@pytest.mark.parametrize("phase,exit_code", [("before", 71), ("after", 72)])
def test_fixture_mode_mutation_child_exit_has_none_or_complete_receipt(
    tmp_path: Path, mode: str, phase: str, exit_code: int
) -> None:
    path = tmp_path / f"runtime-mutation-{mode}-{phase}.sqlite"
    SQLiteRuntimeControlStore(path, "runtime.test", mode=mode)
    process = get_context("fork").Process(
        target=_mutate_and_exit,
        args=(str(path), mode, phase),
    )
    process.start()
    process.join(timeout=10)
    if process.is_alive():
        process.kill()
        process.join()

    assert process.exitcode == exit_code
    reopened = SQLiteRuntimeControlStore(
        path, "runtime.test", mode=mode, clock=lambda: datetime(2026, 10, 25, tzinfo=UTC)
    )
    receipt = reopened.get_receipt("fixture.process.register")
    assert (receipt is not None) is (phase == "after")
    if phase == "after":
        assert reopened.get_head().revision == 1


def test_identity_failure_is_not_reclassified_as_busy_or_unavailable(tmp_path: Path) -> None:
    path = tmp_path / "runtime.sqlite"
    store = SQLiteRuntimeControlStore(path, "runtime.test")
    _set_metadata(path, "mode", "FIXTURE_DISPATCH")

    with pytest.raises(UnsupportedStorageFormat) as error:
        store.get_head()

    assert error.value.__cause__ is None


def test_busy_writer_remains_sanitized_and_preserves_control_head(tmp_path: Path) -> None:
    path = tmp_path / "runtime.sqlite"
    store = SQLiteRuntimeControlStore(path, "runtime.test", timeout=0.02)
    blocker = sqlite3.connect(path)
    blocker.execute("BEGIN EXCLUSIVE")
    try:
        with pytest.raises(StorageUnavailable) as error:
            store.apply(_request())
    finally:
        blocker.rollback()
        blocker.close()

    assert isinstance(error.value.__cause__, sqlite3.OperationalError)
    assert store.get_head().revision == 0


def test_fixture_mode_full_database_failure_rolls_back_and_is_sanitized(
    tmp_path: Path,
) -> None:
    path = tmp_path / "runtime.sqlite"
    store = SQLiteRuntimeControlStore(path, "runtime.test", mode="FIXTURE_DISPATCH")
    with store._connection() as db:
        page_count = db.execute("PRAGMA page_count").fetchone()[0]
    original_connection = store._connection

    @contextmanager
    def full_connection(*, validate: bool = True) -> Iterator[sqlite3.Connection]:
        with original_connection(validate=validate) as db:
            db.execute(f"PRAGMA max_page_count={page_count}")
            yield db

    store._connection = full_connection  # type: ignore[method-assign]
    caught: StorageUnavailable | None = None
    rejected_request: RuntimeControlWriteRequest | None = None
    original_receipt = None
    for index in range(300):
        now = datetime(2026, 10, 25, tzinfo=UTC)
        runtime_command = RuntimeCommand(
            command_id=f"command.full.{index}",
            runtime_id="runtime.test",
            actor_ref="actor.test",
            operation="START",
            target_generation=0,
            requested_at=now,
            deadline=now + timedelta(seconds=60),
        )
        request = RuntimeControlWriteRequest(
            write_id=f"write.full.{index}",
            runtime_id="runtime.test",
            expected_revision=store.get_head().revision,
            operation=RegisterCommand(command=runtime_command),
        )
        try:
            receipt = store.apply(request)
            if original_receipt is None:
                original_receipt = receipt
        except StorageUnavailable as error:
            caught = error
            rejected_request = request
            break

    assert caught is not None
    assert rejected_request is not None
    assert original_receipt is not None
    cause = caught.__cause__
    assert isinstance(cause, sqlite3.OperationalError)
    assert cause.sqlite_errorcode & 0xFF == sqlite3.SQLITE_FULL
    reopened = SQLiteRuntimeControlStore(path, "runtime.test", mode="FIXTURE_DISPATCH")
    assert reopened.get_head().revision == rejected_request.expected_revision
    assert reopened.get_receipt(rejected_request.write_id) is None
    assert reopened.get_receipt(original_receipt.write_id) == original_receipt
