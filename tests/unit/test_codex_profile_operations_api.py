"""Codex profile account operations over the Product API: boundaries and one happy path.

Offline only: the verifier and login port are fakes, the catalog is an in-memory fake with
compare-and-set semantics, and the profile home lives in a temporary directory.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

from codex_credential_support import (
    AUTH_MARKER,
    break_eligibility,
    seed_eligible,
    seed_present_unverified,
)
from product_catalog_fixtures import profile as catalog_profile
from test_product_task_submission_api import (
    FakeResources,
    FixedSnapshotSelector,
    make_app,
    project,
    request,
    snapshot,
)

from agent_harness.control_plane.codex_profile_operations import CodexLoginInstruction
from agent_harness.control_plane.product_api import ProductTaskSubmissionService
from agent_harness.providers.codex.launch import ProfileBusy, acquire_profile_lock_only
from agent_harness.state.interfaces import SaveResult
from agent_harness.state.product_catalog import CatalogProfile, ProductCatalogConflict
from agent_harness.state.runtime_control import RuntimeControlHead

CODEX = "provider.codex"
RUNTIME_ID = "runtime.product-api"


class _Catalog:
    """In-memory profile catalog with the same compare-and-set rule as the SQLite catalog."""

    def __init__(self, *items: CatalogProfile) -> None:
        self.items = {item.profile.profile_id: item for item in items}

    def get_profile(self, profile_id: str) -> CatalogProfile | None:
        return self.items.get(profile_id)

    def list_profiles(self) -> tuple[CatalogProfile, ...]:
        return tuple(self.items.values())

    def put_profile(self, record: CatalogProfile, expected_settings_revision: int | None) -> object:
        stored = self.items.get(record.profile.profile_id)
        if (
            stored is None
            or expected_settings_revision != stored.settings_revision
            or record.settings_revision != stored.settings_revision + 1
        ):
            raise ProductCatalogConflict("expected settings revision is stale")
        self.items[record.profile.profile_id] = record
        return SaveResult.CREATED


class _Verifier:
    """Fake non-turn verifier: always reports a successful authentication."""

    observed_account_id_sha256 = None

    async def verify(self, layout: object, auth_file_identity: object) -> str:
        del layout, auth_file_identity
        return "SUCCESS"


class _LoginPort:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def instruction(self, profile_id: str, command: str) -> CodexLoginInstruction:
        self.calls.append((profile_id, command))
        return CodexLoginInstruction(command=command, process_started=False)


def _service(
    root: Path,
    items: list[CatalogProfile],
    *,
    verifier: bool = True,
    login_port: _LoginPort | None = None,
) -> tuple[ProductTaskSubmissionService, _Catalog]:
    selected_project = project()
    resources = FakeResources(selected_project, snapshot(selected_project))
    catalog = _Catalog(*items)
    resources.catalog = catalog  # type: ignore[assignment]
    resources.provider_runtime_observation = SimpleNamespace(  # type: ignore[attr-defined]
        settings=SimpleNamespace(profiles_root=root, codex_binary=Path("/pinned/codex"))
    )
    service = ProductTaskSubmissionService(
        cast(Any, resources),
        snapshot_selector=FixedSnapshotSelector(),
        runtime_head_reader=_HeadReader(),
        expected_runtime_id=RUNTIME_ID,
        codex_verifier_factory=(lambda *_args: _Verifier()) if verifier else None,
        codex_login_port=login_port,
    )
    return service, catalog


class _HeadReader:
    def get_head(self) -> RuntimeControlHead:
        return RuntimeControlHead(runtime_id=RUNTIME_ID, revision=0, last_generation=0)


def _profile(root: Path, profile_id: str) -> CatalogProfile:
    item = catalog_profile(profile_id, provider_id=CODEX)
    return item.model_copy(update={"profiles_root_ref": str(root)})


def _post(
    service: ProductTaskSubmissionService, path: str, body: dict[str, Any] | None = None
) -> Any:
    return request(make_app(service), "POST", path, body={} if body is None else body)


def test_verify_login_and_disable_happy_path_never_leaks_auth_bytes(tmp_path: Path) -> None:
    root = tmp_path / "profiles"
    root.mkdir(mode=0o700)
    seed_present_unverified(root, "profile.ready")
    login = _LoginPort()
    service, catalog = _service(root, [_profile(root, "profile.ready")], login_port=login)

    checked = _post(service, "/api/v1/product/codex/profiles/profile.ready/verify")
    shown = _post(service, "/api/v1/product/codex/profiles/profile.ready/login")
    disabled = _post(service, "/api/v1/product/codex/profiles/profile.ready/disable")
    again = _post(service, "/api/v1/product/codex/profiles/profile.ready/disable")
    status = request(make_app(service), "GET", "/api/v1/product/codex/profiles")

    assert checked.status_code == 200
    assert checked.json()["outcome"] == "SUCCESS"
    assert checked.json()["credential"]["state"] == "ELIGIBLE"
    assert shown.status_code == 200
    assert shown.json()["process_started"] is False
    assert shown.json()["command"].startswith(f"env -i CODEX_HOME={root}/profile.ready/codex ")
    assert login.calls == [("profile.ready", shown.json()["command"])]
    assert disabled.json()["outcome"] == "OK" and disabled.json()["enabled"] is False
    assert again.json()["outcome"] == "NO_CHANGE"
    stored = catalog.items["profile.ready"]
    assert stored.enabled is False and stored.settings_revision == 2
    profile_status = status.json()["profiles"][0]
    assert profile_status["credential"]["state"] == "ELIGIBLE"
    assert profile_status["actions"]["disable"]["reason_code"] == "ALREADY_DISABLED"
    combined = json.dumps([checked.json(), shown.json(), disabled.json(), status.json()])
    assert AUTH_MARKER not in combined


def test_disable_and_check_are_refused_while_the_profile_lock_is_held(tmp_path: Path) -> None:
    root = tmp_path / "profiles"
    root.mkdir(mode=0o700)
    seed_eligible(root, "profile.busy")
    service, catalog = _service(root, [_profile(root, "profile.busy")])
    holder = acquire_profile_lock_only(root, "profile.busy")
    assert not isinstance(holder, ProfileBusy)
    try:
        disabled = _post(service, "/api/v1/product/codex/profiles/profile.busy/disable")
        checked = _post(service, "/api/v1/product/codex/profiles/profile.busy/verify")
    finally:
        holder.release()

    assert disabled.status_code == 409 and disabled.json()["error"]["code"] == "profile_in_use"
    assert checked.status_code == 409 and checked.json()["error"]["code"] == "profile_in_use"
    assert catalog.items["profile.busy"].enabled is True


def test_credit_use_cannot_be_enabled_while_the_spending_guard_is_missing(tmp_path: Path) -> None:
    root = tmp_path / "profiles"
    root.mkdir(mode=0o700)
    seed_eligible(root, "profile.credit")
    service, catalog = _service(root, [_profile(root, "profile.credit")])

    enabled = _post(
        service, "/api/v1/product/codex/profiles/profile.credit/credit-use", {"allowed": True}
    )
    status = request(make_app(service), "GET", "/api/v1/product/codex/profiles")

    assert enabled.status_code == 409
    assert enabled.json()["error"]["code"] == "credit_use_unsupported"
    assert catalog.items["profile.credit"].allow_credit_use is False
    entry = status.json()["profiles"][0]
    assert entry["credit_use"] == {
        "allowed": False,
        "control": "DISABLED",
        "reason": entry["credit_use"]["reason"],
    }


def test_disable_is_refused_while_a_changed_auth_file_is_unreconciled(tmp_path: Path) -> None:
    root = tmp_path / "profiles"
    root.mkdir(mode=0o700)
    seed_eligible(root, "profile.changed")
    break_eligibility(root, "profile.changed", "CHANGED")
    service, catalog = _service(root, [_profile(root, "profile.changed")])

    disabled = _post(service, "/api/v1/product/codex/profiles/profile.changed/disable")

    assert disabled.status_code == 409
    assert disabled.json()["error"]["code"] == "credential_changed_unresolved"
    assert catalog.items["profile.changed"].enabled is True
    assert AUTH_MARKER not in json.dumps(disabled.json())
