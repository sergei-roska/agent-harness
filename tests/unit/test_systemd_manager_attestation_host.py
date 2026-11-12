"""Real-host systemd evidence for the unprivileged manager-root attestation."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from scope_support import (
    MANAGER_CONTEXT_AVAILABLE,
    PIDFD_OPEN_AVAILABLE,
    USER_MANAGER_AVAILABLE,
    stop_units,
)
from test_product_runtime_resource_factory import (
    RUNTIME,
    _configure_codex_capsule,
    _runtime_command,
    _valid_root,
)

import agent_harness
from agent_harness.runtime.local import (
    LocalOwnerLock,
)
from agent_harness.runtime.product_offline_composition import (
    prepare_fake_app_server,
)
from agent_harness.runtime.product_process_controller import (
    ProductRuntimeProcessController,
)
from agent_harness.runtime.product_resources import ProductRuntimeResourceFactory
from agent_harness.runtime.product_systemd_fake_composition import (
    ProductSystemdFakeComposition,
)


@pytest.mark.skipif(
    not USER_MANAGER_AVAILABLE or not PIDFD_OPEN_AVAILABLE or not MANAGER_CONTEXT_AVAILABLE,
    reason="requires a reachable user manager, pidfd support, and manager namespace access",
)
def test_installed_wheel_systemd_abandoned_owner_recovery_appends_v2_proven_empty(
    tmp_path: Path,
) -> None:
    checkout = Path(__file__).resolve().parents[2]
    package_path = Path(agent_harness.__file__).resolve()
    if package_path.is_relative_to(checkout / "src"):
        pytest.skip("requires the source-external installed wheel")
    assert package_path.is_relative_to(Path(sys.prefix).resolve())
    assert not any(str(checkout / "src") in entry for entry in sys.path)

    fixture_role_id = "role.codex.test-fixture"
    root = _valid_root(tmp_path, role_id=fixture_role_id)
    LocalOwnerLock(root).acquire().close()
    support_binary = tmp_path / "fake-owner-python"
    shutil.copyfile(Path(sys.executable).resolve(), support_binary)
    support_binary.chmod(0o755)
    systemd_run_binary = shutil.which("systemd-run")
    systemctl_binary = shutil.which("systemctl")
    busctl_binary = shutil.which("busctl")
    env_binary = shutil.which("env")
    if (
        systemd_run_binary is None
        or systemctl_binary is None
        or busctl_binary is None
        or env_binary is None
    ):
        pytest.skip("installed-wheel systemd test requires the local systemd tools")
    systemd_run_binary = str(Path(systemd_run_binary).resolve(strict=True))
    systemctl_binary = str(Path(systemctl_binary).resolve(strict=True))
    busctl_binary = str(Path(busctl_binary).resolve(strict=True))
    env_binary = str(Path(env_binary).resolve(strict=True))
    copied_systemd_tools = tmp_path / "systemd-tools"
    copied_systemd_tools.mkdir(mode=0o700)
    copied_binaries: dict[str, str] = {}
    for name, source in (
        ("systemd-run", systemd_run_binary),
        ("systemctl", systemctl_binary),
        ("busctl", busctl_binary),
        ("env", env_binary),
    ):
        destination = copied_systemd_tools / name
        shutil.copyfile(source, destination)
        destination.chmod(Path(source).stat().st_mode & 0o777)
        copied_binaries[name] = str(destination)
    systemd_run_binary = copied_binaries["systemd-run"]
    systemctl_binary = copied_binaries["systemctl"]
    busctl_binary = copied_binaries["busctl"]
    env_binary = copied_binaries["env"]
    fake_codex = tmp_path / "offline-fake-codex"
    prepare_fake_app_server(fake_codex)
    provider_digest, _profiles_root = _configure_codex_capsule(
        root,
        role_id=fixture_role_id,
        codex_binary=str(fake_codex),
        support_binary=str(support_binary),
        systemd_run_binary=systemd_run_binary,
        systemctl_binary=systemctl_binary,
        busctl_binary=busctl_binary,
        env_binary=env_binary,
        runtime_directory=f"/run/user/{os.getuid()}",
        cgroup_root_path="/sys/fs/cgroup",
    )

    from agent_harness.contracts import GlobalInstructionBundle
    from agent_harness.core.product_runner import ProductRunner
    from agent_harness.core.product_snapshot import build_product_snapshot

    resources = ProductRuntimeResourceFactory(
        root, RUNTIME, expected_provider_runtime_digest=provider_digest
    ).open_existing()
    project_id = "project.alpha"
    build_product_snapshot(
        resources.catalog,
        resources.configuration,
        project_id=project_id,
        agent_ids=("agent.codex", "agent.fake"),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.installed-systemd-test",
            revision=1,
            text="Run only the local fixed fake AppServer fixture.",
        ),
        snapshot_id="snapshot.installed-systemd-test",
        created_at=datetime.now(UTC),
    )
    controller = ProductRuntimeProcessController(
        root,
        RUNTIME,
        _offline_composition=ProductSystemdFakeComposition(),
    )
    try:
        started = controller.start(
            _runtime_command("command.installed-systemd-test.start", "START", 0)
        )
        assert started.wait_status == "RESOLVED"
        assert started.command is not None and started.command.outcome == "SUCCEEDED"
        first_owner = started.inspection.head.owner if started.inspection.head is not None else None
        assert first_owner is not None and first_owner.state == "RUNNING"
        assert first_owner.execution_basis == "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1"
        runner = next(
            binding.runner for binding in resources.bindings if binding.project_id == project_id
        )
        assert isinstance(runner, ProductRunner)
        task_key = asyncio.run(
            runner.submit(
                task_id="task.installed-systemd-test",
                goal="Complete one local fake Codex Task.",
                acceptance_criteria=("The fake Task reaches its normal review state.",),
                snapshot_id="snapshot.installed-systemd-test",
            )
        )
        deadline = time.monotonic() + 30
        stored = None
        while time.monotonic() < deadline:
            stored = resources.tasks.get_task(task_key)
            if stored is not None and stored.task.state in (
                "WAITING_FOR_APPROVAL",
                "COMPLETED",
                "FAILED",
                "CANCELLED",
            ):
                break
            time.sleep(0.05)
        assert stored is not None and stored.task.state == "WAITING_FOR_APPROVAL"

        before = resources.invocations.list_process_uses(RUNTIME, 1, limit=16)
        assert before.next_cursor is None and len(before.records) == 2
        assert all(
            [event.event_kind for event in item.events] == ["OBSERVED"] for item in before.records
        )

        # Abandon the owner without STOP so the next START runs prior-generation recovery with the
        # real manager attestation, exact-unit observation and cgroup observation.
        old_process = controller._candidates[-1].process
        old_process.kill()
        old_process.wait(timeout=10)
        recovered = controller.start(
            _runtime_command("command.installed-systemd-test.recover", "START", 1, seconds=60)
        )
        assert recovered.wait_status == "RESOLVED"
        assert recovered.command is not None and recovered.command.outcome == "SUCCEEDED"
        second_owner = (
            recovered.inspection.head.owner if recovered.inspection.head is not None else None
        )
        assert second_owner is not None and second_owner.identity.generation == 2
        assert second_owner.execution_basis == "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1"

        proved = resources.invocations.list_process_uses(RUNTIME, 1, limit=16)
        assert proved.next_cursor is None and len(proved.records) == 2
        for record in proved.records:
            assert [event.event_kind for event in record.events] == ["OBSERVED", "PROVEN_EMPTY"]
            proof = json.loads(record.events[-1].event_payload)
            intent = json.loads(record.intent.intent_payload)
            assert proof["evidence_version"] == 2
            assert proof["attestation_version"] == 1
            assert proof["manager_peer_binding"] == "NONE"
            assert "manager_cgroup_namespace" not in proof
            assert "manager_mount_namespace" not in proof
            assert proof["observer_cgroup_namespace"]["inode"] == 0xEFFFFFFB
            assert proof["user_manager_init_scope_control_group"].endswith("/init.scope")
            assert proof["mount_count"] >= 1 and 1 <= proof["mountinfo_attempts"] <= 3
            assert proof["attested_cgroup2_mount_id"] == proof["cgroup2_mount_id"]
            unit_after = proof["unit_observation_after"]
            subtree = proof["subtree_result"]
            assert unit_after["unit_name"] == record.intent.unit_name
            assert unit_after["status"] in ("ABSENT", "PRESENT_STOPPED", "PRESENT_STOPPED_PRUNED")
            assert subtree["status"] in ("ABSENT", "POPULATED")
            if subtree["status"] == "POPULATED":
                assert subtree["control_group"] == intent["expected_control_group"]
                assert subtree["populated"] == 0
        final_stop = controller.stop(
            _runtime_command("command.installed-systemd-test.final-stop", "STOP", 2)
        )
        assert final_stop.wait_status == "RESOLVED"
        assert final_stop.command is not None and final_stop.command.outcome == "SUCCEEDED"
    finally:
        for candidate in controller._candidates:
            if candidate.process.poll() is None:
                candidate.process.terminate()
                candidate.process.wait(timeout=10)
        if USER_MANAGER_AVAILABLE:
            stop_units("profile.codex")
