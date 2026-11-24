from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from test_product_runtime_resource_factory import (
    PROJECTS,
    RUNTIME,
    _process_bound_start_inputs,
)

from agent_harness.core.developer_tools import DeveloperToolPolicy
from agent_harness.core.product_runner import ProductRunner
from agent_harness.core.workspace_files import WorkspaceFilePolicy
from agent_harness.providers.codex.developer import DeveloperControlSettings
from agent_harness.providers.codex.runner import CodexRunnerSettings
from agent_harness.runtime.product_generation import _offline_developer_control_settings
from agent_harness.runtime.product_live_composition import ProductLiveCodexComposition
from agent_harness.runtime.product_offline_composition import ProductOfflineComposition
from agent_harness.runtime.product_startup import start_product_runtime
from agent_harness.state.product_catalog import ProductCatalog


class _CatalogStub:
    def get_role(self, _role_id: str, _revision: int) -> None:
        return None

    def get_live_restrictions(self, _role_id: str, _revision: int, _profile_id: str) -> None:
        return None


def test_developer_controls_are_explicit_and_exclusive_to_offline_composition(
    tmp_path: Path,
) -> None:
    catalog = cast(ProductCatalog, _CatalogStub())
    assert _offline_developer_control_settings(ProductOfflineComposition(), catalog) is None
    assert _offline_developer_control_settings(ProductLiveCodexComposition(), catalog) is None

    binding_root = tmp_path / "developer-bindings"
    binding_root.mkdir(mode=0o700)
    policy = DeveloperToolPolicy(
        project_id="project.offline",
        snapshot_id="snapshot.offline",
        files=WorkspaceFilePolicy(),
    )
    composition = ProductOfflineComposition(
        _developer_binding_root=binding_root,
        _developer_policies=(policy,),
    )

    settings = _offline_developer_control_settings(composition, catalog)

    assert isinstance(settings, DeveloperControlSettings)
    assert settings.catalog is catalog
    assert settings.binding_root == binding_root
    assert settings.policies == (policy,)
    assert settings.policies[0].commands == ()
    with settings.open_bindings() as bindings:
        assert bindings.root == binding_root
    assert tuple(binding_root.iterdir()) == ()


def test_startup_wires_offline_developer_controls_without_dispatch(tmp_path: Path) -> None:
    root, command, provider_digest, launch_binding = _process_bound_start_inputs(tmp_path)
    snapshot_id = "snapshot.offline-developer-control"
    binding_root = tmp_path / "developer-bindings"
    binding_root.mkdir(mode=0o700)
    policy = DeveloperToolPolicy(
        project_id=PROJECTS[0],
        snapshot_id=snapshot_id,
        files=WorkspaceFilePolicy(),
    )
    offline_composition = ProductOfflineComposition(
        _developer_binding_root=binding_root,
        _developer_policies=(policy,),
    )

    generation = start_product_runtime(
        root,
        RUNTIME,
        command.command_id,
        expected_launch_binding=launch_binding,
        _offline_composition=offline_composition,
    )
    try:
        assert (
            _offline_developer_control_settings(
                ProductOfflineComposition(), generation.resources.catalog
            )
            is None
        )
        assert (
            _offline_developer_control_settings(
                ProductLiveCodexComposition(), generation.resources.catalog
            )
            is None
        )
        runner = cast(ProductRunner, generation.bindings[0].runner)
        factory = cast(Any, runner._adapter_factory)
        closure = factory.__closure__
        assert closure is not None
        closure_values = dict(
            zip(factory.__code__.co_freevars, (cell.cell_contents for cell in closure), strict=True)
        )
        codex_settings = closure_values["settings"]
        assert isinstance(codex_settings, CodexRunnerSettings)
        settings = codex_settings.developer_control
        assert settings is not None
        assert settings.catalog is generation.resources.catalog
        assert settings.binding_root == binding_root
        assert settings.policies == (policy,)
        assert tuple(binding_root.iterdir()) == ()
        assert offline_composition._retained_processes == {}
    finally:
        generation._owner_lock.close()
