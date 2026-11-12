from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from test_codex_process_use import _parent_v2, _typed_intent_v2
from test_codex_recovery_capsule import _make_v2_capsule

from agent_harness.providers.codex.adapter import CodexAppServerAdapter
from agent_harness.providers.codex.manager_context import ManagerAnchorSnapshot
from agent_harness.providers.codex.process_use import (
    INITIAL_CGROUP_NAMESPACE_INODE,
    NamespaceDeviceInode,
    expected_unit_description,
    new_process_use_unit_identity,
)
from agent_harness.providers.codex.recovery_capsule import PhysicalIdentity, capsule_sha256
from agent_harness.runtime import product_fake_app_server
from agent_harness.runtime import product_offline_composition as offline
from agent_harness.runtime.product_offline_composition import prepare_fake_app_server


@pytest.mark.parametrize(
    ("requested", "developer_mediated", "accepted"),
    (
        ("workspace-write", False, True),
        ("read-only", True, True),
        ("unrecognized", False, False),
    ),
)
def test_fake_app_server_reports_effective_thread_sandbox(
    requested: str,
    developer_mediated: bool,
    accepted: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    emitted: list[dict[str, Any]] = []
    monkeypatch.setattr(product_fake_app_server, "_emit", emitted.append)
    workspace = tmp_path / "workspace"
    request = {
        "id": 1,
        "method": "thread/start",
        "params": {
            "cwd": str(workspace),
            "sandbox": requested,
            "approvalPolicy": "on-request",
            "approvalsReviewer": "user",
        },
    }

    product_fake_app_server._handle(request)

    assert emitted[0]["id"] == 1
    result = emitted[0]["result"]
    assert (
        CodexAppServerAdapter._effective_settings_ok(
            result, workspace, developer_mediated=developer_mediated
        )
        is accepted
    )


def test_profile_switch_fake_app_server_mode_is_exact_and_writes_checkpoint_safely(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    primary_home = tmp_path / "profiles" / "profile.codex" / "codex"
    secondary_home = tmp_path / "profiles" / "profile.codex.secondary" / "codex"
    primary_home.mkdir(mode=0o700, parents=True)
    secondary_home.mkdir(mode=0o700, parents=True)
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    primary_binary = tmp_path / "codex-profile-switch"
    digest = prepare_fake_app_server(primary_binary, profile_switch_test=True)
    body = primary_binary.read_text(encoding="ascii")
    assert body.endswith(' --offline-profile-switch-test "$@"\n')
    assert digest == hashlib.sha256(primary_binary.read_bytes()).hexdigest()
    offline.ProductOfflineComposition.validate_binary(primary_binary)

    combined_binary = tmp_path / "codex-combined-modes"
    with pytest.raises(ValueError):
        prepare_fake_app_server(combined_binary, wait_for_cancel=True, profile_switch_test=True)
    assert not combined_binary.exists()

    monkeypatch.setattr(product_fake_app_server, "_PROFILE_SWITCH_TEST", True)
    monkeypatch.setattr(product_fake_app_server, "_TASK_WORKSPACE", None)
    emitted: list[dict[str, Any]] = []
    monkeypatch.setattr(product_fake_app_server, "_emit", emitted.append)
    monkeypatch.setenv("CODEX_HOME", str(primary_home))
    product_fake_app_server._handle(
        {"id": 1, "method": "thread/start", "params": {"cwd": str(workspace)}}
    )
    assert emitted[-1]["result"]["thread"]["cwd"] == str(workspace)
    emitted.clear()
    product_fake_app_server._handle({"id": 2, "method": "turn/start", "params": {}})
    assert (workspace / "checkpoint.txt").read_text(encoding="ascii") == (
        "checkpoint before quota switch\n"
    )
    assert emitted[-1]["params"]["turn"]["status"] == "failed"
    assert emitted[-1]["params"]["turn"]["error"]["codexErrorInfo"] == "usageLimitExceeded"

    emitted.clear()
    monkeypatch.setenv("CODEX_HOME", str(secondary_home))
    product_fake_app_server._handle(
        {"id": 3, "method": "thread/start", "params": {"cwd": str(workspace)}}
    )
    assert emitted[-1]["result"]["thread"]["cwd"] == str(workspace)
    emitted.clear()
    product_fake_app_server._handle({"id": 4, "method": "turn/start", "params": {}})
    assert (workspace / "result.txt").read_text(encoding="ascii") == (
        "completed after profile switch\n"
    )
    assert emitted[-1]["params"]["turn"]["status"] == "completed"


def test_quota_wait_fake_app_server_requires_a_fresh_available_observation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile_home = tmp_path / "profiles" / "profile.codex" / "codex"
    profile_home.mkdir(mode=0o700, parents=True)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    binary = tmp_path / "codex-quota-wait"
    digest = prepare_fake_app_server(binary, quota_wait_test=True)
    assert binary.read_text(encoding="ascii").endswith(' --offline-quota-wait-test "$@"\n')
    assert digest == hashlib.sha256(binary.read_bytes()).hexdigest()
    offline.ProductOfflineComposition.validate_binary(binary)

    combined_binary = tmp_path / "codex-combined-quota-wait"
    with pytest.raises(ValueError):
        prepare_fake_app_server(combined_binary, wait_for_cancel=True, quota_wait_test=True)
    assert not combined_binary.exists()

    monkeypatch.setattr(product_fake_app_server, "_QUOTA_WAIT_TEST", True)
    monkeypatch.setattr(product_fake_app_server, "_TASK_WORKSPACE", None)
    emitted: list[dict[str, Any]] = []
    monkeypatch.setattr(product_fake_app_server, "_emit", emitted.append)
    monkeypatch.setenv("CODEX_HOME", str(profile_home))
    product_fake_app_server._handle(
        {"id": 1, "method": "thread/start", "params": {"cwd": str(workspace)}}
    )
    emitted.clear()
    product_fake_app_server._handle({"id": 2, "method": "account/rateLimits/read", "params": {}})
    assert emitted[-1]["result"]["ordinaryUsageAllowed"] is False
    assert emitted[-1]["result"]["rateLimits"]["rateLimitReachedType"] == ("rate_limit_reached")
    with pytest.raises(RuntimeError, match="fresh available observation"):
        product_fake_app_server._handle({"id": 3, "method": "turn/start", "params": {}})
    assert not (workspace / "result.txt").exists()

    released = profile_home / ".agent-harness-offline-quota-released"
    released.write_bytes(b"released\n")
    released.chmod(0o600)
    product_fake_app_server._handle({"id": 4, "method": "account/rateLimits/read", "params": {}})
    assert emitted[-1]["result"]["ordinaryUsageAllowed"] is True
    observed = profile_home / ".agent-harness-offline-quota-observed"
    assert observed.read_bytes() == b"available\n"
    emitted.clear()
    product_fake_app_server._handle({"id": 5, "method": "turn/start", "params": {}})
    assert (workspace / "result.txt").read_text(encoding="ascii") == (
        "completed after quota wait\n"
    )
    assert emitted[-1]["params"]["turn"]["status"] == "completed"


def test_turn_start_ack_loss_fake_mode_records_first_request_and_replays_normally(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile_home = tmp_path / "profiles" / "profile.codex" / "codex"
    profile_home.mkdir(mode=0o700, parents=True)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    binary = tmp_path / "codex-turn-start-ack-loss"
    digest = prepare_fake_app_server(binary, turn_start_ack_loss_test=True)
    assert binary.read_text(encoding="ascii").endswith(' --offline-turn-start-ack-loss-test "$@"\n')
    assert digest == hashlib.sha256(binary.read_bytes()).hexdigest()
    offline.ProductOfflineComposition.validate_binary(binary)

    combined_binary = tmp_path / "codex-combined-turn-start"
    with pytest.raises(ValueError):
        prepare_fake_app_server(
            combined_binary, wait_for_cancel=True, turn_start_ack_loss_test=True
        )
    assert not combined_binary.exists()

    monkeypatch.setattr(product_fake_app_server, "_TURN_START_ACK_LOSS_TEST", True)
    monkeypatch.setattr(product_fake_app_server, "_PROFILE_SWITCH_TEST", False)
    monkeypatch.setattr(product_fake_app_server, "_QUOTA_WAIT_TEST", False)
    monkeypatch.setattr(product_fake_app_server, "_CANCEL_WAIT_TEST", False)
    monkeypatch.setattr(product_fake_app_server, "_hold_unacknowledged_turn_start", lambda: None)
    emitted: list[dict[str, Any]] = []
    monkeypatch.setattr(product_fake_app_server, "_emit", emitted.append)
    monkeypatch.setenv("CODEX_HOME", str(profile_home))
    first_request = {
        "id": 1,
        "method": "turn/start",
        "params": {"threadId": "thr-offline-fixture", "model": "fake-model"},
    }
    product_fake_app_server._handle(first_request)
    marker = profile_home / ".agent-harness-offline-turn-start-received"
    retained = json.loads(marker.read_bytes())
    assert retained == {"pid": os.getpid(), "request": first_request}
    assert not emitted

    second_request = {
        "id": 2,
        "method": "turn/start",
        "params": {"threadId": "thr-offline-fixture", "model": "fake-model"},
    }
    original_getpid = os.getpid
    with pytest.raises(RuntimeError, match="requires a fresh process"):
        product_fake_app_server._handle(second_request)
    assert not emitted
    assert json.loads(marker.read_bytes()) == {"pid": original_getpid(), "request": first_request}

    monkeypatch.setattr(os, "getpid", lambda: original_getpid() + 1)
    product_fake_app_server._handle(second_request)
    assert emitted[0]["id"] == 2
    assert emitted[0]["result"]["turn"]["status"] == "inProgress"
    assert emitted[-1]["params"]["turn"]["status"] == "completed"
    assert json.loads(marker.read_bytes()) == {"pid": original_getpid(), "request": first_request}


def test_fake_wrapper_validation_opens_fifo_without_blocking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fifo = tmp_path / "codex-fifo"
    os.mkfifo(fifo, 0o700)
    original_open = os.open

    def open_fifo_without_blocking(
        path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
        flags: int,
        *args: Any,
        **kwargs: Any,
    ) -> int:
        if os.fsdecode(path) == str(fifo):
            assert flags & getattr(os, "O_NONBLOCK", 0)
        return original_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", open_fifo_without_blocking)
    with pytest.raises(ValueError, match="fixed fake AppServer"):
        offline.ProductOfflineComposition.validate_binary(fifo)


def test_exact_process_observation_rejects_invalid_pid_and_unknown_proc(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[int] = []

    def unexpected_open(_pid: int) -> int:
        opened.append(_pid)
        raise AssertionError("invalid pid reached pidfd open")

    monkeypatch.setattr(offline, "_open_pidfd", unexpected_open)
    for pid in (0, -1):
        with pytest.raises(RuntimeError, match="PID"):
            offline._process_status(pid, 1)
        with pytest.raises(RuntimeError, match="PID"):
            offline._signal_exact_process(pid, 1, 15)
    assert opened == []

    monkeypatch.undo()
    pid = os.getpid()
    start_time = offline._process_start_time(pid)
    assert offline._process_status(pid, start_time) == "LIVE"
    assert offline._process_status(pid, start_time + 1) == "ABSENT"

    def unknown(_pid: int) -> tuple[int, str]:
        raise RuntimeError("ambiguous proc read")

    monkeypatch.setattr(offline, "_read_proc_identity", unknown)
    with pytest.raises(RuntimeError, match="ambiguous proc read"):
        offline._process_status(pid, start_time)


def test_inventory_rejects_malformed_or_unknown_fixture_rows() -> None:
    row: dict[str, object] = {
        "status": "RUNNING",
        "unit_name": "unit.fixture",
        "process_use_id": "process.fixture",
        "launch_token": "launch.fixture",
        "profile_id": "profile.fixture",
        "runtime_id": "runtime.fixture",
        "owner_generation": 1,
        "pid": 0,
        "start_time_ticks": 1,
        "invocation_id": hashlib.sha256(b"process.fixture:0").hexdigest()[:32],
        "description": "fixture",
        "control_group": "/fixture/unit",
        "capsule_digest": "a" * 64,
    }
    with pytest.raises(RuntimeError, match="fixture identity"):
        offline._validate_inventory_record(
            row, "profile.fixture", "unit.fixture", "runtime.fixture"
        )
    row["pid"] = 1
    row["status"] = "SPAWNING"
    with pytest.raises(RuntimeError, match="complete running record"):
        offline._validate_inventory_record(
            row, "profile.fixture", "unit.fixture", "runtime.fixture"
        )


def test_profile_inventory_accounts_for_every_live_fixture_unit(tmp_path: Path) -> None:
    capsule = _make_v2_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    start_time = offline._process_start_time(os.getpid())
    directory = Path(capsule.profiles[0].lock.path).parent / ".offline-process-use"
    directory.mkdir(mode=0o700)
    rows: list[dict[str, object]] = []
    for process_use_id, launch_token, unit_name in (
        (intent.process_use_id, intent.launch_token, intent.unit_name),
        (
            "process-use.extra",
            "launch.extra",
            new_process_use_unit_identity(intent.profile_id).unit_name,
        ),
    ):
        row: dict[str, object] = {
            "status": "RUNNING",
            "unit_name": unit_name,
            "process_use_id": process_use_id,
            "launch_token": launch_token,
            "profile_id": intent.profile_id,
            "runtime_id": intent.runtime_id,
            "owner_generation": intent.owner_generation,
            "pid": os.getpid(),
            "start_time_ticks": start_time,
            "invocation_id": hashlib.sha256(
                f"{process_use_id}:{os.getpid()}".encode("ascii")
            ).hexdigest()[:32],
            "description": expected_unit_description(
                process_use_id, launch_token, capsule_sha256(capsule)
            ),
            "control_group": intent.expected_control_group,
            "capsule_digest": capsule_sha256(capsule),
        }
        rows.append(row)
        path = directory / f"{unit_name}.json"
        path.write_text(json.dumps(row), encoding="ascii")
        path.chmod(0o600)

    composition = offline.ProductOfflineComposition()
    inventory = composition.observe_profile_inventory(intent, parent, capsule)
    assert {entry.unit_name for entry in inventory.entries} == {row["unit_name"] for row in rows}

    malformed = directory / "unknown.json"
    malformed.write_text("{}", encoding="ascii")
    malformed.chmod(0o600)
    with pytest.raises(RuntimeError, match="malformed or unknown"):
        composition._profile_rows(capsule, intent.profile_id)


@pytest.mark.asyncio
async def test_closed_manager_anchor_context_does_not_revalidate_after_close(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager_root = "/manager/root"
    manager_identity = SimpleNamespace(device=1, inode=2)
    checked = SimpleNamespace(
        manager_control_group_root=manager_root,
        manager_control_group_root_identity=manager_identity,
        unit_name="unit.fixture",
    )
    calls = 0
    root = "/user.slice/user-1000.slice/user@1000.service"
    snapshot = ManagerAnchorSnapshot(
        manager_control_group=root,
        user_service_control_group=root,
        user_manager_init_scope_control_group=f"{root}/init.scope",
        user_service_unit_name="user@1000.service",
        user_service_main_pid=1234,
        main_pid_start_time=1,
        proc_main_pid_cgroup=f"{root}/init.scope",
        observer_cgroup_namespace=NamespaceDeviceInode(
            device=4, inode=INITIAL_CGROUP_NAMESPACE_INODE
        ),
        observer_mount_namespace=NamespaceDeviceInode(device=4, inode=4026531840),
        manager_control_group_root_identity=PhysicalIdentity(
            path="/sys/fs/cgroup" + root,
            kind="directory",
            device=1,
            inode=2,
            owner_uid=1000,
            mode=0o700,
        ),
        cgroup2_mount_id=1,
        cgroup2_mount_point="/sys/fs/cgroup",
        mount_id_set_sha256="0" * 64,
        mount_count=1,
        mountinfo_attempts=1,
        observed_at=datetime.now(UTC),
    )
    original_copy = ManagerAnchorSnapshot.model_copy

    def counting_copy(self: ManagerAnchorSnapshot, **kwargs: Any) -> ManagerAnchorSnapshot:
        nonlocal calls
        calls += 1
        return original_copy(self, **kwargs)

    monkeypatch.setattr(ManagerAnchorSnapshot, "model_copy", counting_copy)

    monkeypatch.setattr(offline, "validate_process_use_intent", lambda *_args: checked)
    monkeypatch.setattr(
        offline, "_manager_identity", lambda _capsule: (manager_root, manager_identity)
    )
    monkeypatch.setattr(offline, "_snapshot", lambda *_args: snapshot)
    monkeypatch.setattr(offline, "capsule_sha256", lambda _capsule: "a" * 64)
    composition = offline.ProductOfflineComposition()
    context = composition.open_manager_anchor(
        cast(Any, object()), cast(Any, object()), cast(Any, object())
    )

    anchor = await context.__aenter__()
    assert calls == 1
    await anchor.revalidate()
    anchor.close_after_revalidation()
    await context.__aexit__(None, None, None)

    assert calls == 2
    assert anchor._closed


@pytest.mark.asyncio
async def test_failed_state_persistence_cleanup_survives_cancellation_and_drains_pipes(
    tmp_path: Path,
) -> None:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-c",
        "import time; time.sleep(30)",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    start_time = offline._process_start_time(process.pid)
    composition = offline.ProductOfflineComposition()
    assert composition._retained_processes is not None
    composition._retained_processes[process.pid] = process
    state_path = tmp_path / "offline-process-use" / "fixture-unit.json"
    state_path.parent.mkdir()
    state_path.write_text("{}", encoding="ascii")

    cleanup = asyncio.create_task(composition._settle_failed_spawn(process, state_path, start_time))
    await asyncio.sleep(0)
    cleanup.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cleanup

    assert process.returncode is not None
    assert process.stdout is not None and process.stdout.at_eof()
    assert process.stderr is not None and process.stderr.at_eof()
    assert composition._retained_processes == {}
    assert not state_path.exists()


@pytest.mark.asyncio
async def test_spawn_state_write_failure_retains_stops_and_joins_the_created_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    executable = tmp_path / "fake-app-server"
    prepare_fake_app_server(executable)
    profile_root = tmp_path / "profile"
    profile_root.mkdir()
    capsule = SimpleNamespace(
        profiles=(
            SimpleNamespace(
                profile_id="profile.fixture",
                lock=SimpleNamespace(path=str(profile_root / "profile.lock")),
            ),
        ),
        runtime_id="runtime.fixture",
        candidate_generation=1,
        executables=(
            SimpleNamespace(
                name="codex",
                identity=SimpleNamespace(physical=SimpleNamespace(path=str(executable))),
            ),
        ),
    )
    intent = SimpleNamespace(
        launch_token="launch.fixture",
        unit_name="unit.fixture",
        process_use_id="process.fixture",
        profile_id="profile.fixture",
        runtime_id="runtime.fixture",
        owner_generation=1,
        expected_control_group="/fixture/unit",
    )
    context = SimpleNamespace(
        identity=SimpleNamespace(launch_token="launch.fixture"), capsule=capsule
    )
    scope = SimpleNamespace(process_use_context=context, lock=SimpleNamespace(fd=0))
    composition = offline.ProductOfflineComposition()
    launch_intents = cast(Any, composition)._launch_intents
    assert launch_intents is not None
    launch_intents["launch.fixture"] = (intent, object())
    monkeypatch.setattr(offline, "validate_process_use_intent", lambda *_args: intent)
    monkeypatch.setattr(offline, "verify_capsule_physical_identities", lambda *_args: None)
    monkeypatch.setattr(offline, "capsule_sha256", lambda _capsule: "a" * 64)

    real_create_subprocess_exec = asyncio.create_subprocess_exec

    async def create_live_fixture_process(
        *_args: object, **kwargs: Any
    ) -> asyncio.subprocess.Process:
        return await real_create_subprocess_exec(
            sys.executable,
            "-I",
            "-c",
            "import time; time.sleep(30)",
            **kwargs,
        )

    monkeypatch.setattr(asyncio, "create_subprocess_exec", create_live_fixture_process)
    real_write_state = offline._write_state_record
    writes: list[bool] = []

    def fail_running_state(path: Path, row: dict[str, Any], *, exclusive: bool = False) -> None:
        writes.append(exclusive)
        if not exclusive:
            raise OSError("injected state persistence failure")
        real_write_state(path, row, exclusive=exclusive)

    monkeypatch.setattr(offline, "_write_state_record", fail_running_state)
    real_settle = offline._settle_spawned_process
    settled: list[asyncio.subprocess.Process] = []

    async def observe_settlement(
        process: asyncio.subprocess.Process, start_time_ticks: int | None = None
    ) -> None:
        await real_settle(process, start_time_ticks)
        settled.append(process)

    monkeypatch.setattr(offline, "_settle_spawned_process", observe_settlement)
    descriptor = os.open(os.devnull, os.O_RDONLY)
    scope.lock.fd = descriptor
    try:
        with pytest.raises(OSError, match="injected state persistence failure"):
            await composition.spawn_fake_app_server(
                cast(Any, scope),
                (str(executable), "app-server"),
                {"HOME": str(profile_root)},
                str(profile_root),
                "fixture",
                4096,
            )
    finally:
        os.close(descriptor)

    assert writes == [True, False]
    assert len(settled) == 1
    process = settled[0]
    assert process.returncode is not None
    assert process.stdout is not None and process.stdout.at_eof()
    assert process.stderr is not None and process.stderr.at_eof()
    assert composition._retained_processes == {}
    assert not (profile_root / ".offline-process-use" / "unit.fixture.json").exists()
