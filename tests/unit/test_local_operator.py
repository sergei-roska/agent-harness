from __future__ import annotations

import dataclasses
import json
import os
import sqlite3
import stat
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, cast

import pytest
from test_product_runtime_resource_factory import RUNTIME as PRODUCT_RUNTIME
from test_product_runtime_resource_factory import (
    _provider_runtime_config,
    _write_provider_runtime_config,
)
from test_product_runtime_resource_factory import _valid_root as _valid_product_root

import agent_harness.runtime.product_provisioning as product_provisioning
from agent_harness.contracts import (
    AccountProfile,
    AgentDefinition,
    ConfigurationSnapshot,
    GlobalInstructionBundle,
    ProjectDefinition,
    RoleDefinition,
    SecretReference,
)
from agent_harness.contracts.runtime import (
    LocalProcessIdentity,
    RuntimeCommand,
    RuntimeCommandRecord,
    RuntimeOwnerIdentity,
    RuntimeOwnerRecord,
)
from agent_harness.control_plane import operator
from agent_harness.control_plane import product_catalog_operator_service as product_catalog_service
from agent_harness.core.developer_tools import DeveloperToolPolicy
from agent_harness.core.workspace_files import WorkspaceFilePolicy
from agent_harness.roles.developer import developer_role
from agent_harness.runtime.empty_owner import EmptyOwnerCommandResult, EmptyOwnerInspection
from agent_harness.runtime.local import LocalOwnerLock, ProcessObservation
from agent_harness.runtime.product_control import ProductRuntimeCommandService
from agent_harness.runtime.product_process_controller import ProductRuntimeProcessInspection
from agent_harness.runtime.product_resources import (
    ProductRuntimeManifest,
    ProductRuntimeResourceFactory,
)
from agent_harness.state.interfaces import UnsupportedStorageFormat
from agent_harness.state.product_catalog import (
    CatalogAgent,
    CatalogProfile,
    CatalogRole,
    ProjectRepositoryRecord,
    RoleApprovalEvent,
)
from agent_harness.state.runtime_control import RuntimeControlHead
from agent_harness.state.sqlite_configuration import SQLiteConfigurationStore
from agent_harness.state.sqlite_product_catalog import SQLiteProductCatalog


def project() -> ProjectDefinition:
    return ProjectDefinition(
        project_id="project.operator",
        config_revision=1,
        name="Operator",
        workspace_ref="workspace:operator",
        project_type="test",
        instructions="operator instructions",
    )


def staged_profile(profiles_root: Path, **updates: Any) -> CatalogProfile:
    values: dict[str, Any] = {
        "settings_revision": 1,
        "profile": AccountProfile(
            profile_id="profile.staged",
            revision=1,
            name="Staged profile",
            provider_id="provider.codex",
        ),
        "profiles_root_ref": str(profiles_root),
        "enabled": False,
        "allow_credit_use": False,
        "account_id_sha256": None,
    }
    values.update(updates)
    return CatalogProfile(**values)


def snapshot() -> ConfigurationSnapshot:
    return ConfigurationSnapshot(
        snapshot_id="snapshot.operator",
        created_at=datetime(2026, 10, 25, 8, tzinfo=UTC),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.operator", revision=1, text="global instructions"
        ),
        project=project(),
    )


def command(
    command_id: str,
    operation: Literal["START", "STOP"],
    generation: int,
    *,
    runtime_id: str = "runtime.operator",
) -> RuntimeCommand:
    now = datetime.now(UTC)
    return RuntimeCommand(
        command_id=command_id,
        runtime_id=runtime_id,
        actor_ref="actor.operator",
        operation=operation,
        target_generation=generation,
        requested_at=now,
        deadline=now + timedelta(seconds=30),
    )


def invoke(
    root: Path,
    operation: str,
    request: dict[str, Any] | None = None,
    *,
    input_path: str | None = None,
    stdin: bytes | None = None,
    extra: tuple[str, ...] = (),
    runtime_id: str = "runtime.operator",
) -> tuple[int, dict[str, Any], bytes, bytes]:
    argv = [
        sys.executable,
        "-I",
        "-m",
        "agent_harness.control_plane.operator",
        "--state-root",
        str(root),
        "--runtime-id",
        runtime_id,
        operation,
    ]
    if input_path is not None:
        argv.extend(("--input", input_path))
    elif request is not None:
        path = root.parent / f"{operation}.json"
        path.write_text(json.dumps(request), encoding="utf-8")
        argv.extend(("--input", str(path)))
    argv.extend(extra)
    result = subprocess.run(argv, input=stdin, capture_output=True, check=False, timeout=20)
    assert result.stderr == b""
    response = json.loads(result.stdout) if result.stdout else {}
    return result.returncode, response, result.stdout, result.stderr


def encoded(model: object) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(model.model_dump_json()))  # type: ignore[attr-defined]


def seed_synthetic_approved_manifest_binding(root: Path) -> ProductRuntimeManifest:
    project_definition = ProjectDefinition(
        project_id="project.manifest",
        config_revision=1,
        name="Manifest test",
        workspace_ref="task-workspace",
        project_type="test",
        enabled_role_ids=("role.manifest",),
    )
    configuration = SQLiteConfigurationStore(root / "configuration.sqlite")
    configuration.save_project_revision(project_definition, None)
    catalog_path = root / "product-catalog.sqlite"
    catalog = SQLiteProductCatalog(catalog_path, existing_only=True)
    role = RoleDefinition(
        role_id="role.manifest",
        revision=1,
        name="Synthetic manifest role",
    )
    catalog.put_role(CatalogRole(role=role, status="PRODUCT"), None)
    event = RoleApprovalEvent(
        role_id=role.role_id,
        role_revision=role.revision,
        sequence=1,
        kind="APPROVED",
        actor="actor.synthetic",
        at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    with sqlite3.connect(catalog_path) as connection:
        connection.execute(
            "INSERT INTO role_events(role_id, role_revision, sequence, payload) "
            "VALUES (?, ?, ?, ?)",
            (role.role_id, role.revision, event.sequence, event.model_dump_json()),
        )
    return ProductRuntimeManifest.model_validate(
        {
            "format": "agent-harness-product-runtime-v1",
            "runtime_id": "runtime.operator",
            "projects": [{"project_id": project_definition.project_id, "role_id": role.role_id}],
        }
    )


def seed_synthetic_product_snapshot_catalog(
    root: Path, profiles_root: Path, *, profile_enabled: bool = True
) -> tuple[ProjectDefinition, CatalogProfile, CatalogRole, CatalogAgent]:
    project_definition = project()
    configuration = SQLiteConfigurationStore(root / "configuration.sqlite")
    configuration.save_project_revision(project_definition, None)

    catalog_path = root / "product-catalog.sqlite"
    catalog = SQLiteProductCatalog(catalog_path, existing_only=True)
    profile_record = staged_profile(profiles_root, enabled=profile_enabled)
    catalog.put_profile(profile_record, None)
    role = CatalogRole(
        role=RoleDefinition(
            role_id="role.snapshot",
            revision=1,
            name="Synthetic snapshot role",
        ),
        status="PRODUCT",
    )
    catalog.put_role(role, None)
    event = RoleApprovalEvent(
        role_id=role.role.role_id,
        role_revision=role.role.revision,
        sequence=1,
        kind="APPROVED",
        actor="actor.synthetic",
        at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    with sqlite3.connect(catalog_path) as connection:
        connection.execute(
            "INSERT INTO role_events(role_id, role_revision, sequence, payload) "
            "VALUES (?, ?, ?, ?)",
            (role.role.role_id, role.role.revision, event.sequence, event.model_dump_json()),
        )
    agent = CatalogAgent(
        agent=AgentDefinition(
            agent_id="agent.snapshot",
            revision=1,
            name="Synthetic snapshot agent",
            role_id=role.role.role_id,
            role_revision=role.role.revision,
            provider_id="provider.codex",
            profile_id=profile_record.profile.profile_id,
        ),
        status="PRODUCT",
    )
    catalog.put_agent(agent, None)
    return project_definition, profile_record, role, agent


def seed_synthetic_developer_snapshot_catalog(
    root: Path, profiles_root: Path
) -> tuple[ProjectDefinition, CatalogProfile, CatalogAgent]:
    project_definition = ProjectDefinition(
        project_id="project.developer",
        config_revision=1,
        name="Developer test",
        workspace_ref="task-workspace",
        project_type="test",
    )
    SQLiteConfigurationStore(root / "configuration.sqlite").save_project_revision(
        project_definition, None
    )
    catalog_path = root / "product-catalog.sqlite"
    catalog = SQLiteProductCatalog(catalog_path, existing_only=True)
    profile_record = staged_profile(
        profiles_root,
        profile=AccountProfile(
            profile_id="profile.developer",
            revision=1,
            name="Developer test profile",
            provider_id="provider.codex",
        ),
        enabled=True,
    )
    catalog.put_profile(profile_record, None)
    role = developer_role()
    catalog.put_role(CatalogRole(role=role, status="PRODUCT"), None)
    event = RoleApprovalEvent(
        role_id=role.role_id,
        role_revision=role.revision,
        sequence=1,
        kind="APPROVED",
        actor="actor.synthetic",
        at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    with sqlite3.connect(catalog_path) as connection:
        connection.execute(
            "INSERT INTO role_events(role_id, role_revision, sequence, payload) "
            "VALUES (?, ?, ?, ?)",
            (role.role_id, role.revision, event.sequence, event.model_dump_json()),
        )
    agent = CatalogAgent(
        agent=AgentDefinition(
            agent_id="agent.developer",
            revision=1,
            name="Synthetic Developer",
            role_id=role.role_id,
            role_revision=role.revision,
            provider_id="provider.codex",
            profile_id=profile_record.profile.profile_id,
        ),
        status="PRODUCT",
    )
    catalog.put_agent(agent, None)
    return project_definition, profile_record, agent


def stop_owned_owner(root: Path) -> None:
    status, response, _, _ = invoke(root, "runtime-inspect")
    if status != 0:
        return
    owner = response["data"]["owner"]
    if owner is None or owner["state"] in ("STOPPED", "FAILED"):
        return
    request = {"command": encoded(command("command.operator.cleanup", "STOP", owner["generation"]))}
    status, _, _, _ = invoke(root, "runtime-stop", request)
    if status != 0:
        invoke(root, "runtime-stop", request)


def stop_product_owner(root: Path) -> None:
    status, response, _, _ = invoke(root, "product-runtime-inspect", runtime_id=PRODUCT_RUNTIME)
    if status != 0:
        return
    owner = response["data"]["owner"]
    if owner is None or owner["state"] in ("STOPPED", "FAILED"):
        return
    request = {
        "command": encoded(
            command(
                "command.operator.product.cleanup",
                "STOP",
                owner["generation"],
                runtime_id=PRODUCT_RUNTIME,
            )
        )
    }
    status, _, _, _ = invoke(root, "product-runtime-stop", request, runtime_id=PRODUCT_RUNTIME)
    if status != 0:
        invoke(root, "product-runtime-stop", request, runtime_id=PRODUCT_RUNTIME)


def test_all_eight_operations_and_real_runtime_round_trip(
    tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    root.chmod(0o700)
    request.addfinalizer(lambda: stop_owned_owner(root))
    first = project()
    status, response, _, _ = invoke(
        root,
        "project-save",
        {"project": encoded(first), "expected_previous_revision": None},
    )
    assert status == 0 and response["data"] == {"result": "created"}
    status, response, _, _ = invoke(
        root,
        "project-save",
        {"project": encoded(first), "expected_previous_revision": None},
    )
    assert status == 0 and response["data"] == {"result": "unchanged"}

    for operation, payload in (
        ("project-read", {"project_id": first.project_id, "revision": 1}),
        ("project-latest", {"project_id": first.project_id}),
    ):
        status, response, _, _ = invoke(root, operation, payload)
        assert status == 0 and response["data"]["project_id"] == first.project_id
    status, response, _, _ = invoke(root, "snapshot-save", {"snapshot": encoded(snapshot())})
    assert status == 0 and response["data"] == {"result": "created"}
    status, response, _, _ = invoke(root, "snapshot-save", {"snapshot": encoded(snapshot())})
    assert status == 0 and response["data"] == {"result": "unchanged"}
    status, response, _, _ = invoke(
        root,
        "snapshot-read",
        {"project_id": first.project_id, "snapshot_id": "snapshot.operator"},
    )
    assert status == 0 and response["data"]["snapshot_id"] == "snapshot.operator"
    status, response, _, _ = invoke(
        root,
        "snapshot-read",
        {"project_id": "project.other", "snapshot_id": "snapshot.operator"},
    )
    assert status == 3 and response["status"] == "NOT_FOUND"

    start = command("command.operator.start", "START", 0)
    status, response, _, _ = invoke(root, "runtime-start", {"command": encoded(start)})
    assert status == 0 and response["data"]["command"]["outcome"] == "SUCCEEDED"
    assert response["data"]["inspection"]["owner"]["state"] == "RUNNING"
    serialized = json.dumps(response)
    assert "owner_token" not in serialized and "reason" not in serialized
    assert "diagnostic" not in serialized

    during = project().model_copy(update={"config_revision": 2, "name": "During Runtime"})
    status, response, _, _ = invoke(
        root,
        "project-save",
        {"project": encoded(during), "expected_previous_revision": 1},
    )
    assert status == 0 and response["data"] == {"result": "created"}
    status, response, _, _ = invoke(
        root, "project-read", {"project_id": "project.operator", "revision": 2}
    )
    assert status == 0 and response["data"]["name"] == "During Runtime"

    status, retry, _, _ = invoke(root, "runtime-start", {"command": encoded(start)})
    assert status == 0 and retry["data"]["command"]["outcome"] == "SUCCEEDED"
    assert retry["data"]["registration_receipt"]["result"] == "ALREADY_REGISTERED"
    assert retry["data"]["spawned_candidate"] is False

    status, inspected, _, _ = invoke(root, "runtime-inspect")
    assert status == 0 and inspected["data"]["owner"]["state"] == "RUNNING"
    stop = command("command.operator.stop", "STOP", 1)
    status, response, _, _ = invoke(root, "runtime-stop", {"command": encoded(stop)})
    assert status == 0 and response["data"]["command"]["outcome"] == "SUCCEEDED"
    assert response["data"]["inspection"]["owner"]["state"] == "STOPPED"
    serialized = json.dumps(response)
    assert "owner_token" not in serialized and "reason" not in serialized
    assert "diagnostic" not in serialized
    after = project().model_copy(update={"config_revision": 3, "name": "After Runtime"})
    status, response, _, _ = invoke(
        root,
        "project-save",
        {"project": encoded(after), "expected_previous_revision": 2},
    )
    assert status == 0 and response["data"] == {"result": "created"}

    conflicted_snapshot = snapshot().model_copy(
        update={
            "global_instructions": GlobalInstructionBundle(
                bundle_id="global.operator", revision=1, text="different immutable snapshot"
            )
        }
    )
    status, response, _, _ = invoke(
        root, "snapshot-save", {"snapshot": encoded(conflicted_snapshot)}
    )
    assert status == 4 and response["error"]["code"] == "CONFIGURATION_CONFLICT"


def test_missing_reads_conflict_and_invalid_input_do_not_open_state(tmp_path: Path) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    status, response, _, _ = invoke(
        root,
        "project-save",
        {"project": encoded(project()), "expected_previous_revision": 0},
    )
    assert status == 2 and response["error"]["code"] == "INVALID_REQUEST"
    assert not (root / "configuration.sqlite").exists()
    assert not (root / "runtime-control.sqlite").exists()

    status, response, _, _ = invoke(root, "snapshot-save", {"snapshot": encoded(snapshot())})
    assert status == 4 and response["error"]["code"] == "PROJECT_REVISION_MISSING"

    status, response, _, _ = invoke(
        root, "project-read", {"project_id": "project.absent", "revision": 1}
    )
    assert status == 3 and response["status"] == "NOT_FOUND" and response["data"] is None
    status, response, _, _ = invoke(root, "project-latest", {"project_id": "project.absent"})
    assert status == 3 and response["status"] == "NOT_FOUND"
    status, response, _, _ = invoke(
        root, "project-save", {"project": encoded(project()), "expected_previous_revision": None}
    )
    assert status == 0
    conflict = project().model_copy(update={"name": "Changed"})
    status, response, _, _ = invoke(
        root,
        "project-save",
        {"project": encoded(conflict), "expected_previous_revision": None},
    )
    assert status == 4 and response["error"]["code"] == "CONFIGURATION_CONFLICT"


@pytest.mark.parametrize(
    "raw",
    [
        b'{"project_id":"project.a","project_id":"project.b"}',
        b'{"project_id":"project.a","nested":{"revision":NaN}}',
        b"\xff",
        b"{} {}",
        b"[]",
        b'{"project_id":true}',
        b"{" + b'"x":' + b"[" * 65 + b"0" + b"]" * 65 + b"}",
        b"\xef\xbb\xbf{}",
    ],
)
def test_strict_json_errors_are_bounded_envelopes_before_state_io(
    tmp_path: Path, raw: bytes
) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    source = tmp_path / "request.json"
    source.write_bytes(raw)
    status, response, stdout, _ = invoke(root, "project-latest", input_path=str(source))
    assert status == 2 and response["error"]["code"] == "INVALID_REQUEST"
    assert stdout.endswith(b"\n") and stdout.count(b"\n") == 1
    assert not (root / "configuration.sqlite").exists()
    assert not (root / "runtime-control.sqlite").exists()


@pytest.mark.parametrize("revision", [True, "1", 1.0])
def test_strict_scalar_types_and_binding_fail_before_state_io(
    tmp_path: Path, revision: object
) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    for payload in (
        {"project_id": "Project.Invalid", "revision": 1},
        {"schema_version": True, "project_id": "project.a", "revision": 1},
        {"project_id": "project.a", "revision": revision},
    ):
        status, response, _, _ = invoke(root, "project-read", payload)
        assert status == 2 and response["error"]["code"] == "INVALID_REQUEST"

    for generation in (True, "0", 0.0):
        request = encoded(command("command.operator.scalar", "START", 0))
        request["target_generation"] = generation
        status, response, _, _ = invoke(root, "runtime-start", {"command": request})
        assert status == 2 and response["error"]["code"] == "INVALID_REQUEST"
    assert not (root / "configuration.sqlite").exists()
    assert not (root / "runtime-control.sqlite").exists()


def test_error_messages_are_fixed_and_do_not_echo_paths_or_diagnostics(tmp_path: Path) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    private_path = str(tmp_path / "private-request-name.json")
    status, response, stdout, stderr = invoke(root, "project-latest", input_path=private_path)
    assert status == 5 and stderr == b""
    assert response["error"] == {
        "code": "INPUT_IO",
        "message": "The input could not be read safely.",
    }
    assert private_path.encode() not in stdout

    missing_root = tmp_path / "missing-root"
    argv = [
        sys.executable,
        "-I",
        "-m",
        "agent_harness.control_plane.operator",
        "--state-root",
        str(missing_root),
        "--runtime-id",
        "runtime.operator",
        "runtime-inspect",
    ]
    result = subprocess.run(argv, capture_output=True, check=False)
    response = json.loads(result.stdout)
    assert result.returncode == 5 and result.stderr == b""
    assert response["error"]["code"] == "UNSAFE_STATE"
    assert str(missing_root) not in result.stdout.decode("ascii")


def test_product_infrastructure_provision_creates_empty_non_start_ready_root(
    tmp_path: Path,
) -> None:
    root = tmp_path / "product-root"
    status, response, _, _ = invoke(root, "product-runtime-provision")
    assert status == 0
    assert response["data"] == {
        "state_root": str(root),
        "runtime_id": "runtime.operator",
        "ready_for_start": False,
    }
    assert sorted(path.name for path in root.glob("*.sqlite")) == sorted(
        (
            "runtime-control.sqlite",
            "configuration.sqlite",
            "product-catalog.sqlite",
            "tasks.sqlite",
            "execution.sqlite",
            "invocations.sqlite",
            "artifacts.sqlite",
            "product-submissions.sqlite",
            "product-task-resumes.sqlite",
            "product-task-cancellations.sqlite",
        )
    )
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in root.glob("*.sqlite"))
    assert all(
        (root / name).is_dir() and stat.S_IMODE((root / name).stat().st_mode) == 0o700
        for name in (
            "runner-locks",
            "runner-quota-waits",
            "runner-quota-observation-retries",
            "projects",
            "developer-tool-bindings",
        )
    )
    catalog = SQLiteProductCatalog(root / "product-catalog.sqlite")
    assert catalog.list_roles() == ()
    assert catalog.list_agents() == ()
    assert catalog.list_profiles() == ()
    assert not (root / "product-runtime.json").exists()
    assert not (root / "product-provider-runtime.json").exists()
    assert not (root / "profiles").exists()
    assert (root / "runtime-owner.lock").is_file()


def test_product_infrastructure_provision_refuses_existing_root_unchanged(
    tmp_path: Path,
) -> None:
    root = tmp_path / "product-root"
    root.mkdir(mode=0o700)
    marker = root / "operator-data.txt"
    marker.write_bytes(b"existing user data")
    before = marker.read_bytes()

    status, response, _, _ = invoke(root, "product-runtime-provision")

    assert status == 5
    assert response["error"]["code"] == "PRODUCT_PROVISION_REFUSED"
    assert marker.read_bytes() == before
    assert sorted(path.name for path in root.iterdir()) == ["operator-data.txt"]


def test_product_repository_operator_authors_roleless_project_configuration(
    tmp_path: Path,
) -> None:
    root = tmp_path / "product-root"
    status, response, _, _ = invoke(root, "product-runtime-provision")
    assert status == 0 and response["data"]["ready_for_start"] is False

    staged_project = ProjectDefinition(
        project_id="project.operator",
        config_revision=1,
        name="Operator",
        workspace_ref="task-workspace",
        project_type="test",
        instructions="Staged project instructions.",
    )
    status, response, _, _ = invoke(
        root,
        "project-save",
        {"project": encoded(staged_project), "expected_previous_revision": None},
    )
    assert status == 0 and response["data"] == {"result": "created"}
    status, response, _, _ = invoke(root, "project-latest", {"project_id": "project.operator"})
    assert status == 0 and response["data"] == encoded(staged_project)

    repository = ProjectRepositoryRecord(
        project_id="project.operator",
        settings_revision=1,
        repository_path=str(tmp_path / "checkout"),
        base_branch="main",
    )
    save_request = {
        "repository": encoded(repository),
        "expected_settings_revision": None,
    }
    status, response, _, _ = invoke(root, "product-repository-save", save_request)
    assert status == 0 and response["data"] == {
        "result": "created",
        "project_directories": "created",
    }
    status, response, _, _ = invoke(
        root, "product-repository-read", {"project_id": "project.operator"}
    )
    assert status == 0 and response["data"] == encoded(repository)

    status, response, _, _ = invoke(root, "product-repository-save", save_request)
    assert status == 0 and response["data"] == {
        "result": "unchanged",
        "project_directories": "verified",
    }
    stale = repository.model_copy(update={"settings_revision": 2, "base_branch": "next"})
    status, response, _, _ = invoke(
        root,
        "product-repository-save",
        {"repository": encoded(stale), "expected_settings_revision": None},
    )
    assert status == 4 and response["error"]["code"] == "CONFIGURATION_CONFLICT"
    status, response, _, _ = invoke(
        root, "product-repository-read", {"project_id": "project.operator"}
    )
    assert status == 0 and response["data"] == encoded(repository)

    catalog = SQLiteProductCatalog(root / "product-catalog.sqlite", existing_only=True)
    assert catalog.list_roles() == ()
    assert catalog.list_agents() == ()
    assert catalog.list_profiles() == ()
    assert not (root / "product-runtime.json").exists()


def test_product_repository_operator_refuses_wrong_identity_without_catalog_write(
    tmp_path: Path,
) -> None:
    root = tmp_path / "product-root"
    status, _, _, _ = invoke(root, "product-runtime-provision")
    assert status == 0
    record = ProjectRepositoryRecord(
        project_id="project.operator",
        settings_revision=1,
        repository_path=str(tmp_path / "checkout"),
        base_branch="main",
    )
    status, response, _, _ = invoke(
        root,
        "product-repository-save",
        {"repository": encoded(record), "expected_settings_revision": None},
        runtime_id="runtime.other",
    )
    assert status == 5 and response["error"]["code"] == "UNSAFE_STATE"
    catalog = SQLiteProductCatalog(root / "product-catalog.sqlite", existing_only=True)
    assert catalog.get_repository("project.operator") is None


def test_product_repository_operator_refuses_unprovisioned_root_without_creating_catalog(
    tmp_path: Path,
) -> None:
    root = tmp_path / "unprovisioned"
    root.mkdir(mode=0o700)
    marker = root / "operator-data.txt"
    marker.write_bytes(b"keep this existing data")
    record = ProjectRepositoryRecord(
        project_id="project.operator",
        settings_revision=1,
        repository_path=str(tmp_path / "checkout"),
        base_branch="main",
    )
    status, response, _, _ = invoke(
        root,
        "product-repository-save",
        {"repository": encoded(record), "expected_settings_revision": None},
    )
    assert status == 5 and response["error"]["code"] == "UNSAFE_STATE"
    assert marker.read_bytes() == b"keep this existing data"
    assert sorted(path.name for path in root.iterdir()) == ["operator-data.txt"]


def test_product_profile_stage_and_read_remain_disabled_without_creating_profile_home(
    tmp_path: Path,
) -> None:
    root = tmp_path / "product-root"
    profiles_root = tmp_path / "profiles-not-created"
    status, _, _, _ = invoke(root, "product-runtime-provision")
    assert status == 0
    profile_record = staged_profile(profiles_root)
    request = {"profile": encoded(profile_record), "expected_settings_revision": None}

    status, response, _, _ = invoke(root, "product-profile-stage", request)
    assert status == 0 and response["data"] == {"result": "created"}
    status, response, _, _ = invoke(root, "product-profile-read", {"profile_id": "profile.staged"})
    assert status == 0 and response["data"] == encoded(profile_record)
    status, response, _, _ = invoke(root, "product-profile-stage", request)
    assert status == 0 and response["data"] == {"result": "unchanged"}

    catalog = SQLiteProductCatalog(root / "product-catalog.sqlite", existing_only=True)
    assert catalog.get_profile("profile.staged") == profile_record
    assert catalog.list_roles() == ()
    assert catalog.list_agents() == ()
    assert not profiles_root.exists()
    assert not (root / "profiles").exists()
    assert not (root / "product-runtime.json").exists()

    stale = profile_record.model_copy(update={"settings_revision": 2})
    status, response, _, _ = invoke(
        root,
        "product-profile-stage",
        {"profile": encoded(stale), "expected_settings_revision": None},
    )
    assert status == 4 and response["error"]["code"] == "CONFIGURATION_CONFLICT"
    assert catalog.get_profile("profile.staged") == profile_record


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("enabled", True),
        ("allow_credit_use", True),
        ("credential_ref", {"namespace": "vault", "key": "profile-secret"}),
        ("account_id_sha256", "a" * 64),
    ),
)
def test_product_profile_stage_refuses_credential_or_enablement_fields_without_write(
    tmp_path: Path, field: str, value: Any
) -> None:
    root = tmp_path / "product-root"
    profiles_root = tmp_path / "profiles-not-created"
    status, _, _, _ = invoke(root, "product-runtime-provision")
    assert status == 0
    profile_record = encoded(staged_profile(profiles_root))
    if field == "credential_ref":
        profile_record["profile"][field] = value
    else:
        profile_record[field] = value

    status, response, _, _ = invoke(
        root,
        "product-profile-stage",
        {"profile": profile_record, "expected_settings_revision": None},
    )
    assert status == 2 and response["error"]["code"] == "INVALID_REQUEST"
    catalog = SQLiteProductCatalog(root / "product-catalog.sqlite", existing_only=True)
    assert catalog.get_profile("profile.staged") is None
    assert not profiles_root.exists()


def test_product_profile_read_refuses_a_catalog_record_with_credential_reference(
    tmp_path: Path,
) -> None:
    root = tmp_path / "product-root"
    profiles_root = tmp_path / "profiles-not-created"
    status, _, _, _ = invoke(root, "product-runtime-provision")
    assert status == 0
    catalog = SQLiteProductCatalog(root / "product-catalog.sqlite", existing_only=True)
    active_profile = staged_profile(
        profiles_root,
        profile=AccountProfile(
            profile_id="profile.staged",
            revision=1,
            name="Staged profile",
            provider_id="provider.codex",
            credential_ref=SecretReference(namespace="vault", key="profile-secret"),
        ),
    )
    catalog.put_profile(active_profile, None)

    status, response, _, _ = invoke(root, "product-profile-read", {"profile_id": "profile.staged"})
    assert status == 2 and response["error"]["code"] == "INVALID_REQUEST"
    assert not profiles_root.exists()


def test_product_preparation_status_reports_incomplete_without_secret_or_state_changes(
    tmp_path: Path,
) -> None:
    root = tmp_path / "product-root"
    profiles_root = tmp_path / "profile-home-not-created"
    status, _, _, _ = invoke(root, "product-runtime-provision")
    assert status == 0

    staged_project = project()
    status, _, _, _ = invoke(
        root,
        "project-save",
        {"project": encoded(staged_project), "expected_previous_revision": None},
    )
    assert status == 0
    repository = ProjectRepositoryRecord(
        project_id=staged_project.project_id,
        settings_revision=1,
        repository_path=str(tmp_path / "checkout-not-inspected"),
        base_branch="main",
    )
    status, _, _, _ = invoke(
        root,
        "product-repository-save",
        {"repository": encoded(repository), "expected_settings_revision": None},
    )
    assert status == 0

    catalog = SQLiteProductCatalog(root / "product-catalog.sqlite", existing_only=True)
    profile_record = staged_profile(
        profiles_root,
        profile=AccountProfile(
            profile_id="profile.staged",
            revision=1,
            name="Staged profile",
            provider_id="provider.codex",
            credential_ref=SecretReference(
                namespace="private-namespace-sentinel", key="private-key-sentinel"
            ),
        ),
        account_id_sha256="b" * 64,
    )
    catalog.put_profile(profile_record, None)
    role = RoleDefinition(role_id="role.status", revision=1, name="Status role")
    catalog.put_role(CatalogRole(role=role, status="PRODUCT"), None)
    agent = AgentDefinition(
        agent_id="agent.status",
        revision=1,
        name="Status agent",
        role_id=role.role_id,
        role_revision=role.revision,
        provider_id=profile_record.profile.provider_id,
        profile_id=profile_record.profile.profile_id,
    )
    catalog.put_agent(CatalogAgent(agent=agent, status="PRODUCT"), None)
    enabled_project = staged_project.model_copy(
        update={
            "config_revision": 2,
            "enabled_role_ids": (role.role_id,),
            "enabled_agent_ids": (agent.agent_id,),
        }
    )
    status, _, _, _ = invoke(
        root,
        "project-save",
        {"project": encoded(enabled_project), "expected_previous_revision": 1},
    )
    assert status == 0
    database_bytes = {path.name: path.read_bytes() for path in root.glob("*.sqlite")}

    status, response, stdout, _ = invoke(
        root,
        "product-preparation-status",
        {"project_id": staged_project.project_id, "profile_ids": ["profile.staged"]},
    )
    assert status == 0
    data = response["data"]
    assert data["preparation_state"] == "INCOMPLETE"
    assert data["startup_readiness"] == "NOT_ASSESSED"
    assert data["project"]["present"] is True
    assert data["project"]["revision"] == 2
    assert data["repository_settings_present"] is True
    assert data["roles"] == [
        {
            "role_id": "role.status",
            "present": True,
            "revision": 1,
            "status": "PRODUCT",
            "approved": False,
            "approval_event_count": 0,
        }
    ]
    assert data["agents"] == [
        {
            "agent_id": "agent.status",
            "present": True,
            "revision": 1,
            "status": "PRODUCT",
            "role_id": "role.status",
            "role_revision": 1,
            "role_status": "PRODUCT",
            "role_approved": False,
            "profile_id": "profile.staged",
        }
    ]
    assert data["profiles"] == [
        {
            "profile_id": "profile.staged",
            "present": True,
            "settings_revision": 1,
            "enabled": False,
            "allow_credit_use": False,
            "credential_reference_present": True,
            "account_identity_hash_present": True,
        }
    ]
    assert data["manifest"]["state"] == "MISSING"
    assert data["snapshot_discovery"] == "NOT_CHECKED"
    assert "role_not_approved:role.status" in data["issues"]
    assert "agent_role_not_approved:agent.status" in data["issues"]
    assert "manifest_missing" in data["issues"]
    assert b"private-namespace-sentinel" not in stdout
    assert b"private-key-sentinel" not in stdout
    assert (b"b" * 64) not in stdout
    assert str(profiles_root).encode() not in stdout
    assert b"operator instructions" not in stdout
    assert not profiles_root.exists()
    assert {path.name: path.read_bytes() for path in root.glob("*.sqlite")} == database_bytes


def test_product_preparation_status_does_not_recreate_configuration_store_missing_after_preflight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "product-root"
    status, _, _, _ = invoke(root, "product-runtime-provision")
    assert status == 0
    service = product_catalog_service.ProductRepositoryService(root, "runtime.operator")
    configuration_path = root / "configuration.sqlite"
    original_store = SQLiteConfigurationStore

    def remove_after_preflight(path: Path, **options: Any) -> Any:
        assert path == configuration_path
        path.unlink()
        return original_store(path, **options)

    monkeypatch.setattr(
        product_catalog_service,
        "SQLiteConfigurationStore",
        remove_after_preflight,
    )
    with pytest.raises(UnsupportedStorageFormat):
        service.preparation_status("project.operator")
    assert not configuration_path.exists()


def test_product_manifest_operator_creates_once_reads_and_refuses_overwrite(
    tmp_path: Path,
) -> None:
    root = tmp_path / "product-root"
    status, _, _, _ = invoke(root, "product-runtime-provision")
    assert status == 0
    manifest = seed_synthetic_approved_manifest_binding(root)
    catalog = SQLiteProductCatalog(root / "product-catalog.sqlite", existing_only=True)
    role_before = catalog.get_role("role.manifest", 1)
    assert role_before is not None and role_before.approval is not None
    database_bytes = {path.name: path.read_bytes() for path in root.glob("*.sqlite")}
    manifest_path = root / "product-runtime.json"
    manifest_bytes = json.dumps(
        manifest.model_dump(mode="json"),
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
        allow_nan=False,
    ).encode("ascii")

    invalid = ProductRuntimeManifest.model_validate(
        {
            "format": "agent-harness-product-runtime-v1",
            "runtime_id": "runtime.operator",
            "projects": [{"project_id": "project.manifest", "role_id": "role.other"}],
        }
    )
    status, response, _, _ = invoke(root, "product-manifest-save", {"manifest": encoded(invalid)})
    assert status == 2 and response["error"]["code"] == "INVALID_REQUEST"
    assert not manifest_path.exists()

    status, response, _, _ = invoke(root, "product-manifest-save", {"manifest": encoded(manifest)})
    assert status == 0 and response["data"] == {"result": "created"}
    assert manifest_path.read_bytes() == manifest_bytes
    assert stat.S_IMODE(manifest_path.stat().st_mode) == 0o600
    assert manifest_path.stat().st_nlink == 1

    status, response, _, _ = invoke(root, "product-manifest-read")
    assert status == 0 and response["data"] == manifest.model_dump(mode="json")
    status, response, _, _ = invoke(root, "product-manifest-save", {"manifest": encoded(manifest)})
    assert status == 0 and response["data"] == {"result": "unchanged"}

    different = ProductRuntimeManifest.model_validate(
        {
            "format": "agent-harness-product-runtime-v1",
            "runtime_id": "runtime.operator",
            "projects": [{"project_id": "project.manifest", "role_id": "role.other"}],
        }
    )
    status, response, _, _ = invoke(root, "product-manifest-save", {"manifest": encoded(different)})
    assert status == 4 and response["error"]["code"] == "CONFIGURATION_CONFLICT"
    assert manifest_path.read_bytes() == manifest_bytes
    assert catalog.get_role("role.manifest", 1) == role_before
    assert {path.name: path.read_bytes() for path in root.glob("*.sqlite")} == database_bytes


def test_product_manifest_operator_does_not_replace_a_concurrent_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "product-root"
    status, _, _, _ = invoke(root, "product-runtime-provision")
    assert status == 0
    manifest = seed_synthetic_approved_manifest_binding(root)
    service = product_catalog_service.ProductRepositoryService(root, "runtime.operator")
    manifest_path = root / "product-runtime.json"
    occupant = b"preserve concurrent manifest bytes"
    original_rename = product_catalog_service._rename_file_noreplace

    def publish_after_competitor(directory_fd: int, source: str, target: str) -> None:
        descriptor = os.open(
            target,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | os.O_NOFOLLOW,
            0o600,
            dir_fd=directory_fd,
        )
        try:
            os.write(descriptor, occupant)
        finally:
            os.close(descriptor)
        original_rename(directory_fd, source, target)

    monkeypatch.setattr(product_catalog_service, "_rename_file_noreplace", publish_after_competitor)
    with pytest.raises(product_catalog_service.ProductRepositoryServicePathError):
        service.save_manifest(manifest)
    assert manifest_path.read_bytes() == occupant
    assert not list(root.glob(".product-runtime-*.tmp"))


def test_product_snapshot_operator_builds_retries_and_reads_verified_provenance(
    tmp_path: Path,
) -> None:
    root = tmp_path / "product-root"
    profiles_root = tmp_path / "profile-home-not-created"
    status, _, _, _ = invoke(root, "product-runtime-provision")
    assert status == 0
    original_project, original_profile, original_role, original_agent = (
        seed_synthetic_product_snapshot_catalog(root, profiles_root)
    )
    catalog = SQLiteProductCatalog(root / "product-catalog.sqlite", existing_only=True)
    stored_role_before_build = catalog.get_role(
        original_role.role.role_id, original_role.role.revision
    )
    assert stored_role_before_build is not None and stored_role_before_build.approval is not None
    request = {
        "project_id": original_project.project_id,
        "agent_ids": [original_agent.agent.agent_id],
        "global_instructions": {
            "bundle_id": "global.snapshot",
            "revision": 1,
            "text": "Synthetic global instructions",
        },
        "snapshot_id": "snapshot.product",
        "created_at": "2026-10-25T08:00:00Z",
    }

    status, response, _, _ = invoke(root, "product-snapshot-build", request)
    assert status == 0
    data = response["data"]
    assert data["saved"] == {
        "provenance": "created",
        "project": "created",
        "snapshot": "created",
    }
    built_snapshot = ConfigurationSnapshot.model_validate(data["snapshot"])
    assert built_snapshot.project.config_revision == 2
    assert built_snapshot.project.enabled_role_ids == (original_role.role.role_id,)
    assert built_snapshot.project.enabled_agent_ids == (original_agent.agent.agent_id,)
    assert data["provenance"]["snapshot_sha256"]
    status, retry, _, _ = invoke(root, "product-snapshot-build", request)
    assert status == 0
    assert retry["data"]["saved"] == {
        "provenance": "unchanged",
        "project": "unchanged",
        "snapshot": "unchanged",
    }
    status, readback, _, _ = invoke(
        root,
        "product-snapshot-read",
        {"project_id": original_project.project_id, "snapshot_id": "snapshot.product"},
    )
    assert status == 0
    assert readback["data"] == {
        "snapshot": data["snapshot"],
        "provenance": data["provenance"],
    }

    configuration = SQLiteConfigurationStore(root / "configuration.sqlite", existing_only=True)
    assert configuration.get_latest_project(original_project.project_id) == built_snapshot.project
    assert catalog.get_profile(original_profile.profile.profile_id) == original_profile
    assert catalog.get_role(original_role.role.role_id, original_role.role.revision) == (
        stored_role_before_build
    )
    assert catalog.get_agent(original_agent.agent.agent_id) == original_agent
    assert not profiles_root.exists()
    assert not (root / "profiles").exists()
    assert not (root / "product-runtime.json").exists()


def test_product_snapshot_operator_refuses_disabled_profile_without_writes(
    tmp_path: Path,
) -> None:
    root = tmp_path / "product-root"
    profiles_root = tmp_path / "profile-home-not-created"
    status, _, _, _ = invoke(root, "product-runtime-provision")
    assert status == 0
    project_definition, profile_record, role, agent = seed_synthetic_product_snapshot_catalog(
        root, profiles_root, profile_enabled=False
    )
    configuration_bytes = (root / "configuration.sqlite").read_bytes()
    catalog_bytes = (root / "product-catalog.sqlite").read_bytes()

    status, response, _, _ = invoke(
        root,
        "product-snapshot-build",
        {
            "project_id": project_definition.project_id,
            "agent_ids": [agent.agent.agent_id],
            "global_instructions": {
                "bundle_id": "global.snapshot",
                "revision": 1,
                "text": "Synthetic global instructions",
            },
            "snapshot_id": "snapshot.disabled",
            "created_at": "2026-10-25T08:00:00Z",
        },
    )
    assert status == 4 and response["error"]["code"] == "CONFIGURATION_CONFLICT"
    assert response["status"] == "ERROR"
    assert response["data"] == {"refusal": "PROFILE_NOT_ENABLED"}
    assert (root / "configuration.sqlite").read_bytes() == configuration_bytes
    assert (root / "product-catalog.sqlite").read_bytes() == catalog_bytes
    configuration = SQLiteConfigurationStore(root / "configuration.sqlite", existing_only=True)
    catalog = SQLiteProductCatalog(root / "product-catalog.sqlite", existing_only=True)
    assert configuration.get_latest_project(project_definition.project_id) == project_definition
    assert configuration.get_snapshot(project_definition.project_id, "snapshot.disabled") is None
    assert catalog.get_profile(profile_record.profile.profile_id) == profile_record
    assert catalog.get_role(role.role.role_id, role.role.revision) is not None
    assert catalog.get_agent(agent.agent.agent_id) == agent
    assert catalog.get_provenance(project_definition.project_id, "snapshot.disabled") is None
    assert not profiles_root.exists()


def test_product_snapshot_read_refuses_snapshot_without_provenance(tmp_path: Path) -> None:
    root = tmp_path / "product-root"
    status, _, _, _ = invoke(root, "product-runtime-provision")
    assert status == 0
    project_definition = project()
    configuration = SQLiteConfigurationStore(root / "configuration.sqlite", existing_only=True)
    configuration.save_project_revision(project_definition, None)
    raw_snapshot = ConfigurationSnapshot(
        snapshot_id="snapshot.unprovenanced",
        created_at=datetime(2026, 10, 25, 8, tzinfo=UTC),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.snapshot", revision=1, text="Synthetic global instructions"
        ),
        project=project_definition,
    )
    configuration.save_snapshot(raw_snapshot)

    status, response, _, _ = invoke(
        root,
        "product-snapshot-read",
        {"project_id": project_definition.project_id, "snapshot_id": raw_snapshot.snapshot_id},
    )
    assert status == 4 and response["error"]["code"] == "CONFIGURATION_CONFLICT"


def test_product_snapshot_policy_requires_explicit_digest_and_never_returns_policy_text(
    tmp_path: Path,
) -> None:
    root = tmp_path / "product-root"
    profiles_root = tmp_path / "profile-home-not-created"
    status, _, _, _ = invoke(root, "product-runtime-provision")
    assert status == 0
    project_definition, profile_record, agent = seed_synthetic_developer_snapshot_catalog(
        root, profiles_root
    )
    policy_one = DeveloperToolPolicy(
        project_id=project_definition.project_id,
        snapshot_id="snapshot.developer.one",
        files=WorkspaceFilePolicy(read_prefixes=("policy-private-sentinel",)),
    )
    policy_two = DeveloperToolPolicy(
        project_id=project_definition.project_id,
        snapshot_id="snapshot.developer.two",
        files=WorkspaceFilePolicy(read_prefixes=("policy-private-sentinel",)),
    )
    provider_config = _provider_runtime_config()
    settings = cast(dict[str, object], provider_config["settings"])
    settings["developer_policies"] = [
        json.loads(policy_one.policy_json),
        json.loads(policy_two.policy_json),
    ]
    _write_provider_runtime_config(root, provider_config)

    base_request: dict[str, object] = {
        "project_id": project_definition.project_id,
        "agent_ids": [agent.agent.agent_id],
        "global_instructions": {
            "bundle_id": "global.developer",
            "revision": 1,
            "text": "Synthetic global instructions",
        },
        "created_at": "2026-10-25T08:00:00Z",
    }
    status, response, stdout, _ = invoke(
        root,
        "product-snapshot-build",
        base_request
        | {
            "snapshot_id": policy_one.snapshot_id,
            "expected_developer_tool_policy_sha256": policy_one.sha256,
        },
    )
    assert status == 0
    snapshot_data = response["data"]["snapshot"]
    assert snapshot_data["developer_tool_policy_sha256"] == policy_one.sha256
    assert policy_one.policy_json.encode("ascii") not in stdout
    assert b"policy-private-sentinel" not in stdout

    status, without_opt_in, _, _ = invoke(
        root,
        "product-snapshot-build",
        base_request | {"snapshot_id": policy_two.snapshot_id},
    )
    assert status == 0
    assert "developer_tool_policy_sha256" not in without_opt_in["data"]["snapshot"]

    catalog = SQLiteProductCatalog(root / "product-catalog.sqlite", existing_only=True)
    assert catalog.get_profile(profile_record.profile.profile_id) == profile_record
    assert not profiles_root.exists()
    assert not (root / "auth.json").exists()


def test_product_snapshot_policy_digest_mismatch_refuses_before_writes(tmp_path: Path) -> None:
    root = tmp_path / "product-root"
    profiles_root = tmp_path / "profile-home-not-created"
    status, _, _, _ = invoke(root, "product-runtime-provision")
    assert status == 0
    project_definition, profile_record, agent = seed_synthetic_developer_snapshot_catalog(
        root, profiles_root
    )
    policy = DeveloperToolPolicy(
        project_id=project_definition.project_id,
        snapshot_id="snapshot.developer.mismatch",
        files=WorkspaceFilePolicy(read_prefixes=("src",)),
    )
    provider_config = _provider_runtime_config()
    cast(dict[str, object], provider_config["settings"])["developer_policies"] = [
        json.loads(policy.policy_json)
    ]
    _write_provider_runtime_config(root, provider_config)
    configuration_path = root / "configuration.sqlite"
    catalog_path = root / "product-catalog.sqlite"
    configuration_before = configuration_path.read_bytes()
    catalog_before = catalog_path.read_bytes()

    status, response, _, _ = invoke(
        root,
        "product-snapshot-build",
        {
            "project_id": project_definition.project_id,
            "agent_ids": [agent.agent.agent_id],
            "global_instructions": {
                "bundle_id": "global.developer",
                "revision": 1,
                "text": "Synthetic global instructions",
            },
            "snapshot_id": policy.snapshot_id,
            "created_at": "2026-10-25T08:00:00Z",
            "expected_developer_tool_policy_sha256": "f" * 64,
        },
    )
    assert status == 4 and response["error"]["code"] == "CONFIGURATION_CONFLICT"
    assert configuration_path.read_bytes() == configuration_before
    assert catalog_path.read_bytes() == catalog_before
    status, response, _, _ = invoke(
        root,
        "product-snapshot-build",
        {
            "project_id": project_definition.project_id,
            "agent_ids": [agent.agent.agent_id],
            "global_instructions": {
                "bundle_id": "global.developer",
                "revision": 1,
                "text": "Synthetic global instructions",
            },
            "snapshot_id": "snapshot.developer.other",
            "created_at": "2026-10-25T08:00:00Z",
            "expected_developer_tool_policy_sha256": policy.sha256,
        },
    )
    assert status == 4 and response["error"]["code"] == "CONFIGURATION_CONFLICT"
    assert configuration_path.read_bytes() == configuration_before
    assert catalog_path.read_bytes() == catalog_before
    configuration = SQLiteConfigurationStore(configuration_path, existing_only=True)
    catalog = SQLiteProductCatalog(catalog_path, existing_only=True)
    assert configuration.get_latest_project(project_definition.project_id) == project_definition
    assert configuration.get_snapshot(project_definition.project_id, policy.snapshot_id) is None
    assert (
        configuration.get_snapshot(project_definition.project_id, "snapshot.developer.other")
        is None
    )
    assert catalog.get_profile(profile_record.profile.profile_id) == profile_record
    assert catalog.get_provenance(project_definition.project_id, policy.snapshot_id) is None
    assert catalog.get_provenance(project_definition.project_id, "snapshot.developer.other") is None
    assert not profiles_root.exists()


def test_malformed_developer_policy_digest_refuses_before_opening_root(tmp_path: Path) -> None:
    root = tmp_path / "product-root-not-created"
    status, response, _, _ = invoke(
        root,
        "product-snapshot-build",
        {
            "project_id": "project.developer",
            "agent_ids": ["agent.developer"],
            "global_instructions": {
                "bundle_id": "global.developer",
                "revision": 1,
                "text": "Synthetic global instructions",
            },
            "snapshot_id": "snapshot.developer.invalid",
            "created_at": "2026-10-25T08:00:00Z",
            "expected_developer_tool_policy_sha256": "not-a-sha256",
        },
    )
    assert status == 2 and response["error"]["code"] == "INVALID_REQUEST"
    assert not root.exists()


def test_product_infrastructure_provision_discards_unpublished_partial_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "product-root"
    initialize = product_provisioning._initialize_empty_root

    def initialize_then_fail(paths: Any, runtime_id: str) -> None:
        initialize(paths, runtime_id)
        raise RuntimeError("injected provisioning interruption")

    monkeypatch.setattr(product_provisioning, "_initialize_empty_root", initialize_then_fail)
    with pytest.raises(product_provisioning.ProductRuntimeProvisionError):
        product_provisioning.provision_product_runtime_infrastructure(root, "runtime.operator")

    assert not root.exists()
    assert not list(tmp_path.glob(".product-runtime-provision-*"))


def test_product_infrastructure_provision_does_not_replace_target_created_before_publish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "product-root"
    publish = product_provisioning._rename_directory_noreplace

    def create_target_then_publish(source: Path, target: Path) -> None:
        target.mkdir(mode=0o700)
        marker = target / "operator-data.txt"
        marker.write_bytes(b"existing user data")
        publish(source, target)

    monkeypatch.setattr(
        product_provisioning, "_rename_directory_noreplace", create_target_then_publish
    )
    with pytest.raises(product_provisioning.ProductRuntimeProvisionTargetExists):
        product_provisioning.provision_product_runtime_infrastructure(root, "runtime.operator")

    assert (root / "operator-data.txt").read_bytes() == b"existing user data"
    assert not list(tmp_path.glob(".product-runtime-provision-*"))


def test_cli_errors_safe_input_paths_import_and_help_are_inert(tmp_path: Path) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    source = tmp_path / "request.json"
    source.write_text('{"project_id":"project.absent"}', encoding="utf-8")
    symlink = tmp_path / "request-link.json"
    symlink.symlink_to(source)
    status, response, _, _ = invoke(root, "project-latest", input_path=str(symlink))
    assert status == 5 and response["error"]["code"] == "INPUT_IO"

    fifo = tmp_path / "request.fifo"
    os.mkfifo(fifo)
    status, response, _, _ = invoke(root, "project-latest", input_path=str(fifo))
    assert status == 5 and response["error"]["code"] == "INPUT_IO"

    status, response, stdout, _ = invoke(root, "runtime-inspect", extra=("--input", "-"))
    assert status == 2 and response["error"]["code"] == "INVALID_REQUEST"
    assert "--input" not in stdout.decode("ascii")
    for args in (
        [sys.executable, "-I", "-c", "import agent_harness.control_plane.operator"],
        [sys.executable, "-I", "-m", "agent_harness.control_plane.operator", "--help"],
    ):
        result = subprocess.run(args, capture_output=True, check=False)
        assert result.returncode == 0
    assert list(root.iterdir()) == []


def test_input_transport_limits_binding_and_command_outcomes(tmp_path: Path) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    source = tmp_path / "request.json"
    source.write_bytes(b"{} " + b" " * 1_048_576)
    status, response, _, _ = invoke(root, "project-latest", input_path=str(source))
    assert status == 5 and response["error"]["code"] == "INPUT_IO"

    status, response, _, _ = invoke(
        root,
        "project-latest",
        input_path=str(source),
        extra=("--input", str(source)),
    )
    assert status == 2 and response["error"]["code"] == "INVALID_REQUEST"
    status, response, _, _ = invoke(
        root,
        "runtime-start",
        {"command": encoded(command("command.operator.wrong", "STOP", 1))},
    )
    assert status == 2 and response["error"]["code"] == "INVALID_REQUEST"
    assert not (root / "runtime-control.sqlite").exists()

    expired = command("command.operator.pending", "START", 0)
    expired = expired.model_copy(
        update={
            "requested_at": datetime.now(UTC) - timedelta(seconds=60),
            "deadline": datetime.now(UTC) - timedelta(seconds=30),
        }
    )
    status, response, _, _ = invoke(root, "runtime-start", {"command": encoded(expired)})
    assert status == 7 and response["status"] == "COMMAND_FAILED"
    assert response["data"]["command"]["outcome"] == "REJECTED"
    assert "reason" not in json.dumps(response) and "owner_token" not in json.dumps(response)

    rejected = command("command.operator.rejected", "START", 1)
    status, response, _, _ = invoke(root, "runtime-start", {"command": encoded(rejected)})
    assert status == 7 and response["status"] == "COMMAND_FAILED"
    assert response["data"]["command"]["outcome"] == "REJECTED"
    assert "reason" not in json.dumps(response) and "owner_token" not in json.dumps(response)


def test_stdin_and_transport_failure_boundaries(tmp_path: Path) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    raw = json.dumps({"project_id": "project.absent"}).encode("utf-8")
    status, response, _, _ = invoke(root, "project-latest", stdin=raw, extra=("--input", "-"))
    assert status == 3 and response["status"] == "NOT_FOUND"

    source = tmp_path / "request.json"
    request = {"project": encoded(project()), "expected_previous_revision": None}
    source.write_text(json.dumps(request), encoding="utf-8")
    argv = [
        sys.executable,
        "-I",
        "-m",
        "agent_harness.control_plane.operator",
        "--state-root",
        str(root),
        "--runtime-id",
        "runtime.operator",
        "project-save",
        "--input",
        str(source),
    ]
    child = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert child.stdout is not None
    child.stdout.close()
    _, stderr = child.communicate(timeout=10)
    assert child.returncode == 5 and stderr == b""
    status, response, _, _ = invoke(root, "project-save", request)
    assert status == 0 and response["data"] == {"result": "unchanged"}


def test_configuration_and_control_stores_remain_independent(tmp_path: Path) -> None:
    foreign_config_root = tmp_path / "foreign-config"
    foreign_config_root.mkdir(mode=0o700)
    with sqlite3.connect(foreign_config_root / "configuration.sqlite") as connection:
        connection.execute("CREATE TABLE foreign_data (value TEXT)")
    status, response, _, _ = invoke(foreign_config_root, "runtime-inspect")
    assert status == 0 and response["data"]["storage_revision"] == 0

    foreign_runtime_root = tmp_path / "foreign-runtime"
    foreign_runtime_root.mkdir(mode=0o700)
    with sqlite3.connect(foreign_runtime_root / "runtime-control.sqlite") as connection:
        connection.execute("CREATE TABLE foreign_data (value TEXT)")
    status, response, _, _ = invoke(
        foreign_runtime_root,
        "project-save",
        {"project": encoded(project()), "expected_previous_revision": None},
    )
    assert status == 0 and response["data"] == {"result": "created"}

    busy_config_root = tmp_path / "busy-config"
    busy_config_root.mkdir(mode=0o700)
    status, _, _, _ = invoke(
        busy_config_root,
        "project-save",
        {"project": encoded(project()), "expected_previous_revision": None},
    )
    assert status == 0
    config_connection = sqlite3.connect(busy_config_root / "configuration.sqlite")
    config_connection.execute("BEGIN EXCLUSIVE")
    try:
        status, response, _, _ = invoke(busy_config_root, "runtime-inspect")
        assert status == 0 and response["data"]["storage_revision"] == 0
        next_project = project().model_copy(update={"config_revision": 2})
        status, response, _, _ = invoke(
            busy_config_root,
            "project-save",
            {"project": encoded(next_project), "expected_previous_revision": 1},
        )
        assert status == 5 and response["error"]["code"] == "STORAGE_UNAVAILABLE"
    finally:
        config_connection.rollback()
        config_connection.close()

    busy_runtime_root = tmp_path / "busy-runtime"
    busy_runtime_root.mkdir(mode=0o700)
    status, _, _, _ = invoke(busy_runtime_root, "runtime-inspect")
    assert status == 0
    runtime_connection = sqlite3.connect(busy_runtime_root / "runtime-control.sqlite")
    runtime_connection.execute("BEGIN EXCLUSIVE")
    try:
        status, response, _, _ = invoke(
            busy_runtime_root,
            "project-save",
            {"project": encoded(project()), "expected_previous_revision": None},
        )
        assert status == 0 and response["data"] == {"result": "created"}
    finally:
        runtime_connection.rollback()
        runtime_connection.close()


def test_input_descriptor_errors_are_input_io_and_close_descriptors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "request.json"
    source.write_text("{}", encoding="utf-8")
    captured: list[int] = []
    real_fstat = os.fstat

    def broken_fstat(descriptor: int) -> os.stat_result:
        captured.append(descriptor)
        raise OSError("private diagnostic")

    monkeypatch.setattr(os, "fstat", broken_fstat)
    with pytest.raises(operator._InputError) as caught:
        operator._read_input(str(source))
    assert caught.value.code == "INPUT_IO"
    monkeypatch.setattr(os, "fstat", real_fstat)
    assert len(captured) == 1
    with pytest.raises(OSError):
        os.fstat(captured[0])


def test_output_limit_is_a_complete_error_envelope(monkeypatch: pytest.MonkeyPatch) -> None:
    class Capture:
        def __init__(self) -> None:
            self.value = b""

        def write(self, value: bytes) -> int:
            self.value += value
            return len(value)

        def flush(self) -> None:
            return None

    class Stdout:
        def __init__(self) -> None:
            self.buffer = Capture()

    stdout = Stdout()
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(operator, "_MAX_OUTPUT", 200)
    exit_code = operator._write(
        operator._envelope("project-read", "OK", {"value": "x" * 500}, None)
    )
    assert exit_code == 5
    response = json.loads(stdout.buffer.value)
    assert response["status"] == "ERROR" and response["error"]["code"] == "OUTPUT_LIMIT"
    assert response["data"] is None and stdout.buffer.value.endswith(b"\n")


def test_runtime_projection_preserves_pending_unknown_z_and_omits_secrets() -> None:
    now = datetime.now(UTC)
    command_value = command("command.operator.projection", "START", 0)
    pending = RuntimeCommandRecord(command=command_value, outcome="PENDING")
    unknown = RuntimeCommandRecord(
        command=command_value,
        outcome="UNKNOWN",
        acknowledged_at=now + timedelta(seconds=1),
        reason="caller-provided sensitive detail",
    )
    process = LocalProcessIdentity(
        boot_id="00000000-0000-0000-0000-000000000001", pid=12345, start_time_ticks=9
    )
    owner = RuntimeOwnerRecord(
        identity=RuntimeOwnerIdentity(
            runtime_id="runtime.operator",
            generation=1,
            owner_token="a" * 64,
        ),
        process=process,
        state="RECOVERY_REQUIRED",
        created_at=now,
        updated_at=now,
        reason="caller-provided recovery detail",
    )
    observation = ProcessObservation(
        requested_identity=process,
        observed_at=now,
        status="MATCH",
        observed_identity=process,
        process_state="Z",
    )
    inspect = EmptyOwnerInspection(
        observed_at=now,
        head=RuntimeControlHead(
            runtime_id="runtime.operator",
            revision=4,
            last_generation=1,
            owner=owner,
            start_command=pending,
            stop_command=unknown,
            recovery_only=True,
        ),
        process=observation,
        lock_status="UNKNOWN",
    )
    projected = operator._inspection(inspect)
    assert projected["start_command"]["outcome"] == "PENDING"
    assert projected["stop_command"]["outcome"] == "UNKNOWN"
    assert projected["owner"]["state"] == "RECOVERY_REQUIRED"
    assert projected["process"]["process_state"] == "Z"
    assert projected["process"]["status"] == "MATCH"
    assert projected["lock_status"] == "UNKNOWN"
    assert "diagnostic" not in json.dumps(projected)
    assert "reason" not in json.dumps(projected)
    assert "owner_token" not in json.dumps(projected)
    unknown_process = ProcessObservation(
        requested_identity=process,
        observed_at=now,
        status="UNKNOWN",
        diagnostic="private process diagnostic",
    )
    with_unknown_process = EmptyOwnerInspection(
        observed_at=now,
        head=inspect.head,
        process=unknown_process,
        lock_status="UNKNOWN",
    )
    unknown_projected = operator._inspection(with_unknown_process)
    assert unknown_projected["process"]["status"] == "UNKNOWN"
    assert "private process diagnostic" not in json.dumps(unknown_projected)


@pytest.mark.parametrize(
    ("outcome", "exit_code", "status"),
    [("PENDING", 6, "UNRESOLVED"), ("UNKNOWN", 6, "UNRESOLVED"), ("FAILED", 7, "COMMAND_FAILED")],
)
def test_command_outcome_exit_categories_through_main(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    outcome: str,
    exit_code: int,
    status: str,
) -> None:
    now = datetime.now(UTC)
    request_command = command("command.operator.result", "START", 0)
    record_fields: dict[str, Any] = {"command": request_command, "outcome": outcome}
    if outcome != "PENDING":
        record_fields.update(
            acknowledged_at=max(now, request_command.requested_at) + timedelta(seconds=1),
            reason="private retained reason",
        )
    record = RuntimeCommandRecord.model_validate(record_fields)
    inspection = EmptyOwnerInspection(
        observed_at=now,
        head=RuntimeControlHead(runtime_id="runtime.operator", revision=0, last_generation=0),
        process=None,
        lock_status="AVAILABLE",
    )
    command_result = EmptyOwnerCommandResult(
        command=record,
        registration_receipt=None,
        inspection=inspection,
        wait_status="RESOLVED",
        spawned_candidate=False,
    )

    class FakeService:
        def runtime_start(self, command_value: RuntimeCommand) -> EmptyOwnerCommandResult:
            assert command_value == request_command
            return command_result

    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    source = tmp_path / "request.json"
    source.write_text(json.dumps({"command": encoded(request_command)}), encoding="utf-8")
    output = type("Output", (), {"buffer": type("Buffer", (), {"value": b""})()})()

    def write(value: bytes) -> int:
        output.buffer.value += value
        return len(value)

    output.buffer.write = write
    output.buffer.flush = lambda: None
    monkeypatch.setattr(
        operator, "LocalControlService", lambda state_root, runtime_id: FakeService()
    )
    monkeypatch.setattr(sys, "stdout", output)
    actual_exit = operator.main(
        [
            "--state-root",
            str(root),
            "--runtime-id",
            "runtime.operator",
            "runtime-start",
            "--input",
            str(source),
        ]
    )
    envelope = json.loads(output.buffer.value)
    assert actual_exit == exit_code
    assert envelope["status"] == status
    assert envelope["data"]["command"]["outcome"] == outcome
    assert "private retained reason" not in output.buffer.value.decode("ascii")


@pytest.mark.parametrize("live", [False, True])
def test_product_owner_start_selects_fake_by_default_and_live_only_explicitly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], live: bool
) -> None:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    request_path = tmp_path / "request.json"
    request_path.write_text(
        json.dumps({"command": encoded(command("command.operator.product", "START", 0))}),
        encoding="utf-8",
    )
    constructions: list[object | None] = []

    class FakeController:
        def __init__(
            self, state_root: Path, runtime_id: str, *, _offline_composition: object | None
        ) -> None:
            assert state_root == root
            assert runtime_id == "runtime.operator"
            constructions.append(_offline_composition)

    monkeypatch.setattr(operator, "ProductRuntimeProcessController", FakeController)
    monkeypatch.setattr(
        operator,
        "_product_data_for",
        lambda operation, controller, model: ("OK", {"operation": operation}, 0),
    )
    argv = [
        "--state-root",
        str(root),
        "--runtime-id",
        "runtime.operator",
        "product-runtime-start",
        "--input",
        str(request_path),
    ]
    if live:
        argv.append("--live-codex")

    assert operator.main(argv) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "OK"
    assert len(constructions) == 1
    if live:
        from agent_harness.runtime.product_live_composition import ProductLiveCodexComposition

        assert type(constructions[0]) is ProductLiveCodexComposition
    else:
        assert constructions[0] is None


def test_product_operator_starts_and_stops_fixed_fake_owner_without_tasks(
    tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    root = _valid_product_root(tmp_path)
    LocalOwnerLock(root).acquire().close()
    request.addfinalizer(lambda: stop_product_owner(root))

    start = {
        "command": encoded(
            command(
                "command.operator.product.start",
                "START",
                0,
                runtime_id=PRODUCT_RUNTIME,
            )
        )
    }
    status, started, _, _ = invoke(root, "product-runtime-start", start, runtime_id=PRODUCT_RUNTIME)
    assert status == 0
    assert started["status"] == "OK"
    assert started["data"]["command"]["outcome"] == "SUCCEEDED"
    assert started["data"]["command"]["runtime_state"] == "RUNNING"
    assert started["data"]["inspection"]["owner"]["state"] == "RUNNING"
    assert started["data"]["spawned_candidate"] is True

    resources = ProductRuntimeResourceFactory(root, PRODUCT_RUNTIME).open_existing()
    head = resources.control.get_head()
    assert head.owner is not None and head.owner.execution_basis == "FIXED_FAKE_V1"
    for project_id in ("project.alpha", "project.beta"):
        assert resources.tasks.list_project_tasks(project_id, after=None, page_size=1).items == ()

    stop = {
        "command": encoded(
            command(
                "command.operator.product.stop",
                "STOP",
                1,
                runtime_id=PRODUCT_RUNTIME,
            )
        )
    }
    status, stopped, _, _ = invoke(root, "product-runtime-stop", stop, runtime_id=PRODUCT_RUNTIME)
    assert status == 0
    assert stopped["status"] == "OK"
    assert stopped["data"]["command"]["outcome"] == "SUCCEEDED"
    assert stopped["data"]["command"]["runtime_state"] == "STOPPED"
    assert stopped["data"]["inspection"]["owner"]["state"] == "STOPPED"
    assert stopped["data"]["inspection"]["lock_status"] == "AVAILABLE"
    final_head = resources.control.get_head()
    assert final_head.owner is not None and final_head.owner.execution_basis == "FIXED_FAKE_V1"
    for project_id in ("project.alpha", "project.beta"):
        assert resources.tasks.list_project_tasks(project_id, after=None, page_size=1).items == ()


def test_product_start_child_startup_failure_reports_log_and_diagnostic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _valid_product_root(tmp_path)
    LocalOwnerLock(root).acquire().close()
    command_id = "command.operator.product.bad-binding"
    request_path = tmp_path / "bad-binding-start.json"
    request_path.write_text(
        json.dumps(
            {"command": encoded(command(command_id, "START", 0, runtime_id=PRODUCT_RUNTIME))}
        ),
        encoding="utf-8",
    )
    original_pin = ProductRuntimeCommandService.pin_launch_binding

    def pin_with_wrong_resource_digest(
        self: ProductRuntimeCommandService, *, start_command_id: str | None = None
    ) -> Any:
        binding = original_pin(self, start_command_id=start_command_id)
        if start_command_id is None:
            return binding
        return dataclasses.replace(binding, resource_digest="0" * 64)

    monkeypatch.setattr(
        ProductRuntimeCommandService, "pin_launch_binding", pin_with_wrong_resource_digest
    )

    exit_code = operator.main(
        [
            "--state-root",
            str(root),
            "--runtime-id",
            PRODUCT_RUNTIME,
            "product-runtime-start",
            "--input",
            str(request_path),
        ]
    )
    envelope = json.loads(capsys.readouterr().out)
    data = envelope["data"]
    log_path = root / "child-logs" / f"{command_id}.log"

    assert exit_code == 6
    assert envelope["status"] == "UNRESOLVED"
    assert data["spawned_candidate"] is True
    assert data["child_log_path"] == str(log_path)
    assert data["child_start_exit_code"] == 2
    assert log_path.stat().st_mode & 0o777 == 0o600
    assert (root / "child-logs").stat().st_mode & 0o777 == 0o700
    assert any(
        line.startswith("ProductRuntimeStartupError: ") for line in data["child_diagnostic_tail"]
    )
    assert data["child_diagnostic_tail"][-1] == (
        "Product Runtime child did not reach a verified STOPPED state"
    )


def test_product_inspection_projection_preserves_unknown_head() -> None:
    inspection = ProductRuntimeProcessInspection(
        observed_at=datetime.now(UTC),
        status="UNKNOWN",
        head=None,
        command=None,
        process=None,
        lock_status="UNKNOWN",
    )

    projected = operator._inspection(inspection)

    assert projected["runtime_id"] is None
    assert projected["storage_revision"] is None
    assert projected["owner"] is None
    assert projected["lock_status"] == "UNKNOWN"
