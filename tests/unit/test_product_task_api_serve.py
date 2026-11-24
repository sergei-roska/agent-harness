from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import uvicorn

from agent_harness.control_plane import product_api, serve
from agent_harness.control_plane.product_api import (
    PinnedProductTaskSnapshotSelector,
    ProductTaskApiCompositionError,
    ProductTaskSnapshotBinding,
    ProductTaskSubmissionService,
)
from agent_harness.state.runtime_control import RuntimeControlHead


@dataclass(frozen=True)
class FakeLaunchBinding:
    provider_runtime_digest: str


class FakeResources:
    def __init__(self) -> None:
        self.bindings = (SimpleNamespace(project_id="project.alpha"),)
        self.validate_calls = 0

    def validate(self) -> None:
        self.validate_calls += 1


def test_snapshot_binding_selects_only_the_pinned_revision() -> None:
    binding = serve._product_snapshot_binding("project.alpha:2:snapshot.alpha")
    selector = PinnedProductTaskSnapshotSelector((binding,))

    assert selector.select_snapshot("project.alpha", 2) == "snapshot.alpha"
    assert selector.select_snapshot("project.alpha", 1) is None
    assert selector.select_snapshot("project.foreign", 2) is None


@pytest.mark.parametrize(
    "value",
    [
        "project.alpha:0:snapshot.alpha",
        "Project.alpha:1:snapshot.alpha",
        "project.alpha:1:snapshot:extra",
        "project.alpha:revision:snapshot.alpha",
    ],
)
def test_snapshot_binding_rejects_malformed_values(value: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        serve._product_snapshot_binding(value)


def test_snapshot_selector_rejects_duplicate_project_bindings() -> None:
    with pytest.raises(ValueError):
        PinnedProductTaskSnapshotSelector(
            (
                ProductTaskSnapshotBinding("project.alpha", 1, "snapshot.one"),
                ProductTaskSnapshotBinding("project.alpha", 2, "snapshot.two"),
            )
        )


def test_existing_composition_uses_pinned_resources_without_migration_or_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    resources = FakeResources()
    binding = FakeLaunchBinding("a" * 64)
    calls: dict[str, Any] = {}

    class FakeCommandService:
        def __init__(self, state_root: Path, runtime_id: str) -> None:
            calls["command"] = (state_root, runtime_id)
            calls["command_service"] = self

        def pin_launch_binding(self) -> FakeLaunchBinding:
            calls["pin_count"] = calls.get("pin_count", 0) + 1
            return binding

        def get_head(self) -> RuntimeControlHead:
            calls["head_reads"] = calls.get("head_reads", 0) + 1
            return RuntimeControlHead(
                runtime_id="runtime.local",
                revision=0,
                last_generation=0,
                recovery_only=False,
            )

    class FakeResourceFactory:
        def __init__(
            self,
            state_root: Path,
            runtime_id: str,
            *,
            expected_provider_runtime_digest: str,
            allow_queue_only_agent_bindings: bool,
            allow_invocation_migrations: bool,
        ) -> None:
            calls["factory"] = (
                state_root,
                runtime_id,
                expected_provider_runtime_digest,
                allow_queue_only_agent_bindings,
                allow_invocation_migrations,
            )

        def open_existing(self) -> FakeResources:
            calls["open_count"] = calls.get("open_count", 0) + 1
            return resources

    monkeypatch.setattr(
        "agent_harness.runtime.product_control.ProductRuntimeCommandService",
        FakeCommandService,
    )
    monkeypatch.setattr(
        "agent_harness.runtime.product_resources.ProductRuntimeResourceFactory",
        FakeResourceFactory,
    )
    selector = PinnedProductTaskSnapshotSelector(
        (ProductTaskSnapshotBinding("project.alpha", 1, "snapshot.alpha"),)
    )

    service = product_api.open_existing_product_task_submission_service(
        tmp_path, "runtime.local", snapshot_selector=selector
    )

    assert isinstance(service, ProductTaskSubmissionService)
    assert service._runtime_head_reader is calls["command_service"]
    assert service._expected_runtime_id == "runtime.local"
    assert calls["command"] == (tmp_path, "runtime.local")
    assert calls["factory"] == (tmp_path, "runtime.local", "a" * 64, True, False)
    assert calls["pin_count"] == 2
    assert calls["open_count"] == 1
    assert calls.get("head_reads", 0) == 0
    assert resources.validate_calls == 1
    status = service.runtime_status()
    assert status["runtime_id"] == "runtime.local"
    assert calls["head_reads"] == 1
    assert calls["pin_count"] == 2
    assert calls["open_count"] == 1
    assert resources.validate_calls == 3


def test_existing_composition_refuses_snapshot_binding_outside_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeCommandService:
        def __init__(self, _state_root: Path, _runtime_id: str) -> None:
            pass

        def pin_launch_binding(self) -> FakeLaunchBinding:
            return FakeLaunchBinding("b" * 64)

        def get_head(self) -> RuntimeControlHead:
            return RuntimeControlHead(
                runtime_id="runtime.local",
                revision=0,
                last_generation=0,
                recovery_only=False,
            )

    class FakeResourceFactory:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def open_existing(self) -> FakeResources:
            return FakeResources()

    monkeypatch.setattr(
        "agent_harness.runtime.product_control.ProductRuntimeCommandService",
        FakeCommandService,
    )
    monkeypatch.setattr(
        "agent_harness.runtime.product_resources.ProductRuntimeResourceFactory",
        FakeResourceFactory,
    )
    selector = PinnedProductTaskSnapshotSelector(
        (ProductTaskSnapshotBinding("project.foreign", 1, "snapshot.foreign"),)
    )

    with pytest.raises(ProductTaskApiCompositionError):
        product_api.open_existing_product_task_submission_service(
            tmp_path, "runtime.local", snapshot_selector=selector
        )


def test_serve_composes_explicit_product_mode_without_starting_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = object()
    captured: dict[str, Any] = {}

    def compose(
        state_root: Path,
        runtime_id: str,
        *,
        snapshot_selector: PinnedProductTaskSnapshotSelector,
    ) -> Any:
        captured["composition"] = (state_root, runtime_id, snapshot_selector)
        return service

    def run(application: Any, **options: Any) -> None:
        captured["app"] = application
        captured["run_options"] = options

    monkeypatch.setattr(serve, "open_existing_product_task_submission_service", compose)
    monkeypatch.setattr(uvicorn, "run", run)

    result = serve.main(
        [
            "--port",
            "8767",
            "--product-state-root",
            str(tmp_path),
            "--product-runtime-id",
            "runtime.local",
            "--product-snapshot-binding",
            "project.alpha:1:snapshot.alpha",
        ]
    )

    assert result == 0
    assert captured["composition"][:2] == (tmp_path, "runtime.local")
    selector = captured["composition"][2]
    assert selector.select_snapshot("project.alpha", 1) == "snapshot.alpha"
    assert captured["app"].state.product_task_submission_service is service
    assert captured["run_options"] == {
        "host": "127.0.0.1",
        "port": 8767,
        "proxy_headers": False,
        "server_header": False,
    }
    assert not list(tmp_path.iterdir())


def test_product_cli_flags_require_a_root_runtime_id_and_snapshot_binding() -> None:
    with pytest.raises(SystemExit):
        serve.main(["--product-runtime-id", "runtime.local"])
    with pytest.raises(SystemExit):
        serve.main(["--product-state-root", "/tmp/product-root"])
    with pytest.raises(SystemExit):
        serve.main(
            [
                "--fixture-root",
                "/tmp/fixture-root",
                "--product-state-root",
                "/tmp/product-root",
                "--product-runtime-id",
                "runtime.local",
                "--product-snapshot-binding",
                "project.alpha:1:snapshot.alpha",
            ]
        )
