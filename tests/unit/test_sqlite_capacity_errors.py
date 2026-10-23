import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from agent_harness.state import (
    SQLiteConfigurationStore,
    SQLiteExecutionStore,
    SQLiteProviderInvocationStore,
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)

_ERROR_HANDLERS: tuple[Callable[[sqlite3.OperationalError], None], ...] = (
    SQLiteConfigurationStore._raise_database_error,
    SQLiteExecutionStore._raise_database_error,
)


def _actual_full_error(path: Path) -> sqlite3.OperationalError:
    connection = sqlite3.connect(path)
    try:
        connection.execute("PRAGMA page_size=512")
        connection.execute("CREATE TABLE items (payload BLOB NOT NULL)")
        connection.execute("PRAGMA max_page_count=2")
        with pytest.raises(sqlite3.OperationalError) as caught:
            for _ in range(100):
                connection.execute("INSERT INTO items(payload) VALUES (?)", (bytes(512),))
                connection.commit()
        return caught.value
    finally:
        connection.close()


def test_real_sqlite_full_error_is_unavailable_and_sanitized(tmp_path: Path) -> None:
    error = _actual_full_error(tmp_path / "bounded.sqlite")
    assert error.sqlite_errorcode is not None
    assert error.sqlite_errorcode & 0xFF == sqlite3.SQLITE_FULL

    for handler in _ERROR_HANDLERS:
        with pytest.raises(StorageUnavailable) as caught:
            handler(error)
        assert str(error) not in str(caught.value)


def test_unannotated_full_message_is_unavailable_and_sanitized() -> None:
    error = sqlite3.OperationalError("database or disk is full")
    assert getattr(error, "sqlite_errorcode", None) is None

    for handler in _ERROR_HANDLERS:
        with pytest.raises(StorageUnavailable) as caught:
            handler(error)
        assert str(error) not in str(caught.value)


def test_invocation_connection_maps_real_sqlite_full_to_unavailable(tmp_path: Path) -> None:
    configuration = SQLiteConfigurationStore(tmp_path / "configuration.sqlite")
    execution = SQLiteExecutionStore(tmp_path / "execution.sqlite", configuration)
    store = SQLiteProviderInvocationStore(tmp_path / "invocations.sqlite", execution)

    with pytest.raises(StorageUnavailable) as caught:
        with store._connection() as connection:
            page_count = connection.execute("PRAGMA page_count").fetchone()[0]
            connection.execute(f"PRAGMA max_page_count={page_count}")
            connection.execute(
                "INSERT INTO invocations VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
                (
                    "project.test",
                    "task.test",
                    "run.test",
                    "attempt.test",
                    "request.test",
                    "x" * 100_000,
                    "{}",
                ),
            )

    cause = caught.value.__cause__
    assert isinstance(cause, sqlite3.OperationalError)
    assert cause.sqlite_errorcode is not None
    assert cause.sqlite_errorcode & 0xFF == sqlite3.SQLITE_FULL
    assert str(cause) not in str(caught.value)


def test_invocation_connection_maps_message_only_full_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configuration = SQLiteConfigurationStore(tmp_path / "configuration.sqlite")
    execution = SQLiteExecutionStore(tmp_path / "execution.sqlite", configuration)
    store = SQLiteProviderInvocationStore(tmp_path / "invocations.sqlite", execution)
    original_connect = sqlite3.connect

    class MessageOnlyConnection(sqlite3.Connection):
        def execute(self, sql: str, parameters: Any = (), /) -> sqlite3.Cursor:
            if sql == "PRAGMA foreign_keys=ON":
                raise sqlite3.OperationalError("database or disk is full")
            return super().execute(sql, parameters)

    monkeypatch.setattr(
        sqlite3,
        "connect",
        lambda database, *args, **kwargs: original_connect(
            database, *args, factory=MessageOnlyConnection, **kwargs
        ),
    )
    with pytest.raises(StorageUnavailable) as caught:
        with store._connection():
            pytest.fail("message-only error was not raised")
    assert str(caught.value.__cause__) == "database or disk is full"
    assert str(caught.value.__cause__) not in str(caught.value)


@pytest.mark.parametrize(
    ("message", "expected_error"),
    (
        ("malformed database schema", StorageCorruptionError),
        ("file is not a database", UnsupportedStorageFormat),
    ),
)
def test_unrelated_database_errors_keep_existing_classification(
    message: str, expected_error: type[Exception]
) -> None:
    error = sqlite3.OperationalError(message)
    for handler in _ERROR_HANDLERS:
        with pytest.raises(expected_error):
            handler(error)
