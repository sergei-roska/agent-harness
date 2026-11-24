from __future__ import annotations

from pathlib import Path
from typing import cast

from agent_harness.core.developer_tools import DeveloperToolPolicy
from agent_harness.core.workspace_files import WorkspaceFilePolicy
from agent_harness.providers.codex.developer import DeveloperControlSettings
from agent_harness.runtime.product_generation import _offline_developer_control_settings
from agent_harness.runtime.product_live_composition import ProductLiveCodexComposition
from agent_harness.runtime.product_offline_composition import ProductOfflineComposition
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
