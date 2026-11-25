from __future__ import annotations

import os
from pathlib import Path

import pytest

from agent_harness.runtime import product_owner_process
from agent_harness.runtime.product_live_composition import (
    ProductLiveCodexComposition,
    resolve_codex_binary,
)
from agent_harness.runtime.product_offline_composition import prepare_fake_app_server
from agent_harness.runtime.product_process_controller import _selected_execution_basis
from agent_harness.runtime.product_startup import _composition_basis


def test_codex_binary_is_resolved_once_and_must_be_owned_and_not_writable(tmp_path: Path) -> None:
    real = tmp_path / "release" / "codex"
    real.parent.mkdir(mode=0o700)
    prepare_fake_app_server(real)
    link = tmp_path / "current"
    link.symlink_to(real)
    assert resolve_codex_binary(link) == Path(os.path.realpath(real))
    with pytest.raises(ValueError):
        ProductLiveCodexComposition.validate_binary(link)
    with pytest.raises(ValueError):
        resolve_codex_binary(Path("codex"))
    with pytest.raises(OSError):
        resolve_codex_binary(tmp_path / "missing")
    real.chmod(0o775)
    with pytest.raises(ValueError):
        resolve_codex_binary(link)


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
