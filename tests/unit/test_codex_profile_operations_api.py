"""Codex profile account operations over the Product API: boundaries and one happy path.

Offline only: the verifier and login port are fakes, the catalog is an in-memory fake with
compare-and-set semantics, and the profile home lives in a temporary directory.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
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
from pydantic import BaseModel, ConfigDict, ValidationError
from test_product_task_submission_api import (
    FakeResources,
    FixedSnapshotSelector,
    make_app,
    project,
    request,
    snapshot,
)

from agent_harness.contracts.providers import ProviderObservationEvidence, QuotaObservation
from agent_harness.control_plane.codex_profile_commands import run as run_codex_profile_command
from agent_harness.control_plane.codex_profile_operations import (
    CodexLoginInstruction,
    CodexProfileOperationRefused,
)
from agent_harness.control_plane.product_api import ProductTaskSubmissionService
from agent_harness.providers.codex.credential_store import CodexCredentialStore
from agent_harness.providers.codex.launch import ProfileBusy, acquire_profile_lock_only
from agent_harness.providers.codex.quota import (
    CodexQuotaResult,
    CodexQuotaSnapshot,
    CodexQuotaWindow,
)
from agent_harness.state.interfaces import SaveResult
from agent_harness.state.product_catalog import CatalogProfile, ProductCatalogConflict
from agent_harness.state.runtime_control import RuntimeControlHead
from agent_harness.state.sqlite_product_catalog import SQLiteProductCatalog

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
        if stored is None and expected_settings_revision is None and record.settings_revision == 1:
            self.items[record.profile.profile_id] = record
            return SaveResult.CREATED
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


class _ReadingVerifier(_Verifier):
    """Fake verifier that also reports the read-only rate-limit snapshot it took."""

    def __init__(self, quota: CodexQuotaResult) -> None:
        self.observed_quota = quota


def _quota_result(now: datetime) -> CodexQuotaResult:
    evidence = ProviderObservationEvidence(
        source="READ_ONLY_SNAPSHOT", reference="fake rateLimits read", observed_at=now
    )
    observation = QuotaObservation(
        availability="AVAILABLE",
        observed_at=now,
        billing="SUBSCRIPTION_INCLUDED",
        quota_evidence=evidence,
        billing_evidence=evidence,
    )
    snapshot = CodexQuotaSnapshot(
        account_kind="chatgpt",
        plan_type=None,
        limit_id=None,
        primary=CodexQuotaWindow(used_percent=40, window_duration_mins=300, resets_at=None),
        secondary=None,
        rate_limit_reached_type=None,
        ordinary_usage_allowed=True,
        has_credits=None,
        credits_unlimited=None,
        spend_control_reached=None,
        account_id_sha256="ab" * 32,
    )
    return CodexQuotaResult(observation, snapshot, None, "0.0.0-fake", now)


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
    verifier_factory: Any = None,
    runtime_head_reader: Any = None,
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
        runtime_head_reader=runtime_head_reader or _HeadReader(),
        expected_runtime_id=RUNTIME_ID,
        codex_verifier_factory=(
            verifier_factory or (lambda *_args: _Verifier()) if verifier else None
        ),
        codex_login_port=login_port,
    )
    return service, catalog


class _HeadReader:
    def get_head(self) -> RuntimeControlHead:
        return RuntimeControlHead(runtime_id=RUNTIME_ID, revision=0, last_generation=0)


class _OldCatalogProfilePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int
    settings_revision: int
    profile: dict[str, Any]
    profiles_root_ref: str
    enabled: bool
    allow_credit_use: bool
    account_id_sha256: str | None


def _profile(root: Path, profile_id: str) -> CatalogProfile:
    item = catalog_profile(profile_id, provider_id=CODEX)
    return item.model_copy(update={"profiles_root_ref": str(root)})


def _post(
    service: ProductTaskSubmissionService, path: str, body: dict[str, Any] | None = None
) -> Any:
    return request(make_app(service), "POST", path, body={} if body is None else body)


def _operations(service: ProductTaskSubmissionService) -> Any:
    return service._codex_operations()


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


def test_remove_retires_profile_removes_only_local_auth_and_is_repeatable(tmp_path: Path) -> None:
    root = tmp_path / "profiles"
    root.mkdir(mode=0o700)
    seed_eligible(root, "profile.remove")
    service, catalog = _service(root, [_profile(root, "profile.remove")])
    auth_path = root / "profile.remove" / "codex" / "auth.json"

    removed = _operations(service).remove("profile.remove")
    repeated = _operations(service).remove("profile.remove")
    status = service.codex_profiles()

    assert removed["outcome"] == "REMOVED"
    assert removed["local_auth_file"] == "ABSENT"
    assert removed["provider_revocation"] == "NOT_PERFORMED"
    assert repeated["outcome"] == "REMOVED"
    assert not auth_path.exists()
    saved = catalog.items["profile.remove"]
    assert saved.retired is True and saved.enabled is False and saved.allow_credit_use is False
    profile_status = status["profiles"][0]
    assert profile_status["retired"] is True
    assert profile_status["actions"]["enable"] == {
        "available": False,
        "reason_code": "PROFILE_RETIRED",
    }
    assert profile_status["actions"]["remove"]["available"] is True
    assert AUTH_MARKER not in json.dumps([removed, repeated, status])

    for action in ("observe", "verify", "login", "enable"):
        try:
            getattr(_operations(service), action)("profile.remove")
        except CodexProfileOperationRefused as refused:
            assert refused.status == 409 and refused.code == "profile_retired"
        else:
            raise AssertionError(f"retired profile unexpectedly allowed {action}")


def test_remove_http_route_retires_and_removes_without_leaking_auth(tmp_path: Path) -> None:
    root = tmp_path / "profiles"
    root.mkdir(mode=0o700)
    seed_eligible(root, "profile.remove-http")
    service, catalog = _service(root, [_profile(root, "profile.remove-http")])
    auth_path = root / "profile.remove-http" / "codex" / "auth.json"

    response = _post(service, "/api/v1/product/codex/profiles/profile.remove-http/remove")

    assert response.status_code == 200
    assert response.json()["action"] == "remove"
    assert response.json()["outcome"] == "REMOVED"
    assert response.json()["local_auth_file"] == "ABSENT"
    assert catalog.items["profile.remove-http"].retired is True
    assert catalog.items["profile.remove-http"].enabled is False
    assert not auth_path.exists()
    assert AUTH_MARKER not in json.dumps(response.json())


def test_remove_refuses_busy_profile_without_retiring_it(tmp_path: Path) -> None:
    root = tmp_path / "profiles"
    root.mkdir(mode=0o700)
    seed_eligible(root, "profile.remove-busy")
    service, catalog = _service(root, [_profile(root, "profile.remove-busy")])
    holder = acquire_profile_lock_only(root, "profile.remove-busy")
    assert not isinstance(holder, ProfileBusy)
    try:
        try:
            _operations(service).remove("profile.remove-busy")
        except CodexProfileOperationRefused as refused:
            assert refused.status == 409 and refused.code == "profile_in_use"
        else:
            raise AssertionError("removal unexpectedly succeeded while profile lock was held")
    finally:
        holder.release()

    assert catalog.items["profile.remove-busy"].retired is False


def test_remove_refuses_active_runtime_owner_without_retiring_it(tmp_path: Path) -> None:
    root = tmp_path / "profiles"
    root.mkdir(mode=0o700)
    seed_eligible(root, "profile.remove-active")
    active_reader = SimpleNamespace(
        get_head=lambda: SimpleNamespace(owner=SimpleNamespace(state="RUNNING"))
    )
    service, catalog = _service(
        root,
        [_profile(root, "profile.remove-active")],
        runtime_head_reader=active_reader,
    )

    try:
        _operations(service).remove("profile.remove-active")
    except CodexProfileOperationRefused as refused:
        assert refused.status == 409 and refused.code == "runtime_owner_active"
    else:
        raise AssertionError("removal unexpectedly succeeded with an active owner")
    assert catalog.items["profile.remove-active"].retired is False


def test_remove_reports_unsafe_auth_path_and_can_finish_on_repeat(
    tmp_path: Path, capsys: Any
) -> None:
    root = tmp_path / "profiles"
    root.mkdir(mode=0o700)
    seed_eligible(root, "profile.remove-unsafe")
    service, catalog = _service(root, [_profile(root, "profile.remove-unsafe")])
    auth_path = root / "profile.remove-unsafe" / "codex" / "auth.json"
    auth_path.unlink()
    auth_path.symlink_to(tmp_path / "outside-synthetic-auth")

    incomplete = _operations(service).remove("profile.remove-unsafe")

    assert incomplete["outcome"] == "INCOMPLETE"
    assert incomplete["local_auth_file"] == "UNKNOWN"
    assert catalog.items["profile.remove-unsafe"].retired is True
    assert auth_path.is_symlink()
    assert "outside-synthetic-auth" not in json.dumps(incomplete)
    auth_path.unlink()
    auth_path.write_bytes(AUTH_MARKER.encode("ascii"))
    auth_path.chmod(0o600)

    observed = run_codex_profile_command(
        ["observe", "profile.remove-unsafe", "--profiles-root", str(root)]
    )
    checked = run_codex_profile_command(
        [
            "verify",
            "profile.remove-unsafe",
            "--profiles-root",
            str(root),
            "--codex-binary",
            "/not-invoked",
        ],
        verifier_factory=lambda *_args: _Verifier(),
    )
    assert observed == 0 and checked == 0
    assert (
        CodexCredentialStore.open_existing(root / "profile.remove-unsafe", "profile.remove-unsafe")
        .read()
        .state
        == "ELIGIBLE"
    )
    try:
        _operations(service).enable("profile.remove-unsafe")
    except CodexProfileOperationRefused as refused:
        assert refused.code == "profile_retired"
    else:
        raise AssertionError("standalone credential changes re-enabled a retired profile")
    assert catalog.items["profile.remove-unsafe"].enabled is False

    completed = _operations(service).remove("profile.remove-unsafe")

    assert completed["outcome"] == "REMOVED"
    assert not auth_path.exists()
    assert AUTH_MARKER not in json.dumps([incomplete, completed])
    assert AUTH_MARKER not in capsys.readouterr().out


def test_remove_finishes_when_catalog_row_has_no_profile_home(tmp_path: Path) -> None:
    root = tmp_path / "profiles"
    root.mkdir(mode=0o700)
    service, catalog = _service(root, [_disabled(root, "profile.no-home")])

    result = _operations(service).remove("profile.no-home")

    assert result["outcome"] == "REMOVED"
    assert result["local_auth_file"] == "ABSENT"
    assert catalog.items["profile.no-home"].retired is True
    assert not (root / "profile.no-home" / "codex" / "auth.json").exists()


def test_retired_profile_cannot_be_reenabled_and_old_rows_still_read(tmp_path: Path) -> None:
    root = tmp_path / "profiles"
    root.mkdir(mode=0o700)
    original = _profile(root, "profile.retired")
    old_payload = original.model_dump(mode="python", warnings=False)
    old_payload.pop("retired")
    assert CatalogProfile.model_validate(old_payload).retired is False

    catalog = SQLiteProductCatalog(tmp_path / "product-catalog.sqlite")
    catalog.put_profile(original, None)
    with sqlite3.connect(tmp_path / "product-catalog.sqlite") as connection:
        nonretired_payload = connection.execute(
            "SELECT payload FROM profiles WHERE profile_id = ?", ("profile.retired",)
        ).fetchone()[0]
    assert nonretired_payload == original.model_dump_json(exclude={"retired"})
    assert "retired" not in json.loads(nonretired_payload)
    assert _OldCatalogProfilePayload.model_validate_json(nonretired_payload)

    invalid_retirement = original.model_copy(update={"retired": True})
    try:
        catalog.put_profile(invalid_retirement, 1)
    except ProductCatalogConflict:
        pass
    else:
        raise AssertionError("retired profile was stored enabled")
    retired = original.model_copy(
        update={"settings_revision": 2, "enabled": False, "retired": True}
    )
    catalog.put_profile(retired, 1)
    with sqlite3.connect(tmp_path / "product-catalog.sqlite") as connection:
        retired_payload = connection.execute(
            "SELECT payload FROM profiles WHERE profile_id = ?", ("profile.retired",)
        ).fetchone()[0]
    assert retired_payload == retired.model_dump_json()
    assert json.loads(retired_payload)["retired"] is True
    assert catalog.get_profile("profile.retired").retired is True
    try:
        _OldCatalogProfilePayload.model_validate_json(retired_payload)
    except ValidationError:
        pass
    else:
        raise AssertionError("strict old profile reader accepted a retired row")

    restrictions = catalog.get_live_restrictions("role.retired", 1, "profile.retired")
    assert restrictions.profile_enabled is False
    assert restrictions.permits_attempt is False
    attempted_restore = retired.model_copy(
        update={"settings_revision": 3, "enabled": True, "retired": False}
    )

    try:
        catalog.put_profile(attempted_restore, 2)
    except ProductCatalogConflict:
        pass
    else:
        raise AssertionError("retired profile was restored")


def _disabled(root: Path, profile_id: str) -> CatalogProfile:
    return _profile(root, profile_id).model_copy(update={"enabled": False})


def test_check_login_records_its_read_only_snapshot_for_the_status_page(tmp_path: Path) -> None:
    root = tmp_path / "profiles"
    root.mkdir(mode=0o700)
    seed_present_unverified(root, "profile.quota")
    quota = _quota_result(datetime.now(UTC))
    service, _ = _service(
        root,
        [_profile(root, "profile.quota")],
        verifier_factory=lambda *_args: _ReadingVerifier(quota),
    )

    checked = _post(service, "/api/v1/product/codex/profiles/profile.quota/verify")
    status = request(make_app(service), "GET", "/api/v1/product/codex/profiles")

    assert checked.json()["outcome"] == "SUCCESS"
    assert checked.json()["quota_observation_recorded"] is True
    entry = status.json()["profiles"][0]
    assert entry["quota"]["status"] == "OBSERVED"
    assert entry["quota"]["availability"] == "AVAILABLE"
    assert entry["quota"]["origin"] == "CHECK_LOGIN"
    assert entry["quota"]["source"] == "READ_ONLY_SNAPSHOT"
    assert entry["quota"]["freshness"] == "FRESH"
    assert entry["quota"]["primary"] == {"used_percent": 40, "window_minutes": 300}
    assert entry["billing_class"] == "SUBSCRIPTION_INCLUDED"
    assert "ab" * 32 not in json.dumps([checked.json(), status.json()])


def test_enable_is_refused_unless_the_credential_is_eligible(tmp_path: Path) -> None:
    root = tmp_path / "profiles"
    root.mkdir(mode=0o700)
    seed_present_unverified(root, "profile.pending")
    service, catalog = _service(root, [_disabled(root, "profile.pending")])

    enabled = _post(service, "/api/v1/product/codex/profiles/profile.pending/enable")

    assert enabled.status_code == 409
    assert enabled.json()["error"]["code"] == "credential_not_eligible"
    stored = catalog.items["profile.pending"]
    assert stored.enabled is False and stored.allow_credit_use is False
    assert stored.settings_revision == 1


def test_enable_restores_an_eligible_profile_and_never_touches_credit_use(tmp_path: Path) -> None:
    root = tmp_path / "profiles"
    root.mkdir(mode=0o700)
    seed_eligible(root, "profile.back")
    service, catalog = _service(root, [_disabled(root, "profile.back")])

    enabled = _post(service, "/api/v1/product/codex/profiles/profile.back/enable")
    again = _post(service, "/api/v1/product/codex/profiles/profile.back/enable")
    status = request(make_app(service), "GET", "/api/v1/product/codex/profiles")

    assert enabled.status_code == 200
    assert enabled.json() == {
        "profile_id": "profile.back",
        "action": "enable",
        "outcome": "OK",
        "enabled": True,
    }
    assert again.json()["outcome"] == "NO_CHANGE"
    stored = catalog.items["profile.back"]
    assert stored.enabled is True and stored.allow_credit_use is False
    assert stored.settings_revision == 2
    actions = status.json()["profiles"][0]["actions"]
    assert actions["enable"]["reason_code"] == "ALREADY_ENABLED"


def test_create_refuses_existing_or_invalid_ids_and_client_account_fields(tmp_path: Path) -> None:
    root = tmp_path / "profiles"
    root.mkdir(mode=0o700)
    seed_eligible(root, "profile.exists")
    (root / "profile.orphan").mkdir(mode=0o700)
    service, catalog = _service(root, [_profile(root, "profile.exists")])
    path = "/api/v1/product/codex/profiles"

    duplicate = _post(service, path, {"profile_id": "profile.exists", "display_name": "Dup"})
    orphan = _post(service, path, {"profile_id": "profile.orphan", "display_name": "Orphan"})
    invalid = _post(service, path, {"profile_id": "../escape", "display_name": "Bad"})
    blank = _post(service, path, {"profile_id": "profile.blank", "display_name": "  "})
    forged = _post(
        service,
        path,
        {
            "profile_id": "profile.forged",
            "display_name": "Forged",
            "account_id_sha256": "ab" * 32,
            "enabled": True,
        },
    )

    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "profile_exists"
    assert orphan.status_code == 409 and orphan.json()["error"]["code"] == "profile_exists"
    assert invalid.status_code == 400
    assert invalid.json()["error"]["code"] == "invalid_profile_id"
    assert blank.status_code == 400
    assert blank.json()["error"]["code"] == "invalid_display_name"
    assert forged.status_code == 422
    assert set(catalog.items) == {"profile.exists"}
    assert catalog.items["profile.exists"].settings_revision == 1
    assert not (root / "profile.forged").exists() and not (root / "profile.blank").exists()


def test_create_makes_a_disabled_private_profile_and_returns_the_login_command(
    tmp_path: Path,
) -> None:
    root = tmp_path / "profiles"
    root.mkdir(mode=0o700)
    service, catalog = _service(root, [])

    created = _post(
        service,
        "/api/v1/product/codex/profiles",
        {"profile_id": "profile.new", "display_name": "Work account"},
    )
    status = request(make_app(service), "GET", "/api/v1/product/codex/profiles")

    assert created.status_code == 201
    body = created.json()
    assert body["outcome"] == "CREATED"
    assert body["enabled"] is False and body["allow_credit_use"] is False
    assert body["credential"]["state"] == "ABSENT"
    assert body["process_started"] is False
    assert body["command"] == f"env -i CODEX_HOME={root}/profile.new/codex /pinned/codex login"
    stored = catalog.items["profile.new"]
    assert stored.enabled is False and stored.allow_credit_use is False
    assert stored.account_id_sha256 is None and stored.profile.credential_ref is None
    assert stored.settings_revision == 1
    assert stored.profiles_root_ref == str(root)
    home_paths = [root / "profile.new", *(root / "profile.new").rglob("*")]
    assert all(path.stat().st_mode & 0o077 == 0 for path in home_paths)
    assert (root / "profile.new" / "codex").is_dir()
    entry = status.json()["profiles"][0]
    assert entry["profile_id"] == "profile.new" and entry["display_name"] == "Work account"
    assert entry["enabled"] is False
    assert entry["credential"]["state"] == "ABSENT"
    assert entry["actions"]["login"]["available"] is True
    assert entry["actions"]["enable"]["reason_code"] == "CREDENTIAL_NOT_ELIGIBLE"
    assert AUTH_MARKER not in json.dumps([created.json(), status.json()])
