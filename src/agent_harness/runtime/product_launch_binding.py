"""Parent-pinned filesystem identities passed to one Product Runtime child."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts.common import OpaqueId
from agent_harness.contracts.runtime import RuntimeExecutionBasis

_MAX_IDENTITY_VALUE = 2**64 - 1
_OPAQUE_ID = TypeAdapter(OpaqueId)
_RESOURCE_FORMAT = "agent-harness-product-fixed-resource-v4"
_RESOURCE_FORMAT_WITH_DEVELOPER_BINDINGS = "agent-harness-product-fixed-resource-v5"
_STORE_NAMES = (
    "artifacts.sqlite",
    "configuration.sqlite",
    "execution.sqlite",
    "invocations.sqlite",
    "product-catalog.sqlite",
    "product-submissions.sqlite",
    "product-task-resumes.sqlite",
    "product-task-cancellations.sqlite",
    "runtime-control.sqlite",
    "tasks.sqlite",
)


@dataclass(frozen=True, slots=True)
class ProductRuntimeLaunchBinding:
    """Bounded Product resource and optional provider-config pins for child startup."""

    root_device: int
    root_inode: int
    manifest_device: int
    manifest_inode: int
    manifest_sha256: str
    control_device: int
    control_inode: int
    resource_digest: str
    provider_runtime_digest: str = "ABSENT"
    execution_basis: RuntimeExecutionBasis | None = None

    def __post_init__(self) -> None:
        for value in (
            self.root_device,
            self.root_inode,
            self.manifest_device,
            self.manifest_inode,
            self.control_device,
            self.control_inode,
        ):
            if type(value) is not int or not 0 <= value <= _MAX_IDENTITY_VALUE:
                raise ValueError("launch binding identity is outside its supported bound")
        if (
            type(self.manifest_sha256) is not str
            or len(self.manifest_sha256) != 64
            or any(character not in "0123456789abcdef" for character in self.manifest_sha256)
        ):
            raise ValueError("launch binding manifest digest is invalid")
        _validate_digest(self.resource_digest, "fixed resource digest")
        if type(self.provider_runtime_digest) is not str:
            raise ValueError("provider-runtime digest is invalid")
        if self.provider_runtime_digest != "ABSENT":
            _validate_digest(self.provider_runtime_digest, "provider-runtime digest")
        if self.execution_basis not in (
            None,
            "FIXED_FAKE_V1",
            "CODEX_PROCESS_BOUND_V1",
            "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1",
        ):
            raise ValueError("execution basis is invalid")


def product_runtime_resource_digest(
    *,
    runtime_id: str,
    project_ids: Sequence[str],
    root_identity: tuple[int, int],
    manifest_identity: tuple[int, int, str],
    database_identities: Mapping[str, tuple[int, int]],
    owner_lock_identity: tuple[int, int, int, int],
    directory_identities: Mapping[str, tuple[int, int, int, int]],
    developer_binding_root_identity: tuple[int, int, int, int] | None = None,
) -> str:
    """Return the canonical digest of one fixed Product Runtime resource set."""
    _validate_opaque_id(runtime_id, "Runtime ID")
    projects = tuple(project_ids)
    if not 1 <= len(projects) <= 16 or len(projects) != len(set(projects)):
        raise ValueError("Project identity set is invalid")
    for project_id in projects:
        _validate_opaque_id(project_id, "Project ID")
    _validate_identity_pair(root_identity)
    _validate_identity_pair(manifest_identity[:2])
    _validate_digest(manifest_identity[2], "manifest digest")
    if set(database_identities) != set(_STORE_NAMES):
        raise ValueError("fixed database identity set is invalid")
    for identity in database_identities.values():
        _validate_identity_pair(identity)
    _validate_metadata_identity(owner_lock_identity)
    expected_directory_names = _fixed_directory_names(projects)
    if set(directory_identities) != expected_directory_names:
        raise ValueError("fixed directory identity set is invalid")
    for directory_identity in directory_identities.values():
        _validate_metadata_identity(directory_identity)
    if developer_binding_root_identity is not None:
        _validate_metadata_identity(developer_binding_root_identity)

    payload = {
        "binding_format": 4 if developer_binding_root_identity is None else 5,
        "directories": [
            _metadata_identity(name, directory_identities[name])
            for name in sorted(directory_identities)
        ],
        "format": (
            _RESOURCE_FORMAT
            if developer_binding_root_identity is None
            else _RESOURCE_FORMAT_WITH_DEVELOPER_BINDINGS
        ),
        "manifest": {
            "device": manifest_identity[0],
            "inode": manifest_identity[1],
            "sha256": manifest_identity[2],
        },
        "mode": "PRODUCT_DISPATCH",
        "owner_lock": _metadata_identity("runtime-owner.lock", owner_lock_identity),
        "projects": sorted(projects),
        "root": {"device": root_identity[0], "inode": root_identity[1]},
        "runtime_id": runtime_id,
        "stores": [
            {
                "device": database_identities[name][0],
                "inode": database_identities[name][1],
                "name": name,
            }
            for name in _STORE_NAMES
        ],
    }
    if developer_binding_root_identity is not None:
        payload["developer_tool_bindings"] = _metadata_identity(
            "developer-tool-bindings", developer_binding_root_identity
        )
    canonical = json.dumps(
        payload,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("ascii")
    return hashlib.sha256(canonical).hexdigest()


def _fixed_directory_names(project_ids: Sequence[str]) -> set[str]:
    names = {
        "runner-locks",
        "runner-quota-waits",
        "runner-quota-observation-retries",
        "projects",
    }
    for project_id in project_ids:
        project_hash = hashlib.sha256(project_id.encode("ascii")).hexdigest()
        root = f"projects/{project_hash}"
        names.add(root)
        names.update(f"{root}/{child}" for child in ("workspaces", "workspace-records", "git-home"))
        names.add(f"runner-locks/{project_id}")
    return names


def _validate_identity_pair(identity: tuple[int, int]) -> None:
    if (
        not isinstance(identity, tuple)
        or len(identity) != 2
        or any(
            type(value) is not int or not 0 <= value <= _MAX_IDENTITY_VALUE for value in identity
        )
    ):
        raise ValueError("filesystem identity is outside its supported bound")


def _validate_metadata_identity(identity: tuple[int, int, int, int]) -> None:
    if not isinstance(identity, tuple) or len(identity) != 4:
        raise ValueError("filesystem metadata identity is invalid")
    _validate_identity_pair(identity[:2])
    if (
        type(identity[2]) is not int
        or not 0 <= identity[2] <= _MAX_IDENTITY_VALUE
        or type(identity[3]) is not int
        or not 0 <= identity[3] <= 0o7777
    ):
        raise ValueError("filesystem owner or mode is invalid")


def _metadata_identity(name: str, identity: tuple[int, int, int, int]) -> dict[str, int | str]:
    return {
        "device": identity[0],
        "inode": identity[1],
        "mode": identity[3],
        "name": name,
        "owner": identity[2],
    }


def _validate_digest(value: str, label: str) -> None:
    if (
        type(value) is not str
        or len(value) != 64
        or any(character not in "0123456789abcdef" for character in value)
    ):
        raise ValueError(f"{label} is invalid")


def _validate_opaque_id(value: object, label: str) -> None:
    try:
        _OPAQUE_ID.validate_python(value)
    except (ValidationError, TypeError, ValueError) as error:
        raise ValueError(f"{label} is invalid") from error


__all__ = ["ProductRuntimeLaunchBinding", "product_runtime_resource_digest"]
