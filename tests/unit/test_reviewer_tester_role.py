from __future__ import annotations

import re
from pathlib import Path

from agent_harness.contracts import RoleDefinition
from agent_harness.roles import (
    REVIEWER_TESTER_APPROVED_SOURCE,
    REVIEWER_TESTER_REVISION,
    REVIEWER_TESTER_ROLE_ID,
    reviewer_tester_role,
)


def test_reviewer_tester_is_a_passive_approved_definition() -> None:
    definition = reviewer_tester_role()

    assert isinstance(definition, RoleDefinition)
    assert REVIEWER_TESTER_APPROVED_SOURCE == "4c95999"
    assert definition.role_id == REVIEWER_TESTER_ROLE_ID == "role.reviewer_tester"
    assert definition.revision == REVIEWER_TESTER_REVISION == 1
    assert definition.name == "Reviewer/Tester"
    assert definition.capability_ids == ()
    assert definition.permission_ids == ()
    assert definition == reviewer_tester_role()


def test_reviewer_tester_instructions_match_approved_source_document() -> None:
    source_document = Path(__file__).parents[2] / "docs" / "roles" / "reviewer-tester.md"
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
                approved_instructions.append(re.sub(r"`([^`]*)`", r"\1", current))
            current = numbered.group(1).strip()
        elif line.strip():
            current = f"{current} {line.strip()}".strip()
    if current:
        approved_instructions.append(re.sub(r"`([^`]*)`", r"\1", current))

    source_instructions = reviewer_tester_role().base_instructions
    source_instructions = source_instructions.split("Base instructions\n", 1)[1]
    assert source_instructions.splitlines() == [
        f"{index}. {instruction}" for index, instruction in enumerate(approved_instructions, 1)
    ]
