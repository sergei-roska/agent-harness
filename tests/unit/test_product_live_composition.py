from __future__ import annotations

from pathlib import Path

import pytest

from agent_harness.runtime import product_owner_process
from agent_harness.runtime.product_live_composition import (
    PINNED_CODEX_BINARY,
    ProductLiveCodexComposition,
)
from agent_harness.runtime.product_offline_composition import prepare_fake_app_server
from agent_harness.runtime.product_process_controller import _selected_execution_basis
from agent_harness.runtime.product_startup import _composition_basis


def test_live_composition_refuses_fake_and_unpinned_binaries(tmp_path: Path) -> None:
    fake = tmp_path / "bin" / "codex"
    fake.parent.mkdir(mode=0o700)
    prepare_fake_app_server(fake)
    for candidate in (fake, tmp_path / "codex", Path("codex"), PINNED_CODEX_BINARY.parent):
        with pytest.raises(ValueError):
            ProductLiveCodexComposition.validate_binary(candidate)


def test_default_selection_stays_fixed_fake(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[object] = []

    def fake_main(argv: object, *, offline_composition: object) -> int:
        seen.append(offline_composition)
        return 0

    monkeypatch.setattr(product_owner_process, "_main", fake_main)
    assert product_owner_process.main([]) == 0
    assert seen == [None]
    assert _selected_execution_basis(None) == "FIXED_FAKE_V1"
    assert _composition_basis(None) is None
    live = ProductLiveCodexComposition()
    assert _composition_basis(live) == "CODEX_PROCESS_BOUND_V1"
