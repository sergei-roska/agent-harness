from __future__ import annotations

import re
from pathlib import Path

from agent_harness.contracts import RoleDefinition
from agent_harness.roles import (
    DEVELOPER_APPROVED_SOURCE,
    DEVELOPER_REVISION,
    DEVELOPER_ROLE_ID,
    developer_role,
)
from agent_harness.state.product_catalog import CatalogRole
from agent_harness.state.sqlite_product_catalog import SQLiteProductCatalog


def test_developer_role_is_a_passive_definition_and_round_trips_unapproved(
    tmp_path: Path,
) -> None:
    definition = developer_role()
    assert isinstance(definition, RoleDefinition)
    assert DEVELOPER_APPROVED_SOURCE == "1aee842"
    assert definition.role_id == DEVELOPER_ROLE_ID == "role.developer"
    assert definition.revision == DEVELOPER_REVISION == 1
    assert definition.name == "Developer"
    assert definition.capability_ids == ()
    assert definition.permission_ids == ()
    source_document = Path(__file__).parents[2] / "docs" / "roles" / "developer.md"
    source_text = source_document.read_text(encoding="ascii")
    source_section = re.search(
        r"## Base instructions \(approved exact Role text\)\n(.*?)(?=\n## )",
        source_text,
        flags=re.DOTALL,
    )
    assert source_section is not None
    approved_instructions: list[str] = []
    current = ""
    for line in source_section.group(1).splitlines():
        numbered = re.match(r"\s*\d+\.\s+(.*)", line)
        if numbered is not None:
            if current:
                approved_instructions.append(current)
            current = numbered.group(1).strip()
        elif line.strip():
            current = f"{current} {line.strip()}".strip()
    if current:
        approved_instructions.append(current)
    source_instructions = definition.base_instructions.split("Base instructions\n", 1)[1]
    assert source_instructions.splitlines() == [
        f"{index}. {instruction}" for index, instruction in enumerate(approved_instructions, 1)
    ]
    assert definition == developer_role()

    catalog = SQLiteProductCatalog(tmp_path / "catalog.sqlite")
    catalog.put_role(CatalogRole(role=definition, status="PRODUCT"), None)
    stored = catalog.get_role(DEVELOPER_ROLE_ID, DEVELOPER_REVISION)
    assert stored is not None and stored.definition.role == definition
    assert stored.approval is None
    restrictions = catalog.get_live_restrictions(
        DEVELOPER_ROLE_ID, DEVELOPER_REVISION, "profile.not-configured"
    )
    assert not restrictions.permits_attempt
    assert "Role revision approval is missing or revoked" in restrictions.reasons
