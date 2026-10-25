from __future__ import annotations

import os
import sqlite3
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

sys.path.insert(0, str(Path(__file__).parent / "unit"))

from test_dispatch_observations import make_observation, make_original  # noqa: E402

from agent_harness.state.dispatch_observations import DispatchObservationConflict  # noqa: E402
from agent_harness.state.sqlite_dispatch_observations import (
    SQLiteFixtureDispatchObservationStore,
)  # noqa: E402


def wait_for_gate(gate: Path, ready: Path) -> None:
    ready.touch()
    deadline = time.monotonic() + 20
    while not gate.exists():
        if time.monotonic() >= deadline:
            raise TimeoutError("race gate timed out")
        time.sleep(0.01)


def main() -> None:
    path = Path(sys.argv[1])
    mode = sys.argv[2]
    if mode == "init-before":
        original_connect = sqlite3.connect

        def connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
            connection = cast(sqlite3.Connection, original_connect(*args, **kwargs))
            connection.set_trace_callback(
                lambda statement: os._exit(51) if statement.strip().upper() == "COMMIT" else None
            )
            return connection

        sqlite3.connect = connect  # type: ignore[assignment]
        SQLiteFixtureDispatchObservationStore(path, "runtime.observation")
    elif mode == "init-after":
        SQLiteFixtureDispatchObservationStore(path, "runtime.observation")
        os._exit(52)
    elif mode in {"register-before", "register-after"}:
        store = SQLiteFixtureDispatchObservationStore(path, "runtime.observation")
        if mode == "register-before":
            original_transaction = store._transaction

            @contextmanager
            def crash_before_commit(*, write: bool = False) -> Iterator[sqlite3.Connection]:
                with original_transaction(write=write) as connection:
                    yield connection
                    os._exit(53)

            store._transaction = crash_before_commit  # type: ignore[method-assign]
        store.register(make_observation(observation_id="observation.process"))
        os._exit(54)
    elif mode == "race-init":
        wait_for_gate(Path(sys.argv[3]), Path(sys.argv[4]))
        SQLiteFixtureDispatchObservationStore(path, "runtime.observation")
        print("ok")
    elif mode in {"race-register", "race-scope"}:
        store = SQLiteFixtureDispatchObservationStore(path, "runtime.observation")
        wait_for_gate(Path(sys.argv[3]), Path(sys.argv[4]))
        if mode == "race-register":
            observation = make_observation(observation_id="observation.race")
        else:
            suffix = sys.argv[5]
            original = make_original(intent_id=f"intent.race.{suffix}")
            observation = make_observation(original, observation_id=f"observation.race.{suffix}")
        try:
            print(store.register(observation).receipt.sequence)
        except DispatchObservationConflict:
            print("conflict")
            raise SystemExit(9)
    else:
        raise SystemExit("unknown process mode")


if __name__ == "__main__":
    main()
