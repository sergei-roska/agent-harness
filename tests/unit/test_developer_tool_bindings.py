import stat
import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agent_harness.contracts import RunScope
from agent_harness.state.developer_tool_bindings import (
    DeveloperToolAuthorization,
    DeveloperToolBindingConflict,
    DeveloperToolBindingCorrupt,
    DeveloperToolBindingError,
    DeveloperToolBindings,
)


def scope() -> RunScope:
    return RunScope(project_id="project.one", task_id="task.one", run_id="run.one")


def policy_json(read_prefix: str = "src") -> str:
    return (
        '{"file":{"read_prefixes":["'
        + read_prefix
        + '"]},"project_id":"project.one","snapshot_id":"snapshot.one"}'
    )


def store(root: Path) -> DeveloperToolBindings:
    root.mkdir(mode=0o700, exist_ok=True)
    root.chmod(0o700)
    return DeveloperToolBindings(root)


def test_binding_create_repeat_and_conflict_on_policy_or_snapshot(tmp_path: Path) -> None:
    with store(tmp_path / "bindings") as bindings:
        original = bindings.pin(scope(), "snapshot.one", policy_json())
        repeated = bindings.pin(scope(), "snapshot.one", policy_json())
        assert repeated == original
        with pytest.raises(DeveloperToolBindingConflict):
            bindings.pin(scope(), "snapshot.one", policy_json("src/tests"))
        with pytest.raises(DeveloperToolBindingConflict):
            bindings.pin(scope(), "snapshot.two", policy_json())


def test_binding_rejects_noncanonical_or_malformed_policy_json(tmp_path: Path) -> None:
    with store(tmp_path / "bindings") as bindings:
        for value in (
            '{ "project_id":"project.one","snapshot_id":"snapshot.one"}',
            '{"project_id":"project.one","snapshot_id":"snapshot.one","x":1,"x":2}',
            "[]",
        ):
            with pytest.raises(DeveloperToolBindingError):
                bindings.pin(scope(), "snapshot.one", value)


def test_corrupt_record_fails_closed(tmp_path: Path) -> None:
    root = tmp_path / "bindings"
    bindings = store(root)
    bindings.pin(scope(), "snapshot.one", policy_json())
    bindings.close()
    record = next(root.glob("*.json"))
    record.write_text("not json", encoding="utf-8")
    with store(root) as reopened:
        with pytest.raises(DeveloperToolBindingCorrupt):
            reopened.pin(scope(), "snapshot.one", policy_json())


def test_binding_root_symlink_and_replacement_are_refused(tmp_path: Path) -> None:
    actual = tmp_path / "actual"
    actual.mkdir(mode=0o700)
    alias = tmp_path / "alias"
    alias.symlink_to(actual, target_is_directory=True)
    with pytest.raises(DeveloperToolBindingError):
        DeveloperToolBindings(alias)
    bindings = DeveloperToolBindings(actual)
    actual.rename(tmp_path / "moved")
    actual.mkdir(mode=0o700)
    try:
        with pytest.raises(DeveloperToolBindingError):
            bindings.pin(scope(), "snapshot.one", policy_json())
    finally:
        bindings.close()


def test_binding_root_checks_launch_pinned_identity(tmp_path: Path) -> None:
    root = tmp_path / "bindings"
    root.mkdir(mode=0o700)
    info = root.stat()
    pinned = (info.st_dev, info.st_ino, info.st_uid, stat.S_IMODE(info.st_mode))
    bindings = DeveloperToolBindings(root, expected_identity=pinned)
    try:
        bindings.validate_identity()
        with pytest.raises(DeveloperToolBindingError, match="launch pin"):
            DeveloperToolBindings(
                root,
                expected_identity=(info.st_dev, info.st_ino + 1, info.st_uid, 0o700),
            )
        root.rename(tmp_path / "bindings.moved")
        root.mkdir(mode=0o700)
        with pytest.raises(DeveloperToolBindingError, match="identity changed"):
            bindings.validate_identity()
    finally:
        bindings.close()


def test_unpinned_fixture_binding_root_keeps_existing_permission_rules(tmp_path: Path) -> None:
    root = tmp_path / "bindings"
    root.mkdir(mode=0o750)
    root.chmod(0o750)
    with DeveloperToolBindings(root) as bindings:
        bindings.validate_identity()

    info = root.stat()
    with pytest.raises(DeveloperToolBindingError, match="identity is invalid"):
        DeveloperToolBindings(
            root,
            expected_identity=(info.st_dev, info.st_ino, info.st_uid, stat.S_IMODE(info.st_mode)),
        )


def test_concurrent_identical_binding_creation_is_idempotent(tmp_path: Path) -> None:
    root = tmp_path / "bindings"
    first = store(root)
    second = store(root)
    barrier = threading.Barrier(2)
    results: list[object] = []

    def pin(bindings: DeveloperToolBindings) -> None:
        barrier.wait()
        try:
            results.append(bindings.pin(scope(), "snapshot.one", policy_json()))
        except Exception as error:
            results.append(error)

    workers = [
        threading.Thread(target=pin, args=(first,)),
        threading.Thread(target=pin, args=(second,)),
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=5)
    try:
        assert all(not worker.is_alive() for worker in workers)
        assert len(results) == 2 and results[0] == results[1]
    finally:
        first.close()
        second.close()


def test_local_authorization_is_create_only_and_bound_to_policy(tmp_path: Path) -> None:
    root = tmp_path / "bindings"
    with store(root) as bindings:
        pin = bindings.pin(scope(), "snapshot.one", policy_json())

        def authorize(fingerprint: str) -> tuple[DeveloperToolAuthorization, bool]:
            return bindings.authorize(
                scope=scope(),
                snapshot_id="snapshot.one",
                action_id="action.one",
                intent_fingerprint=fingerprint,
                policy_sha256=pin.policy_sha256,
                allowed=True,
                reason="allowed by policy",
                authorized_at=datetime(2026, 11, 5, tzinfo=UTC),
            )

        receipt, created = authorize("a" * 64)
        assert created and isinstance(receipt, DeveloperToolAuthorization)
        assert bindings.get_authorization(scope(), "action.one") == receipt
        repeated, created_again = authorize("a" * 64)
        assert repeated == receipt and not created_again
        with pytest.raises(DeveloperToolBindingConflict):
            authorize("b" * 64)
        with pytest.raises(DeveloperToolBindingConflict):
            bindings.authorize(
                scope(),
                "snapshot.one",
                "action.two",
                "a" * 64,
                "b" * 64,
                True,
                "allowed by policy",
                datetime(2026, 11, 5, tzinfo=UTC),
            )


def test_concurrent_local_authorization_has_one_create_claim(tmp_path: Path) -> None:
    root = tmp_path / "bindings"
    first = store(root)
    second = store(root)
    pin = first.pin(scope(), "snapshot.one", policy_json())
    barrier = threading.Barrier(2)
    outcomes: list[tuple[object, bool] | Exception] = []
    time = datetime(2026, 11, 5, tzinfo=UTC)

    def claim(bindings: DeveloperToolBindings) -> None:
        barrier.wait()
        try:
            outcomes.append(
                bindings.authorize(
                    scope(),
                    "snapshot.one",
                    "action.race",
                    "c" * 64,
                    pin.policy_sha256,
                    True,
                    "allowed by policy",
                    time,
                )
            )
        except Exception as error:
            outcomes.append(error)

    workers = [
        threading.Thread(target=claim, args=(first,)),
        threading.Thread(target=claim, args=(second,)),
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=5)
    try:
        assert all(not worker.is_alive() for worker in workers)
        assert len(outcomes) == 2 and not any(isinstance(item, Exception) for item in outcomes)
        created_flags = [item[1] for item in outcomes if not isinstance(item, Exception)]
        assert sorted(created_flags) == [False, True]
    finally:
        first.close()
        second.close()
