"""Effective-context preview and compatibility preflight for the offline fixture configuration."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Final, Literal

from pydantic import ValidationError, model_validator

from agent_harness.contracts import ProjectDefinition
from agent_harness.contracts.common import ContractModel, Name
from agent_harness.core.fixture_catalog import (
    FIXTURE_AGENT_ID,
    FIXTURE_CAPABILITY_ID,
    FIXTURE_ROLE_ID,
    assemble_fixture_snapshot,
    enablement_reasons,
    extension_reasons,
    fixture_agent,
    fixture_global_instructions,
    fixture_role,
    fixture_supported_capability_ids,
    require_fixture_opt_in,
    validation_reasons,
)
from agent_harness.core.fixture_scenario import FIXTURE_ACTION_POLICY_TEXT
from agent_harness.providers import FakeProviderAdapter

LayerId = Literal["FIXED_POLICY", "GLOBAL", "ROLE_BASE", "PROJECT", "PROJECT_ROLE", "AGENT", "TASK"]
CheckId = Literal[
    "REFERENCE_VALIDATION",
    "FIXTURE_ROLE_AGENT_ENABLED",
    "PROVIDER_IS_OFFLINE_FAKE",
    "REQUIRED_CAPABILITIES_SUPPORTED",
    "UNSUPPORTED_CATALOGS_ABSENT",
]
CheckStatus = Literal["PASS", "FAIL"]

ORDERING_NOTICE: Final = (
    "The layers are listed in assembly order. Concatenation order is not precedence: how "
    "conflicts among the ordinary instruction layers resolve is undecided, and the order shown "
    "here does not prove that any layer wins."
)
ENFORCEMENT_NOTICE: Final = (
    "Only the fixed policy layer is machine-enforced, by program behavior. Every other layer is "
    "instruction text for the offline fake provider and is not an enforcement boundary."
)

_LAYERS: Final[tuple[tuple[LayerId, str], ...]] = (
    ("FIXED_POLICY", "Fixed fixture action policy"),
    ("GLOBAL", "Global Harness instructions"),
    ("ROLE_BASE", "Role base instructions"),
    ("PROJECT", "Project instructions"),
    ("PROJECT_ROLE", "Project-specific Role instructions"),
    ("AGENT", "Agent instructions"),
    ("TASK", "Task goal and constraints"),
)
_PLACEHOLDER_SNAPSHOT_ID: Final = "snapshot.preview"
_PLACEHOLDER_CREATED_AT: Final = datetime(2026, 1, 1, tzinfo=UTC)


class FixtureContextLayer(ContractModel):
    """One named layer of the effective context; `empty` is derived from the text."""

    position: int
    layer_id: LayerId
    title: Name
    source: str
    source_revision: int | None
    text: str
    empty: bool

    @model_validator(mode="after")
    def validate_layer(self) -> FixtureContextLayer:
        if not 1 <= self.position <= len(_LAYERS) or (
            _LAYERS[self.position - 1][0] != self.layer_id
        ):
            raise ValueError("layer position and identity must follow the named layer order")
        if self.empty != (not self.text.strip()):
            raise ValueError("layer empty flag must match its text")
        return self


class FixturePreflightCheck(ContractModel):
    check_id: CheckId
    status: CheckStatus
    reason: str


class FixturePreflight(ContractModel):
    checks: tuple[FixturePreflightCheck, ...]

    @property
    def passed(self) -> bool:
        return all(check.status == "PASS" for check in self.checks)


class FixtureContextPreview(ContractModel):
    """Honest effective-context preview; never a grant to execute and never holds a secret."""

    test_only: Literal[True]
    project_id: str
    config_revision: int
    layers: tuple[FixtureContextLayer, ...]
    ordering_notice: str
    enforcement_notice: str
    preflight: FixturePreflight

    @model_validator(mode="after")
    def validate_layers(self) -> FixtureContextPreview:
        if tuple((layer.position, layer.layer_id) for layer in self.layers) != tuple(
            (index + 1, layer_id) for index, (layer_id, _title) in enumerate(_LAYERS)
        ):
            raise ValueError("preview must hold the seven named layers in order")
        return self

    def assembled_instructions(self) -> str:
        """Non-empty layer texts in order, each under its title; empty layers are omitted."""
        return "\n\n".join(
            f"[{layer.title}]\n{layer.text}" for layer in self.layers if not layer.empty
        )


def build_effective_context_preview(
    project: ProjectDefinition,
    *,
    task_goal: str = "",
    task_constraints: tuple[str, ...] = (),
    fixture_test_only: bool,
) -> FixtureContextPreview:
    """Assemble the seven layers for a Project and run the compatibility preflight."""
    require_fixture_opt_in(fixture_test_only)
    if not isinstance(project, ProjectDefinition):
        raise ValueError("project must be a ProjectDefinition")
    role = fixture_role(fixture_test_only=True)
    agent = fixture_agent(fixture_test_only=True)
    glob = fixture_global_instructions(fixture_test_only=True)
    role_selected = FIXTURE_ROLE_ID in project.enabled_role_ids
    agent_selected = FIXTURE_AGENT_ID in project.enabled_agent_ids

    role_override = next(
        (
            item.instructions
            for item in project.role_instruction_overrides
            if item.role_id == FIXTURE_ROLE_ID
        ),
        "",
    )
    agent_override = next(
        (
            item.instructions
            for item in project.agent_instruction_overrides
            if item.agent_id == FIXTURE_AGENT_ID
        ),
        None,
    )
    agent_text = agent_override if agent_override is not None else (agent.instructions or "")
    agent_source = (
        f"project {project.project_id} override for agent {FIXTURE_AGENT_ID}"
        if agent_override is not None
        else f"agent {FIXTURE_AGENT_ID}"
    )
    task_text = _task_text(task_goal, task_constraints)

    contents: tuple[tuple[str, int | None, str], ...] = (
        ("fixture action policy", None, FIXTURE_ACTION_POLICY_TEXT),
        (f"global {glob.bundle_id}", glob.revision, glob.text),
        (
            f"role {role.role_id}" if role_selected else "no fixture Role enabled",
            role.revision if role_selected else None,
            role.base_instructions if role_selected else "",
        ),
        (f"project {project.project_id}", project.config_revision, project.instructions),
        (
            f"project {project.project_id} override for role {FIXTURE_ROLE_ID}",
            project.config_revision,
            role_override if role_selected else "",
        ),
        (
            agent_source if agent_selected else "no fixture Agent enabled",
            (project.config_revision if agent_override is not None else agent.revision)
            if agent_selected
            else None,
            agent_text if agent_selected else "",
        ),
        ("task", None, task_text),
    )
    layers = tuple(
        FixtureContextLayer(
            position=index + 1,
            layer_id=layer_id,
            title=title,
            source=source,
            source_revision=revision,
            text=text,
            empty=not text.strip(),
        )
        for index, ((layer_id, title), (source, revision, text)) in enumerate(
            zip(_LAYERS, contents, strict=True)
        )
    )
    return FixtureContextPreview(
        test_only=True,
        project_id=project.project_id,
        config_revision=project.config_revision,
        layers=layers,
        ordering_notice=ORDERING_NOTICE,
        enforcement_notice=ENFORCEMENT_NOTICE,
        preflight=run_fixture_preflight(project, fixture_test_only=True),
    )


def run_fixture_preflight(
    project: ProjectDefinition, *, fixture_test_only: bool
) -> FixturePreflight:
    """Explicit PASS/FAIL checks with reasons; never raises for an unsupported configuration."""
    require_fixture_opt_in(fixture_test_only)
    if not isinstance(project, ProjectDefinition):
        raise ValueError("project must be a ProjectDefinition")
    checks = (
        _check_references(project),
        _check_enabled(project),
        _check_provider(project),
        _check_capabilities(),
        _check_catalogs(project),
    )
    return FixturePreflight(checks=checks)


def _task_text(goal: str, constraints: tuple[str, ...]) -> str:
    parts = [goal.strip()] if goal.strip() else []
    if constraints:
        parts.append("Constraints:\n" + "\n".join(f"- {item}" for item in constraints))
    return "\n".join(parts)


def _check_references(project: ProjectDefinition) -> FixturePreflightCheck:
    try:
        assemble_fixture_snapshot(
            project,
            snapshot_id=_PLACEHOLDER_SNAPSHOT_ID,
            created_at=_PLACEHOLDER_CREATED_AT,
            fixture_test_only=True,
        )
    except ValidationError as error:
        return _check("REFERENCE_VALIDATION", False, validation_reasons(error))
    return _check("REFERENCE_VALIDATION", True, "Snapshot references validate.")


def _check_enabled(project: ProjectDefinition) -> FixturePreflightCheck:
    reasons = enablement_reasons(project)
    if reasons:
        return _check("FIXTURE_ROLE_AGENT_ENABLED", False, "; ".join(reasons))
    return _check(
        "FIXTURE_ROLE_AGENT_ENABLED",
        True,
        f"Exactly the fixture Role {FIXTURE_ROLE_ID} and Agent {FIXTURE_AGENT_ID} are enabled "
        "and bound.",
    )


def _check_provider(project: ProjectDefinition) -> FixturePreflightCheck:
    fake = FakeProviderAdapter.identity.provider_id
    agent = fixture_agent(fixture_test_only=True)
    unknown = [item for item in project.enabled_agent_ids if item != FIXTURE_AGENT_ID]
    if unknown:
        return _check(
            "PROVIDER_IS_OFFLINE_FAKE",
            False,
            f"Agents outside the fixture catalog have no known offline provider: {unknown}",
        )
    if agent.provider_id != fake:
        return _check(
            "PROVIDER_IS_OFFLINE_FAKE", False, "the fixture Agent is not bound to the fake"
        )
    return _check("PROVIDER_IS_OFFLINE_FAKE", True, f"The Agent is bound to the offline {fake}.")


def _check_capabilities() -> FixturePreflightCheck:
    required = {
        FIXTURE_CAPABILITY_ID,
        *fixture_role(fixture_test_only=True).capability_ids,
        *fixture_agent(fixture_test_only=True).capability_ids,
    }
    missing = sorted(required - fixture_supported_capability_ids(fixture_test_only=True))
    if missing:
        return _check("REQUIRED_CAPABILITIES_SUPPORTED", False, f"unsupported: {missing}")
    return _check(
        "REQUIRED_CAPABILITIES_SUPPORTED",
        True,
        f"The offline fake supports {sorted(required)}.",
    )


def _check_catalogs(project: ProjectDefinition) -> FixturePreflightCheck:
    reasons = extension_reasons(project)
    if reasons:
        return _check("UNSUPPORTED_CATALOGS_ABSENT", False, "; ".join(reasons))
    return _check("UNSUPPORTED_CATALOGS_ABSENT", True, "No plugin, MCP server or skill is enabled.")


def _check(check_id: CheckId, passed: bool, reason: str) -> FixturePreflightCheck:
    return FixturePreflightCheck(
        check_id=check_id, status="PASS" if passed else "FAIL", reason=reason
    )


__all__ = [
    "ENFORCEMENT_NOTICE",
    "ORDERING_NOTICE",
    "FixtureContextLayer",
    "FixtureContextPreview",
    "FixturePreflight",
    "FixturePreflightCheck",
    "build_effective_context_preview",
    "run_fixture_preflight",
]
