from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from agent_harness.roles import (
    DEVELOPER_APPROVED_SOURCE,
    DEVELOPER_REVISION,
    DEVELOPER_ROLE_ID,
    developer_role,
)
from agent_harness.roles.developer_activation import (
    DeveloperActivationError,
    activate_developer,
)
from agent_harness.roles.reviewer_tester import (
    REVIEWER_TESTER_APPROVED_SOURCE,
    REVIEWER_TESTER_REVISION,
    REVIEWER_TESTER_ROLE_ID,
    reviewer_tester_role,
)
from agent_harness.state.product_catalog import CatalogRole
from agent_harness.state.sqlite_product_catalog import SQLiteProductCatalog


def test_activation_registers_and_approves_exact_source_then_is_idempotent(
    tmp_path: Path,
) -> None:
    catalog = SQLiteProductCatalog(tmp_path / "catalog.sqlite")
    at = datetime(2026, 11, 5, 10, tzinfo=UTC)

    first = activate_developer(catalog, "operator", at)
    second = activate_developer(catalog, "different-operator", at + timedelta(minutes=1))

    stored = catalog.get_role(DEVELOPER_ROLE_ID, DEVELOPER_REVISION)
    assert stored is not None
    assert stored.definition == CatalogRole(role=developer_role(), status="PRODUCT")
    assert stored.approval is not None
    assert stored.approval_event_count == 1
    assert first.created
    assert not second.created
    assert first.role_id == second.role_id == DEVELOPER_ROLE_ID
    assert first.revision == second.revision == DEVELOPER_REVISION
    assert first.approved_source == second.approved_source == DEVELOPER_APPROVED_SOURCE
    assert first.implementation_revision == second.implementation_revision == 1
    assert first.approval_event_sequence == second.approval_event_sequence == 1
    assert first.approval_actor == second.approval_actor == "operator"
    assert first.approved_at == second.approved_at == at


@pytest.mark.parametrize("status", ["PRODUCT", "TEST_ONLY"])
def test_activation_refuses_conflicting_stored_role_without_overwrite(
    tmp_path: Path, status: str
) -> None:
    catalog = SQLiteProductCatalog(
        tmp_path / f"catalog-{status}.sqlite", test_only_opt_in=status == "TEST_ONLY"
    )
    altered = developer_role().model_copy(update={"name": "Different"})
    record = CatalogRole(role=altered, status=status)  # type: ignore[arg-type]
    catalog.put_role(record, None)

    with pytest.raises(DeveloperActivationError, match="conflicts"):
        activate_developer(catalog, "operator", datetime.now(UTC))

    stored = catalog.get_role(DEVELOPER_ROLE_ID, DEVELOPER_REVISION)
    assert stored is not None and stored.definition == record
    assert stored.approval is None


def test_revoked_role_requires_observed_event_count_to_reactivate(tmp_path: Path) -> None:
    catalog = SQLiteProductCatalog(tmp_path / "catalog.sqlite")
    first = activate_developer(catalog, "operator", datetime(2026, 11, 5, 10, tzinfo=UTC))
    catalog.revoke_role_approval(
        DEVELOPER_ROLE_ID,
        DEVELOPER_REVISION,
        actor="operator",
        at=datetime(2026, 11, 5, 11, tzinfo=UTC),
        expected_events=first.approval_event_sequence,
    )

    with pytest.raises(DeveloperActivationError, match="revoked"):
        activate_developer(catalog, "operator", datetime(2026, 11, 5, 12, tzinfo=UTC))
    reactivated = activate_developer(
        catalog,
        "operator",
        datetime(2026, 11, 5, 12, tzinfo=UTC),
        expected_events=2,
    )
    assert not reactivated.created
    assert reactivated.approval_event_sequence == 3


@pytest.mark.parametrize(
    ("actor", "at", "expected_events"),
    [
        ("", datetime.now(UTC), 0),
        ("operator", datetime(2026, 11, 5), 0),
        ("operator", datetime.now(UTC), -1),
        ("operator", datetime.now(UTC), True),
    ],
)
def test_invalid_request_fails_before_catalog_mutation(
    tmp_path: Path, actor: str, at: datetime, expected_events: int
) -> None:
    catalog = SQLiteProductCatalog(tmp_path / "catalog.sqlite")
    with pytest.raises(DeveloperActivationError):
        activate_developer(catalog, actor, at, expected_events)
    assert catalog.list_roles() == ()


def _cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", "-m", "agent_harness.roles.developer_activation", *arguments],
        capture_output=True,
        text=True,
        check=False,
    )


def test_cli_activates_only_explicit_private_catalog(tmp_path: Path) -> None:
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    private.chmod(0o700)
    path = private / "catalog.sqlite"

    result = _cli("--catalog", str(path), "--actor", "operator")

    assert result.returncode == 0, result.stderr
    receipt = json.loads(result.stdout)
    assert receipt["role_id"] == DEVELOPER_ROLE_ID
    assert receipt["revision"] == DEVELOPER_REVISION
    assert receipt["approved_source"] == DEVELOPER_APPROVED_SOURCE
    assert receipt["implementation_revision"] == 1
    assert receipt["approval_actor"] == "operator"
    assert receipt["created"] is True
    assert path.stat().st_mode & 0o777 == 0o600
    catalog = SQLiteProductCatalog(path)
    assert catalog.list_profiles() == ()
    assert len(catalog.list_roles()) == 1


def test_cli_activates_reviewer_tester(tmp_path: Path) -> None:
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    private.chmod(0o700)
    path = private / "catalog.sqlite"

    result = _cli("--catalog", str(path), "--actor", "operator", "--role", "reviewer-tester")

    assert result.returncode == 0, result.stderr
    receipt = json.loads(result.stdout)
    assert receipt["approved_source"] == REVIEWER_TESTER_APPROVED_SOURCE
    assert receipt["created"] is True
    catalog = SQLiteProductCatalog(path)
    stored = catalog.get_role(REVIEWER_TESTER_ROLE_ID, REVIEWER_TESTER_REVISION)
    assert stored is not None
    assert stored.definition == CatalogRole(role=reviewer_tester_role(), status="PRODUCT")
    assert stored.approval is not None
    assert stored.approval.actor == "operator"


def test_cli_refuses_unsafe_path_and_sanitizes_argument_errors(tmp_path: Path) -> None:
    unsafe_parent = tmp_path / "unsafe"
    unsafe_parent.mkdir(mode=0o755)
    unsafe_parent.chmod(0o755)
    unsafe_path = unsafe_parent / "catalog.sqlite"
    result = _cli("--catalog", str(unsafe_path), "--actor", "operator")
    assert result.returncode == 2
    assert str(unsafe_path) not in result.stderr

    invalid = _cli(
        "--catalog",
        "/sensitive/catalog.sqlite",
        "--actor",
        "operator",
        "--expected-events",
        "numeric-secret",
    )
    assert invalid.returncode == 2
    assert "/sensitive/catalog.sqlite" not in invalid.stderr
    assert "numeric-secret" not in invalid.stderr


def test_cli_rejects_invalid_actor_before_creating_catalog(tmp_path: Path) -> None:
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    private.chmod(0o700)
    path = private / "catalog.sqlite"
    result = _cli("--catalog", str(path), "--actor", "")
    assert result.returncode == 2
    assert not path.exists()
