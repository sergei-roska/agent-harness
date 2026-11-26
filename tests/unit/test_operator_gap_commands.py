"""Operator commands that replace the ad-hoc Product root setup helpers (MASTER_PLAN GAP-1..5)."""

from __future__ import annotations

import json
import os
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from codex_credential_support import seed_eligible
from test_local_operator import encoded, invoke, project, staged_profile
from test_product_runtime_resource_factory import _provider_runtime_config

from agent_harness.contracts import AgentDefinition
from agent_harness.core.developer_tools import DeveloperToolPolicy
from agent_harness.core.workspace_files import WorkspaceFilePolicy
from agent_harness.roles.developer import developer_role
from agent_harness.roles.developer_activation import activate_developer
from agent_harness.runtime.product_resources import ProductProviderRuntimeConfigurationLoader
from agent_harness.state.product_catalog import CatalogAgent, ProjectRepositoryRecord
from agent_harness.state.sqlite_product_catalog import SQLiteProductCatalog

_EXECUTABLES = ("codex", "busctl", "systemd-run", "systemctl", "env")


def _settings(base: Path, profiles_root: Path) -> dict[str, Any]:
    """Provider settings whose executables are real owned single-link files under `base`."""
    bin_dir = base / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name in _EXECUTABLES:
        path = bin_dir / name
        if not path.exists():
            path.write_text("#!/bin/sh\n")
            path.chmod(0o755)
    settings = cast(dict[str, Any], _provider_runtime_config()["settings"])
    settings["codex_binary"] = str(bin_dir / "codex")
    settings["busctl_binary"] = str(bin_dir / "busctl")
    settings["profiles_root"] = str(profiles_root)
    scope = settings["scope"]
    scope["systemd_run"] = str(bin_dir / "systemd-run")
    scope["systemctl"] = str(bin_dir / "systemctl")
    scope["env_binary"] = str(bin_dir / "env")
    return settings


def _provision(base: Path) -> Path:
    root = base / "product-root"
    status, _, _, _ = invoke(root, "product-runtime-provision")
    assert status == 0
    return root


def _developer_policy(snapshot_id: str) -> DeveloperToolPolicy:
    return DeveloperToolPolicy(
        project_id="project.developer",
        snapshot_id=snapshot_id,
        files=WorkspaceFilePolicy(read_prefixes=("src",)),
    )


@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_settings_save_refuses_unsafe_env_binary_that_the_loader_accepts(
    tmp_path: Path, kind: str
) -> None:
    base = tmp_path.resolve()
    root = _provision(base)
    settings = _settings(base, base / "profiles")
    link = base / "bin" / "env-alias"
    if kind == "symlink":
        link.symlink_to(base / "bin" / "env")
    else:
        os.link(base / "bin" / "env", link)
    settings["scope"]["env_binary"] = str(link)

    # Base behavior: the loader alone accepts this file, so a hand-written file would launch.
    document = {**_provider_runtime_config(), "settings": settings}
    (root / "product-provider-runtime.json").write_text(json.dumps(document))
    (root / "product-provider-runtime.json").chmod(0o600)
    assert ProductProviderRuntimeConfigurationLoader(root).load().settings is not None
    (root / "product-provider-runtime.json").unlink()

    status, response, _, _ = invoke(root, "product-provider-settings-save", {"settings": settings})
    assert status == 2
    assert response["error"]["code"] == "INVALID_REQUEST"
    assert response["data"] == {"field": "scope.env_binary"}
    assert not (root / "product-provider-runtime.json").exists()


def test_policy_add_appends_once_and_refuses_duplicates_and_stale_digests(
    tmp_path: Path,
) -> None:
    base = tmp_path.resolve()
    root = _provision(base)
    status, saved, _, _ = invoke(
        root, "product-provider-settings-save", {"settings": _settings(base, base / "profiles")}
    )
    assert status == 0 and saved["data"]["result"] == "created"
    assert stat.S_IMODE((root / "product-provider-runtime.json").stat().st_mode) == 0o600
    first_digest = saved["data"]["settings_sha256"]
    status, again, _, _ = invoke(
        root, "product-provider-settings-save", {"settings": _settings(base, base / "profiles")}
    )
    assert status == 0 and again["data"]["result"] == "unchanged"
    status, other, _, _ = invoke(
        root,
        "product-provider-settings-save",
        {"settings": _settings(base, base / "other-profiles")},
    )
    assert status == 4 and other["error"]["code"] == "CONFIGURATION_CONFLICT"

    policy = _developer_policy("snapshot.one")
    request = {
        "policy": json.loads(policy.policy_json),
        "expected_settings_sha256": first_digest,
    }
    status, added, _, _ = invoke(root, "product-provider-policy-add", request)
    assert status == 0
    assert added["data"]["previous_settings_sha256"] == first_digest
    assert added["data"]["developer_policies"] == [
        {"project_id": "project.developer", "snapshot_id": "snapshot.one", "sha256": policy.sha256}
    ]
    observed = ProductProviderRuntimeConfigurationLoader(root).load()
    assert observed.digest == added["data"]["settings_sha256"] != first_digest
    assert observed.settings is not None
    assert [item.sha256 for item in observed.settings.developer_policies] == [policy.sha256]
    stored = (root / "product-provider-runtime.json").read_bytes()

    # Same expected digest is now stale; the right digest still refuses a duplicate pair.
    status, stale, _, _ = invoke(root, "product-provider-policy-add", request)
    assert status == 4 and stale["error"]["code"] == "CONFIGURATION_CONFLICT"
    request["expected_settings_sha256"] = observed.digest
    status, duplicate, _, _ = invoke(root, "product-provider-policy-add", request)
    assert status == 4 and duplicate["error"]["code"] == "CONFIGURATION_CONFLICT"
    assert (root / "product-provider-runtime.json").read_bytes() == stored
    assert not list(root.glob(".product-provider-*.tmp"))


def test_provider_settings_read_reports_current_digests(tmp_path: Path) -> None:
    base = tmp_path.resolve()
    root = _provision(base)
    path = root / "product-provider-runtime.json"
    status, missing, _, _ = invoke(root, "product-provider-settings-read")
    assert status == 3 and missing["status"] == "NOT_FOUND"
    assert not path.exists()

    status, saved, _, _ = invoke(
        root, "product-provider-settings-save", {"settings": _settings(base, base / "profiles")}
    )
    assert status == 0
    status, added, _, _ = invoke(
        root,
        "product-provider-policy-add",
        {
            "policy": json.loads(_developer_policy("snapshot.one").policy_json),
            "expected_settings_sha256": saved["data"]["settings_sha256"],
        },
    )
    assert status == 0

    payload = path.read_bytes()
    status, observed, _, _ = invoke(root, "product-provider-settings-read")
    assert status == 0 and observed["status"] == "OK"
    assert observed["data"] == {
        "result": "read",
        "settings_sha256": added["data"]["settings_sha256"],
        "developer_policies": added["data"]["developer_policies"],
    }
    assert path.read_bytes() == payload


def test_policy_add_refuses_unsafe_executable_in_existing_settings(tmp_path: Path) -> None:
    base = tmp_path.resolve()
    root = _provision(base)
    settings = _settings(base, base / "profiles")
    link = base / "bin" / "env-alias"
    link.symlink_to(base / "bin" / "env")
    settings["scope"]["env_binary"] = str(link)
    document = {**_provider_runtime_config(), "settings": settings}
    path = root / "product-provider-runtime.json"
    payload = json.dumps(document, separators=(",", ":")).encode("ascii")
    path.write_bytes(payload)
    path.chmod(0o600)
    import hashlib

    status, response, _, _ = invoke(
        root,
        "product-provider-policy-add",
        {
            "policy": json.loads(_developer_policy("snapshot.one").policy_json),
            "expected_settings_sha256": hashlib.sha256(payload).hexdigest(),
        },
    )
    assert status == 2 and response["data"] == {"field": "scope.env_binary"}
    assert path.read_bytes() == payload


def test_agent_save_round_trip_and_revision_cas(tmp_path: Path) -> None:
    base = tmp_path.resolve()
    root = _provision(base)
    catalog = SQLiteProductCatalog(root / "product-catalog.sqlite", existing_only=True)
    activate_developer(catalog, "operator", datetime(2026, 11, 5, 10, tzinfo=UTC))
    profile = staged_profile(base / "profiles")
    status, _, _, _ = invoke(
        root,
        "product-profile-stage",
        {"profile": encoded(profile), "expected_settings_revision": None},
    )
    assert status == 0
    role = developer_role()
    agent = CatalogAgent(
        agent=AgentDefinition(
            agent_id="agent.developer",
            revision=1,
            name="Developer",
            role_id=role.role_id,
            role_revision=role.revision,
            provider_id="provider.codex",
            profile_id=profile.profile.profile_id,
        ),
        status="PRODUCT",
    )
    request = {"agent": encoded(agent), "expected_previous_revision": None}
    status, created, _, _ = invoke(root, "product-agent-save", request)
    assert status == 0
    assert created["data"] == {"result": "created", "agent": encoded(agent)}
    assert catalog.get_agent("agent.developer") == agent
    status, retry, _, _ = invoke(root, "product-agent-save", request)
    assert status == 0 and retry["data"]["result"] == "unchanged"

    renamed = agent.model_copy(
        update={"agent": agent.agent.model_copy(update={"revision": 2, "name": "Developer two"})}
    )
    update = {"agent": encoded(renamed), "expected_previous_revision": 1}
    status, updated, _, _ = invoke(root, "product-agent-save", update)
    assert status == 0 and updated["data"]["agent"] == encoded(renamed)
    competing = agent.model_copy(
        update={"agent": agent.agent.model_copy(update={"revision": 2, "name": "Competing"})}
    )
    status, stale, _, _ = invoke(
        root,
        "product-agent-save",
        {"agent": encoded(competing), "expected_previous_revision": 1},
    )
    assert status == 4 and stale["error"]["code"] == "CONFIGURATION_CONFLICT"


def test_product_root_setup_runs_through_operator_commands_only(tmp_path: Path) -> None:
    base = tmp_path.resolve()
    root = _provision(base)
    profiles_root = base / "profiles"
    profiles_root.mkdir(mode=0o700)
    profile_id = "profile.developer"
    project_definition = project().model_copy(update={"project_id": "project.developer"})

    status, _, _, _ = invoke(
        root,
        "project-save",
        {"project": encoded(project_definition), "expected_previous_revision": None},
    )
    assert status == 0
    repository = ProjectRepositoryRecord(
        project_id="project.developer",
        settings_revision=1,
        repository_path=str(base / "repo"),
        base_branch="main",
    )
    status, saved, _, _ = invoke(
        root,
        "product-repository-save",
        {"repository": encoded(repository), "expected_settings_revision": None},
    )
    assert status == 0 and saved["data"]["project_directories"] == "created"
    status, saved, _, _ = invoke(
        root,
        "product-repository-save",
        {"repository": encoded(repository), "expected_settings_revision": None},
    )
    assert status == 0 and saved["data"] == {
        "result": "unchanged",
        "project_directories": "verified",
    }
    project_dir = next((root / "projects").iterdir())
    for path in (
        project_dir,
        *(project_dir / name for name in ("workspaces", "workspace-records", "git-home")),
    ):
        assert stat.S_IMODE(path.stat().st_mode) == 0o700
    assert stat.S_IMODE((root / "runner-locks" / "project.developer").stat().st_mode) == 0o700

    catalog = SQLiteProductCatalog(root / "product-catalog.sqlite", existing_only=True)
    activate_developer(catalog, "operator", datetime(2026, 11, 5, 10, tzinfo=UTC))
    profile = staged_profile(
        profiles_root,
        profile=staged_profile(profiles_root).profile.model_copy(update={"profile_id": profile_id}),
    )
    status, _, _, _ = invoke(
        root,
        "product-profile-stage",
        {"profile": encoded(profile), "expected_settings_revision": None},
    )
    assert status == 0

    status, saved, _, _ = invoke(
        root, "product-provider-settings-save", {"settings": _settings(base, profiles_root)}
    )
    assert status == 0
    policy = _developer_policy("snapshot.developer")
    status, added, _, _ = invoke(
        root,
        "product-provider-policy-add",
        {
            "policy": json.loads(policy.policy_json),
            "expected_settings_sha256": saved["data"]["settings_sha256"],
        },
    )
    assert status == 0

    status, refused, _, _ = invoke(root, "product-profile-enable", {"profile_id": profile_id})
    assert status == 4 and refused["error"]["code"] == "PRODUCT_PROFILE_REFUSED"
    assert refused["data"] == {"refusal": "credential_not_eligible"}
    seed_eligible(profiles_root, profile_id)
    status, enabled, _, _ = invoke(root, "product-profile-enable", {"profile_id": profile_id})
    assert status == 0
    assert enabled["data"] == {
        "profile_id": profile_id,
        "action": "enable",
        "outcome": "OK",
        "enabled": True,
    }

    role = developer_role()
    agent = CatalogAgent(
        agent=AgentDefinition(
            agent_id="agent.developer",
            revision=1,
            name="Developer",
            role_id=role.role_id,
            role_revision=role.revision,
            provider_id="provider.codex",
            profile_id=profile_id,
        ),
        status="PRODUCT",
    )
    status, _, _, _ = invoke(
        root, "product-agent-save", {"agent": encoded(agent), "expected_previous_revision": None}
    )
    assert status == 0

    status, built, _, _ = invoke(
        root,
        "product-snapshot-build",
        {
            "project_id": "project.developer",
            "agent_ids": ["agent.developer"],
            "global_instructions": {"bundle_id": "global.developer", "revision": 1, "text": "g"},
            "snapshot_id": "snapshot.developer",
            "created_at": "2026-11-26T08:00:00Z",
            "expected_developer_tool_policy_sha256": policy.sha256,
        },
    )
    assert status == 0
    status, _, _, _ = invoke(
        root,
        "product-manifest-save",
        {
            "manifest": {
                "format": "agent-harness-product-runtime-v1",
                "runtime_id": "runtime.operator",
                "projects": [{"project_id": "project.developer", "role_id": role.role_id}],
            }
        },
    )
    assert status == 0
    status, report, _, _ = invoke(
        root,
        "product-preparation-status",
        {"project_id": "project.developer", "profile_ids": [profile_id]},
    )
    assert status == 0
    # The account identity is learned later by profile observe and verify, never staged.
    assert report["data"]["issues"] == [f"profile_account_identity_unknown:{profile_id}"]
    status, read, _, _ = invoke(
        root,
        "product-snapshot-read",
        {"project_id": "project.developer", "snapshot_id": "snapshot.developer"},
    )
    assert status == 0
    assert read["data"]["snapshot"]["developer_tool_policy_sha256"] == policy.sha256
    assert built["data"]["snapshot"] == read["data"]["snapshot"]
