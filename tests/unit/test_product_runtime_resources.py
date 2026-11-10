from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from agent_harness.runtime.product_resources import (
    MAX_MANIFEST_BYTES,
    ProductManifestError,
    ProductResourcePathError,
    ProductRuntimeManifestLoader,
    derive_product_runtime_paths,
)


def manifest_bytes(**overrides: object) -> bytes:
    value: dict[str, object] = {
        "format": "agent-harness-product-runtime-v1",
        "runtime_id": "runtime.local",
        "projects": [{"project_id": "project.alpha", "role_id": "role.developer"}],
    }
    value.update(overrides)
    return json.dumps(value, separators=(",", ":")).encode("utf-8")


@pytest.fixture
def state_root(tmp_path: Path) -> Path:
    root = tmp_path / "runtime"
    root.mkdir(mode=0o700)
    root.chmod(0o700)
    return root


def write_manifest(root: Path, payload: bytes) -> Path:
    path = root / "product-runtime.json"
    path.write_bytes(payload)
    path.chmod(0o600)
    return path


def test_manifest_is_strict_and_pins_exact_bytes_and_identity(state_root: Path) -> None:
    path = write_manifest(state_root, manifest_bytes())
    loader = ProductRuntimeManifestLoader(state_root)
    observed = loader.load("runtime.local")
    assert observed.manifest.projects[0].project_id == "project.alpha"
    assert observed.digest
    assert observed.device == path.stat().st_dev
    assert observed.inode == path.stat().st_ino
    loader.revalidate(observed)
    path.write_bytes(manifest_bytes() + b" ")
    with pytest.raises(ProductManifestError):
        loader.revalidate(observed)


@pytest.mark.parametrize(
    "payload",
    [
        b'{"format":"agent-harness-product-runtime-v1","format":"agent-harness-product-runtime-v1","runtime_id":"runtime.local","projects":[{"project_id":"project.alpha","role_id":"role.dev"}]}',
        manifest_bytes(extra="no"),
        manifest_bytes(projects=[]),
        manifest_bytes(
            projects=[{"project_id": "project.alpha", "role_id": "role.dev", "path": "/tmp"}]
        ),
        manifest_bytes(projects=[{"project_id": "Bad", "role_id": "role.dev"}]),
        manifest_bytes(projects=[{"project_id": "project.alpha", "role_id": "bad role"}]),
        manifest_bytes(projects=[{"project_id": "project.alpha", "role_id": "role.dev"}] * 2),
        manifest_bytes(
            projects=[{"project_id": f"project.{i}", "role_id": "role.dev"} for i in range(17)]
        ),
        b"\xff",
    ],
)
def test_manifest_rejects_malformed_payloads(state_root: Path, payload: bytes) -> None:
    write_manifest(state_root, payload)
    with pytest.raises(ProductManifestError):
        ProductRuntimeManifestLoader(state_root).load("runtime.local")


def test_manifest_rejects_wrong_runtime_and_oversize(state_root: Path) -> None:
    path = write_manifest(state_root, manifest_bytes())
    loader = ProductRuntimeManifestLoader(state_root)
    with pytest.raises(ProductManifestError):
        loader.load("runtime.other")
    path.write_bytes(b" " * (MAX_MANIFEST_BYTES + 1))
    with pytest.raises(ProductManifestError):
        loader.load("runtime.local")


def test_manifest_detects_atomic_file_replacement(state_root: Path) -> None:
    path = write_manifest(state_root, manifest_bytes())
    loader = ProductRuntimeManifestLoader(state_root)
    observed = loader.load("runtime.local")
    replacement = state_root / "replacement"
    replacement.write_bytes(manifest_bytes())
    replacement.chmod(0o600)
    os.replace(replacement, path)
    with pytest.raises(ProductManifestError):
        loader.revalidate(observed)


def test_manifest_refuses_symlink_hardlink_and_unsafe_modes(state_root: Path) -> None:
    target = state_root / "target"
    target.write_bytes(manifest_bytes())
    target.chmod(0o600)
    (state_root / "product-runtime.json").symlink_to(target)
    with pytest.raises(ProductManifestError):
        ProductRuntimeManifestLoader(state_root).load("runtime.local")
    (state_root / "product-runtime.json").unlink()
    path = write_manifest(state_root, manifest_bytes())
    hardlink = state_root / "hardlink"
    os.link(path, hardlink)
    with pytest.raises(ProductManifestError):
        ProductRuntimeManifestLoader(state_root).load("runtime.local")
    hardlink.unlink()
    path.chmod(0o622)
    with pytest.raises(ProductManifestError):
        ProductRuntimeManifestLoader(state_root).load("runtime.local")


def test_loader_requires_existing_canonical_private_root(tmp_path: Path) -> None:
    unsafe = tmp_path / "unsafe"
    unsafe.mkdir(mode=0o777)
    unsafe.chmod(0o777)
    with pytest.raises(ProductResourcePathError):
        ProductRuntimeManifestLoader(unsafe)
    target = tmp_path / "target"
    target.mkdir(mode=0o700)
    link = tmp_path / "link"
    link.symlink_to(target)
    with pytest.raises(ProductResourcePathError):
        derive_product_runtime_paths(link)


def test_fixed_paths_are_derived_without_creating_stores(state_root: Path) -> None:
    paths = derive_product_runtime_paths(state_root)
    assert paths.runtime_control == state_root / "runtime-control.sqlite"
    assert paths.configuration == state_root / "configuration.sqlite"
    assert paths.product_catalog == state_root / "product-catalog.sqlite"
    assert paths.tasks == state_root / "tasks.sqlite"
    assert paths.execution == state_root / "execution.sqlite"
    assert paths.invocations == state_root / "invocations.sqlite"
    assert paths.artifacts == state_root / "artifacts.sqlite"
    assert paths.product_submissions == state_root / "product-submissions.sqlite"
    assert paths.product_task_resumes == state_root / "product-task-resumes.sqlite"
    assert paths.product_task_cancellations == state_root / "product-task-cancellations.sqlite"
    assert paths.runner_locks == state_root / "runner-locks"
    assert paths.runner_quota_waits == state_root / "runner-quota-waits"
    assert paths.runner_quota_observation_retries == state_root / "runner-quota-observation-retries"
    assert (
        paths.project_workspace_root("project.alpha")
        == paths.projects / hashlib.sha256(b"project.alpha").hexdigest()
    )
    assert list(state_root.iterdir()) == []
