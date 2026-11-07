from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal, cast

import pytest
from pydantic import ValidationError

import agent_harness.runtime.product_control as product_control
from agent_harness.contracts.runtime import RuntimeCommand
from agent_harness.runtime.product_control import (
    ProductRuntimeCommandError,
    ProductRuntimeCommandService,
)
from agent_harness.state.interfaces import StorageCorruptionError
from agent_harness.state.runtime_control import RuntimeControlStoreConflict
from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore

RUNTIME_ID = "runtime.command-test"


def _root(tmp_path: Path, *, control_mode: str = "PRODUCT_DISPATCH") -> Path:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    manifest = {
        "format": "agent-harness-product-runtime-v1",
        "runtime_id": RUNTIME_ID,
        "projects": [{"project_id": "project.command-test", "role_id": "role.command-test"}],
    }
    (root / "product-runtime.json").write_text(json.dumps(manifest), encoding="utf-8")
    (root / "product-runtime.json").chmod(0o600)
    SQLiteRuntimeControlStore(root / "runtime-control.sqlite", RUNTIME_ID, mode=control_mode)
    (root / "runtime-control.sqlite").chmod(0o600)
    return root


def _command(command_id: str, operation: Literal["START", "STOP"] = "START") -> RuntimeCommand:
    now = datetime.now(UTC)
    return RuntimeCommand(
        command_id=command_id,
        runtime_id=RUNTIME_ID,
        actor_ref="user.operator",
        operation=operation,
        target_generation=1,
        requested_at=now,
        deadline=now + timedelta(minutes=2),
    )


def _snapshot(root: Path) -> bytes:
    return (root / "runtime-control.sqlite").read_bytes()


def test_control_only_service_opens_without_other_resources(tmp_path: Path) -> None:
    root = _root(tmp_path)
    service = ProductRuntimeCommandService(root, RUNTIME_ID)
    assert service.register(_command("command.control-only")).operation == "REGISTER_COMMAND"
    assert sorted(path.name for path in root.iterdir()) == [
        "product-runtime.json",
        "runtime-control.sqlite",
    ]


def test_existing_only_store_open_does_not_create_missing_database(tmp_path: Path) -> None:
    path = tmp_path / "absent.sqlite"
    with pytest.raises(StorageCorruptionError):
        SQLiteRuntimeControlStore(path, RUNTIME_ID, mode="PRODUCT_DISPATCH", existing_only=True)
    assert not path.exists()


def test_replaced_empty_control_database_is_not_initialized(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _root(tmp_path)
    control_path = root / "runtime-control.sqlite"

    def replace_after_preflight(
        path: Path, runtime_id: str, *, mode: str, existing_only: bool, timeout: float = 5.0
    ) -> SQLiteRuntimeControlStore:
        path.unlink()
        path.write_bytes(b"")
        return SQLiteRuntimeControlStore(
            path, runtime_id, mode=mode, existing_only=existing_only, timeout=timeout
        )

    monkeypatch.setattr(product_control, "SQLiteRuntimeControlStore", replace_after_preflight)
    with pytest.raises(ProductRuntimeCommandError):
        ProductRuntimeCommandService(root, RUNTIME_ID)
    assert control_path.read_bytes() == b""


@pytest.mark.parametrize(
    "failure",
    [
        "manifest_missing",
        "control_missing",
        "wrong_mode",
        "wrong_manifest_runtime",
        "wrong_runtime",
    ],
)
def test_open_refusals_do_not_create_or_mutate_files(tmp_path: Path, failure: str) -> None:
    root = _root(
        tmp_path, control_mode="FIXTURE_DISPATCH" if failure == "wrong_mode" else "PRODUCT_DISPATCH"
    )
    if failure == "manifest_missing":
        (root / "product-runtime.json").unlink()
    elif failure == "control_missing":
        (root / "runtime-control.sqlite").unlink()
    elif failure == "wrong_manifest_runtime":
        manifest = root / "product-runtime.json"
        content = json.loads(manifest.read_text(encoding="utf-8"))
        content["runtime_id"] = "runtime.other"
        manifest.write_text(json.dumps(content), encoding="utf-8")
    elif failure == "wrong_runtime":
        control = root / "runtime-control.sqlite"
        control.unlink()
        SQLiteRuntimeControlStore(control, "runtime.other", mode="PRODUCT_DISPATCH")
    control_path = root / "runtime-control.sqlite"
    before = control_path.read_bytes() if control_path.exists() else None
    files_before = sorted(path.name for path in root.iterdir())
    with pytest.raises(ProductRuntimeCommandError):
        ProductRuntimeCommandService(root, RUNTIME_ID)
    assert sorted(path.name for path in root.iterdir()) == files_before
    if before is not None:
        assert control_path.read_bytes() == before


def test_symlink_control_refusal_does_not_mutate_target(tmp_path: Path) -> None:
    root = _root(tmp_path)
    target = root / "target.sqlite"
    target.write_bytes((root / "runtime-control.sqlite").read_bytes())
    control = root / "runtime-control.sqlite"
    control.unlink()
    control.symlink_to(target)
    before = target.read_bytes()
    with pytest.raises(ProductRuntimeCommandError):
        ProductRuntimeCommandService(root, RUNTIME_ID)
    assert target.read_bytes() == before
    assert control.is_symlink()


def test_unsafe_control_permissions_are_refused_without_mutation(tmp_path: Path) -> None:
    root = _root(tmp_path)
    control = root / "runtime-control.sqlite"
    control.chmod(0o666)
    before = control.read_bytes()
    with pytest.raises(ProductRuntimeCommandError):
        ProductRuntimeCommandService(root, RUNTIME_ID)
    assert control.read_bytes() == before
    assert control.stat().st_mode & 0o777 == 0o666


@pytest.mark.parametrize("operation", ["START", "STOP"])
def test_commands_round_trip_and_duplicate_registration_is_idempotent(
    tmp_path: Path, operation: str
) -> None:
    root = _root(tmp_path)
    service = ProductRuntimeCommandService(root, RUNTIME_ID)
    command = _command(f"command.{operation.lower()}", cast(Literal["START", "STOP"], operation))
    first = service.register(command)
    second = service.register(command)
    assert first.result == "APPLIED"
    assert second.result == "ALREADY_REGISTERED"
    record = service._control.get_command(command.command_id)
    expected = (
        command.model_copy(update={"execution_basis": "FIXED_FAKE_V1"})
        if operation == "START"
        else command
    )
    assert record is not None and record.command == expected and record.outcome == "PENDING"


def test_product_start_defaults_to_fixed_fake_execution_basis(tmp_path: Path) -> None:
    root = _root(tmp_path)
    service = ProductRuntimeCommandService(root, RUNTIME_ID)
    command = _command("command.fixed-default")

    service.register(command)

    record = service.get_command(command.command_id)
    assert record is not None
    assert record.command.execution_basis == "FIXED_FAKE_V1"


def test_product_command_service_rejects_public_codex_selection_without_write(
    tmp_path: Path,
) -> None:
    root = _root(tmp_path)
    service = ProductRuntimeCommandService(root, RUNTIME_ID)
    command = _command("command.codex-selection").model_copy(
        update={"execution_basis": "CODEX_PROCESS_BOUND_V1"}
    )
    before = _snapshot(root)

    with pytest.raises(ProductRuntimeCommandError, match="cannot select"):
        service.register(command)

    assert _snapshot(root) == before


def test_stop_rejects_start_execution_basis() -> None:
    with pytest.raises(ValidationError, match="STOP commands must not include"):
        RuntimeCommand.model_validate(
            {
                **_command("command.stop-with-basis", "STOP").model_dump(),
                "execution_basis": "FIXED_FAKE_V1",
            }
        )


def test_mismatched_runtime_command_is_refused_without_database_change(tmp_path: Path) -> None:
    root = _root(tmp_path)
    service = ProductRuntimeCommandService(root, RUNTIME_ID)
    command = _command("command.other-runtime").model_copy(update={"runtime_id": "runtime.other"})
    before = _snapshot(root)
    with pytest.raises(ProductRuntimeCommandError):
        service.register(command)
    assert _snapshot(root) == before


def test_manifest_change_after_open_is_refused_before_write(tmp_path: Path) -> None:
    root = _root(tmp_path)
    service = ProductRuntimeCommandService(root, RUNTIME_ID)
    manifest = root / "product-runtime.json"
    manifest.write_text(manifest.read_text(encoding="utf-8") + " ", encoding="utf-8")
    before = _snapshot(root)
    with pytest.raises(ProductRuntimeCommandError):
        service.register(_command("command.manifest-change"))
    assert _snapshot(root) == before


def test_only_stale_head_conflicts_are_retried(tmp_path: Path) -> None:
    root = _root(tmp_path)
    service = ProductRuntimeCommandService(root, RUNTIME_ID)
    original_apply = service._control.apply
    attempts = 0

    def stale_once(request: object) -> object:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeControlStoreConflict("expected Runtime control revision is stale")
        return original_apply(request)  # type: ignore[arg-type]

    setattr(service._control, "apply", stale_once)
    service.register(_command("command.retry"))
    assert attempts == 2

    attempts = 0

    def semantic_refusal(_request: object) -> object:
        nonlocal attempts
        attempts += 1
        raise RuntimeControlStoreConflict("semantic command refusal")

    setattr(service._control, "apply", semantic_refusal)
    with pytest.raises(RuntimeControlStoreConflict, match="semantic command refusal"):
        service.register(_command("command.refused", operation="STOP"))
    assert attempts == 1


def test_stale_conflicts_have_a_bounded_retry_count(tmp_path: Path) -> None:
    root = _root(tmp_path)
    service = ProductRuntimeCommandService(root, RUNTIME_ID)
    attempts = 0

    def always_stale(_request: object) -> object:
        nonlocal attempts
        attempts += 1
        raise RuntimeControlStoreConflict("expected Runtime control revision is stale")

    setattr(service._control, "apply", always_stale)
    with pytest.raises(ProductRuntimeCommandError, match="head kept changing"):
        service.register(_command("command.stale"))
    assert attempts == 3
