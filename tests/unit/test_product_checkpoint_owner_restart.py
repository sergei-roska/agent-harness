from __future__ import annotations

import asyncio
import hashlib
import shutil
import signal
import socket
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from codex_credential_support import seed_eligible
from test_product_runtime_resource_factory import (
    RUNTIME,
    _configure_codex_capsule,
    _runtime_command,
    _valid_root,
)

import agent_harness
from agent_harness.contracts import (
    AccountProfile,
    AgentDefinition,
    GlobalInstructionBundle,
    RunScope,
)
from agent_harness.core.product_runner import ProductRunner
from agent_harness.core.product_snapshot import build_product_snapshot
from agent_harness.core.workspaces import workspace_ref
from agent_harness.runtime.product_offline_composition import (
    ProductOfflineComposition,
    prepare_fake_app_server,
)
from agent_harness.runtime.product_process_controller import ProductRuntimeProcessController
from agent_harness.runtime.product_resources import ProductRuntimeResourceFactory
from agent_harness.state.product_catalog import CatalogAgent, CatalogProfile
from agent_harness.state.sqlite_product_catalog import SQLiteProductCatalog


def test_installed_wheel_product_owner_restarts_after_quota_checkpoint_before_next_attempt(
    tmp_path: Path,
) -> None:
    checkout = Path(__file__).resolve().parents[2]
    package_path = Path(agent_harness.__file__).resolve()
    if package_path.is_relative_to(checkout / "src"):
        pytest.skip("requires the source-external installed-wheel interpreter")
    assert package_path.is_relative_to(Path(sys.prefix).resolve())
    assert not any(str(checkout / "src") in entry for entry in sys.path)

    try:
        writer, reader = socket.socketpair()
    except PermissionError:
        pytest.skip("the managed sandbox blocks local socketpair creation")
    try:
        writer.send(b"x")
        assert reader.recv(1) == b"x"
    except PermissionError:
        pytest.skip("the managed sandbox blocks the asyncio socketpair wakeup")
    finally:
        writer.close()
        reader.close()

    fixture_role_id = "role.codex.test-fixture"
    root = _valid_root(tmp_path, role_id=fixture_role_id)
    from agent_harness.runtime.local import LocalOwnerLock

    LocalOwnerLock(root).acquire().close()
    support_binary = tmp_path / "fake-owner-python"
    shutil.copyfile(Path(sys.executable).resolve(), support_binary)
    support_binary.chmod(0o755)
    fake_codex = tmp_path / "offline-checkpoint-restart-codex"
    prepare_fake_app_server(fake_codex, checkpoint_restart_test=True)
    provider_digest, profiles_root = _configure_codex_capsule(
        root,
        role_id=fixture_role_id,
        codex_binary=str(fake_codex),
        support_binary=str(support_binary),
    )

    primary_account = "offline-profile.codex"
    secondary_account = "offline-profile.codex.secondary"
    primary_hash = hashlib.sha256(primary_account.encode("ascii")).hexdigest()
    secondary_hash = hashlib.sha256(secondary_account.encode("ascii")).hexdigest()
    catalog = SQLiteProductCatalog(root / "product-catalog.sqlite")
    primary = catalog.get_profile("profile.codex")
    assert primary is not None
    catalog.put_profile(
        primary.model_copy(update={"settings_revision": 2, "account_id_sha256": primary_hash}),
        expected_settings_revision=1,
    )

    secondary_profile_id = "profile.codex.secondary"
    secondary_root = profiles_root / secondary_profile_id
    secondary_root.mkdir(mode=0o700)
    (secondary_root / "codex").mkdir(mode=0o700)
    (secondary_root / "home").mkdir(mode=0o700)
    lock_path = secondary_root / "profile.lock"
    lock_path.touch(mode=0o600)
    lock_path.chmod(0o600)
    seed_eligible(profiles_root, "profile.codex")
    seed_eligible(profiles_root, secondary_profile_id)
    catalog.put_profile(
        CatalogProfile(
            settings_revision=1,
            profile=AccountProfile(
                profile_id=secondary_profile_id,
                revision=1,
                name="Secondary Codex test profile",
                provider_id="provider.codex",
            ),
            profiles_root_ref=str(profiles_root),
            enabled=True,
            account_id_sha256=secondary_hash,
        ),
        expected_settings_revision=None,
    )
    secondary_agent_id = "agent.codex.secondary"
    catalog.put_agent(
        CatalogAgent(
            agent=AgentDefinition(
                agent_id=secondary_agent_id,
                revision=1,
                name="Secondary Codex test agent",
                role_id=fixture_role_id,
                role_revision=1,
                provider_id="provider.codex",
                profile_id=secondary_profile_id,
                priority=0,
            ),
            status="PRODUCT",
        ),
        None,
    )

    resources = ProductRuntimeResourceFactory(
        root, RUNTIME, expected_provider_runtime_digest=provider_digest
    ).open_existing()
    project_id = "project.alpha"
    snapshot_id = "snapshot.installed-checkpoint-restart"
    build_product_snapshot(
        resources.catalog,
        resources.configuration,
        project_id=project_id,
        agent_ids=("agent.codex", secondary_agent_id),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.installed-checkpoint-restart",
            revision=1,
            text="Continue from the retained checkpoint after owner restart.",
        ),
        snapshot_id=snapshot_id,
        created_at=datetime.now(UTC),
    )
    project = resources.configuration.get_latest_project(project_id)
    assert project is not None
    resources.configuration.save_project_revision(
        project.model_copy(
            update={
                "config_revision": project.config_revision + 1,
                "enabled_agent_ids": ("agent.fake", "agent.codex", secondary_agent_id),
            }
        ),
        project.config_revision,
    )
    runner = next(
        binding.runner for binding in resources.bindings if binding.project_id == project_id
    )
    assert isinstance(runner, ProductRunner)
    task_key = asyncio.run(
        runner.submit(
            task_id="task.installed-checkpoint-restart",
            goal="Create a result after the primary fake account reaches quota.",
            acceptance_criteria=("The secondary account completes from the safe checkpoint.",),
            snapshot_id=snapshot_id,
        )
    )
    controller = ProductRuntimeProcessController(
        root,
        RUNTIME,
        _offline_composition=ProductOfflineComposition(),
    )
    secondary_home = secondary_root / "codex"
    gate = secondary_home / ".agent-harness-offline-checkpoint-restart-gate"
    release = secondary_home / ".agent-harness-offline-checkpoint-restart-release"

    def release_observer() -> None:
        pending = release.with_suffix(".pending")
        pending.write_bytes(b"released\n")
        pending.chmod(0o600)
        pending.replace(release)

    stop_generation = 2
    try:
        start_command = _runtime_command(
            "command.installed-checkpoint-restart.start", "START", 0, seconds=60
        )
        started = controller.start(start_command)
        deadline = time.monotonic() + 45
        while started.wait_status == "TIMED_OUT" and time.monotonic() < deadline:
            started = controller.start(start_command)
        assert started.wait_status == "RESOLVED"
        assert started.command is not None and started.command.outcome == "SUCCEEDED"

        deadline = time.monotonic() + 45
        while time.monotonic() < deadline and not gate.exists():
            time.sleep(0.01)
        assert gate.exists(), "the secondary quota read did not reach its restart gate"

        scope = RunScope(project_id=project_id, task_id=task_key.task_id, run_id="run.1")
        first_bundle = resources.execution.get_run_bundle(scope)
        assert first_bundle is not None
        assert len(first_bundle.bundle.steps) == 1
        assert len(first_bundle.bundle.attempts) == 1
        first_attempt = first_bundle.bundle.attempts[0]
        assert first_attempt.attempt_id == "attempt.1.1"
        assert first_attempt.outcome == "FAILED"
        first_invocation = resources.invocations.get_invocation_for_attempt(scope, "attempt.1.1")
        assert first_invocation is not None and first_invocation.phase == "RECEIVED"
        assert first_invocation.receipt is not None
        first_result = first_invocation.receipt.response.exchange.result
        assert first_result is not None
        assert first_result.error is not None and first_result.error.kind == "VERIFIED_QUOTA"
        from agent_harness.core.product_runner_rules import final_message

        first_result_message = final_message(first_invocation)
        assert first_result_message == "Created a safe checkpoint before quota."
        workspace = resources.workspace_managers[0].resolve(workspace_ref(task_key.task_id))
        assert (workspace / "checkpoint.txt").read_text(encoding="ascii") == (
            "checkpoint before quota switch\n"
        )
        assert not (workspace / "result.txt").exists()

        first_candidate = next(
            candidate
            for candidate in controller._candidates
            if candidate.command_id == started.command.command.command_id
        )
        first_process = first_candidate.process
        assert first_process.poll() is None
        first_process.send_signal(signal.SIGTERM)
        assert first_process.wait(timeout=10) is not None
        assert controller.inspect().lock_status == "AVAILABLE"

        release_observer()
        old_observer_pid, old_observer_start = map(
            int, gate.read_text(encoding="ascii").strip().split(":")
        )
        from agent_harness.runtime.product_offline_composition import _process_status

        observer_deadline = time.monotonic() + 10
        while time.monotonic() < observer_deadline:
            if _process_status(old_observer_pid, old_observer_start) == "ABSENT":
                break
            time.sleep(0.01)
        else:
            pytest.fail("the gated fake quota observer did not exit after release")
        gate.unlink()

        recovery_command = _runtime_command(
            "command.installed-checkpoint-restart.recover", "START", 1, seconds=60
        )
        recovered = controller.start(recovery_command)
        deadline = time.monotonic() + 45
        while recovered.wait_status == "TIMED_OUT" and time.monotonic() < deadline:
            recovered = controller.start(recovery_command)
        assert recovered.wait_status == "RESOLVED"
        assert recovered.command is not None and recovered.command.outcome == "SUCCEEDED"
        assert recovered.inspection.head is not None
        recovered_owner = recovered.inspection.head.owner
        assert recovered_owner is not None
        assert recovered_owner.identity.generation == 2
        assert recovered_owner.state == "RUNNING"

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

        final_bundle = resources.execution.get_run_bundle(scope)
        assert final_bundle is not None
        assert [item.attempt_id for item in final_bundle.bundle.attempts] == [
            "attempt.1.1",
            "attempt.2.1",
        ]
        second_invocation = resources.invocations.get_invocation_for_attempt(scope, "attempt.2.1")
        assert second_invocation is not None and second_invocation.phase == "RECEIVED"
        assert second_invocation.receipt is not None
        second_result = second_invocation.receipt.response.exchange.result
        assert second_result is not None and second_result.outcome == "SUCCEEDED"
        assert "Diff against the base:" in second_invocation.plan.request.instructions
        assert "+checkpoint before quota switch" in second_invocation.plan.request.instructions
        assert first_result_message in second_invocation.plan.request.instructions
        assert (workspace / "result.txt").read_text(encoding="ascii") == (
            "completed after profile switch\n"
        )
        retained_first = resources.invocations.get_invocation_for_attempt(scope, "attempt.1.1")
        assert retained_first is not None and retained_first == first_invocation

        stopped = controller.stop(
            _runtime_command("command.installed-checkpoint-restart.stop", "STOP", stop_generation)
        )
        assert stopped.wait_status == "RESOLVED"
        assert stopped.command is not None and stopped.command.outcome == "SUCCEEDED"
        assert stopped.child_exit_code == 0
        assert stopped.inspection.lock_status == "AVAILABLE"
    finally:
        if not release.exists():
            release_observer()
        for candidate in controller._candidates:
            if candidate.process.poll() is None:
                candidate.process.terminate()
                candidate.process.wait(timeout=10)
