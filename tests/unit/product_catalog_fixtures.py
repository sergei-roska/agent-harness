"""Shared builders for the product catalog tests (test-only definitions, no real Role)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from agent_harness.contracts import (
    AccountProfile,
    AgentDefinition,
    GlobalInstructionBundle,
    RoleDefinition,
)
from agent_harness.state.product_catalog import (
    CatalogAgent,
    CatalogProfile,
    CatalogRole,
    DefinitionStatus,
)
from agent_harness.state.sqlite_product_catalog import SQLiteProductCatalog

NOW = datetime(2026, 11, 4, 12, tzinfo=UTC)
GLOBAL = GlobalInstructionBundle(bundle_id="global.test", revision=1, text="test global")


def profile(
    profile_id: str = "profile.home",
    *,
    settings_revision: int = 1,
    revision: int = 1,
    enabled: bool = True,
    allow_credit_use: bool = False,
    provider_id: str = "provider.test",
) -> CatalogProfile:
    return CatalogProfile(
        settings_revision=settings_revision,
        profile=AccountProfile(
            profile_id=profile_id, revision=revision, name=profile_id, provider_id=provider_id
        ),
        profiles_root_ref="/var/lib/harness-test/profiles",
        enabled=enabled,
        allow_credit_use=allow_credit_use,
    )


def role(
    role_id: str = "role.dev", revision: int = 1, status: DefinitionStatus = "PRODUCT"
) -> CatalogRole:
    return CatalogRole(
        role=RoleDefinition(
            role_id=role_id, revision=revision, name=f"{role_id} r{revision}", base_instructions="x"
        ),
        status=status,
    )


def agent(
    agent_id: str = "agent.home",
    *,
    role_id: str = "role.dev",
    role_revision: int = 1,
    profile_id: str = "profile.home",
    revision: int = 1,
    priority: int = 0,
    status: DefinitionStatus = "PRODUCT",
    provider_id: str = "provider.test",
) -> CatalogAgent:
    return CatalogAgent(
        agent=AgentDefinition(
            agent_id=agent_id,
            revision=revision,
            name=agent_id,
            role_id=role_id,
            role_revision=role_revision,
            provider_id=provider_id,
            profile_id=profile_id,
            priority=priority,
        ),
        status=status,
    )


def seed_product(
    catalog: SQLiteProductCatalog, *, profiles: tuple[str, ...] = ("profile.home",)
) -> None:
    """An approved PRODUCT Role and one PRODUCT Agent per named profile."""
    catalog.put_role(role(), None)
    catalog.approve_role("role.dev", 1, actor="user.owner", at=NOW, expected_events=0)
    for index, profile_id in enumerate(profiles):
        catalog.put_profile(profile(profile_id), None)
        catalog.put_agent(
            agent(f"agent.{profile_id.split('.')[1]}", profile_id=profile_id, priority=index),
            None,
        )


def open_catalog(tmp_path: Path, *, opt_in: bool = False) -> SQLiteProductCatalog:
    return SQLiteProductCatalog(tmp_path / "product-catalog.sqlite", test_only_opt_in=opt_in)
