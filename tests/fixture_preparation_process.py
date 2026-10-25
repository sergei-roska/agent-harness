"""Process hooks for fixture preparation recovery and contention tests."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Any, NoReturn

from agent_harness.contracts.configuration import ConfigurationSnapshot, ProjectDefinition
from agent_harness.control_plane import fixture_preparation as _module
from agent_harness.control_plane.fixture_preparation import (
    FixturePreparationBusy,
    FixtureTaskPreparer,
)
from agent_harness.state.interfaces import SaveResult
from agent_harness.state.sqlite_configuration import SQLiteConfigurationStore

module: Any = _module


def main() -> None:
    root = Path(sys.argv[1])
    source = Path(sys.argv[2])
    submission_id = sys.argv[3]
    action = sys.argv[4]
    preparer = FixtureTaskPreparer(root, "runtime.prepare", SQLiteConfigurationStore(source))
    if action == "prepare":
        try:
            with preparer.prepare(submission_id) as prepared:
                prepared.validate()
        except FixturePreparationBusy:
            raise SystemExit(3) from None
        return
    if action == "hold":
        ready = Path(sys.argv[5])
        release = Path(sys.argv[6])
        with preparer.prepare(submission_id) as prepared:
            prepared.validate()
            ready.write_text("ready", encoding="ascii")
            deadline = time.monotonic() + 20
            while not release.exists():
                if time.monotonic() >= deadline:
                    raise TimeoutError("lease release gate was not opened")
                time.sleep(0.01)
        return

    def crash(code: int) -> NoReturn:
        os._exit(code)

    if action == "pending-partial":

        def partial_write(fd: int, content: bytes) -> None:
            os.write(fd, content[: max(1, len(content) // 3)])
            crash(41)

        module._write_all = partial_write
    elif action == "binding-before-link":
        setattr(os, "link", lambda *args, **kwargs: crash(42))
    elif action == "binding-after-link":
        original_link = os.link

        def link_then_exit(
            source_path: Any, destination_path: Any, *, follow_symlinks: bool = True
        ) -> NoReturn:
            original_link(source_path, destination_path, follow_symlinks=follow_symlinks)
            crash(43)

        setattr(os, "link", link_then_exit)
    elif action.startswith("project-before-commit-") or action.startswith("project-commit-"):
        before_commit = action.startswith("project-before-commit-")
        wanted = int(action.rsplit("-", 1)[1])
        original = SQLiteConfigurationStore.save_project_revision
        count = 0

        def save_project(
            store: SQLiteConfigurationStore,
            project: ProjectDefinition,
            expected_previous_revision: int | None,
        ) -> SaveResult:
            nonlocal count
            count += 1
            if before_commit and count == wanted:
                crash(40 + wanted)
            result = original(store, project, expected_previous_revision)
            if not before_commit and count == wanted:
                crash(50 + wanted)
            return result

        setattr(SQLiteConfigurationStore, "save_project_revision", save_project)
    elif action == "snapshot-commit":
        original_snapshot = SQLiteConfigurationStore.save_snapshot

        def save_snapshot(
            store: SQLiteConfigurationStore, snapshot: ConfigurationSnapshot
        ) -> SaveResult:
            result = original_snapshot(store, snapshot)
            crash(60)
            return result

        setattr(SQLiteConfigurationStore, "save_snapshot", save_snapshot)
    elif action == "snapshot-before-commit":

        def before_snapshot(
            store: SQLiteConfigurationStore, snapshot: ConfigurationSnapshot
        ) -> NoReturn:
            crash(59)

        setattr(SQLiteConfigurationStore, "save_snapshot", before_snapshot)
    elif action == "final-verify-before":
        setattr(
            module.FixtureTaskPreparer,
            "_verify_complete",
            lambda *args, **kwargs: crash(70),
        )
    elif action == "final-verify-after":
        original_verify = module.FixtureTaskPreparer._verify_complete

        def verify_then_exit(*args: object, **kwargs: object) -> None:
            original_verify(*args, **kwargs)
            crash(71)

        setattr(module.FixtureTaskPreparer, "_verify_complete", verify_then_exit)
    else:
        raise ValueError("unknown fixture preparation process action")
    with preparer.prepare(submission_id):
        pass
    raise AssertionError("crash hook did not terminate the process")


if __name__ == "__main__":
    main()
