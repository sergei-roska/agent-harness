"""Strict offline Product Runtime manifest and fixed resource path boundary."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, TypeAdapter, ValidationError

from agent_harness.contracts.common import OpaqueId

MAX_MANIFEST_BYTES = 65536
_ID = TypeAdapter(OpaqueId)


def _json_array(value: object) -> tuple[object, ...]:
    if not isinstance(value, list):
        raise ValueError("projects must be a JSON array")
    return tuple(value)


class ProductResourceError(Exception):
    """Sanitized Product Runtime resource validation failure."""


class ProductManifestError(ProductResourceError):
    """The pre-provisioned Runtime manifest is invalid or changed."""


class ProductResourcePathError(ProductResourceError):
    """The dedicated Product Runtime state root is unsafe."""


class ProductManifestProject(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    project_id: OpaqueId
    role_id: OpaqueId


class ProductRuntimeManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    format: Literal["agent-harness-product-runtime-v1"]
    runtime_id: OpaqueId
    projects: Annotated[
        tuple[ProductManifestProject, ...],
        BeforeValidator(_json_array),
        Field(min_length=1, max_length=16),
    ]

    def model_post_init(self, __context: object) -> None:
        ids = tuple(binding.project_id for binding in self.projects)
        if len(ids) != len(set(ids)):
            raise ValueError("project IDs must be unique")


def _pairs_without_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _safe_root(root: Path) -> tuple[int, int]:
    try:
        if not root.is_absolute() or root.resolve(strict=True) != root:
            raise ProductResourcePathError("state root is not canonical")
        info = root.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
        ):
            raise ProductResourcePathError("state root metadata is unsafe")
        return info.st_dev, info.st_ino
    except ProductResourceError:
        raise
    except (OSError, RuntimeError, ValueError) as error:
        raise ProductResourcePathError("state root cannot be checked safely") from error


def _read_manifest(root: Path, root_identity: tuple[int, int]) -> tuple[bytes, tuple[int, int]]:
    if sys.platform != "linux" or not hasattr(os, "O_NOFOLLOW"):
        raise ProductManifestError("safe manifest reads are unavailable")
    path = root / "product-runtime.json"
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
    descriptor: int | None = None
    try:
        if _safe_root(root) != root_identity:
            raise ProductResourcePathError("state root identity changed")
        descriptor = os.open(path, flags)
        opened = os.fstat(descriptor)
        named = path.lstat()
        if (
            not stat.S_ISREG(opened.st_mode)
            or opened.st_uid != os.getuid()
            or opened.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
            or opened.st_nlink != 1
            or (opened.st_dev, opened.st_ino) != (named.st_dev, named.st_ino)
            or not stat.S_ISREG(named.st_mode)
            or named.st_uid != os.getuid()
            or named.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
            or named.st_nlink != 1
        ):
            raise ProductManifestError("manifest metadata is unsafe")
        if opened.st_size > MAX_MANIFEST_BYTES:
            raise ProductManifestError("manifest exceeds the size limit")
        before_signature = (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns)
        chunks = bytearray()
        while len(chunks) <= MAX_MANIFEST_BYTES:
            data = os.read(descriptor, min(8192, MAX_MANIFEST_BYTES + 1 - len(chunks)))
            if not data:
                break
            chunks.extend(data)
        if len(chunks) > MAX_MANIFEST_BYTES:
            raise ProductManifestError("manifest exceeds the size limit")
        final = path.lstat()
        after = os.fstat(descriptor)
        identity = opened.st_dev, opened.st_ino
        if (
            (final.st_dev, final.st_ino) != identity
            or (after.st_dev, after.st_ino) != identity
            or len(chunks) != after.st_size
            or before_signature != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
            or _safe_root(root) != root_identity
        ):
            raise ProductManifestError("manifest changed during read")
        return bytes(chunks), identity
    except ProductResourceError:
        raise
    except FileNotFoundError as error:
        raise ProductManifestError("manifest is missing") from error
    except (OSError, ValueError) as error:
        raise ProductManifestError("manifest cannot be read safely") from error
    finally:
        if descriptor is not None:
            try:
                os.close(descriptor)
            except OSError as error:
                raise ProductManifestError("manifest descriptor could not be closed") from error


@dataclass(frozen=True)
class ProductManifestObservation:
    manifest: ProductRuntimeManifest
    digest: str
    device: int
    inode: int


class ProductRuntimeManifestLoader:
    """Reads and pins an existing manifest without creating or repairing it."""

    def __init__(self, state_root: Path) -> None:
        if not isinstance(state_root, Path):
            raise ProductResourcePathError("state root must be a Path")
        self.state_root = state_root
        self._root_identity = _safe_root(state_root)

    def load(self, expected_runtime_id: str) -> ProductManifestObservation:
        try:
            expected = _ID.validate_python(expected_runtime_id)
        except (ValidationError, TypeError) as error:
            raise ProductManifestError("expected Runtime ID is invalid") from error
        payload, identity = _read_manifest(self.state_root, self._root_identity)
        try:
            decoded = payload.decode("utf-8", errors="strict")
            raw = json.loads(decoded, object_pairs_hook=_pairs_without_duplicates)
            manifest = ProductRuntimeManifest.model_validate(raw)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError, ValidationError) as error:
            raise ProductManifestError("manifest content is invalid") from error
        if manifest.runtime_id != expected:
            raise ProductManifestError("manifest Runtime ID does not match")
        return ProductManifestObservation(
            manifest=manifest,
            digest=hashlib.sha256(payload).hexdigest(),
            device=identity[0],
            inode=identity[1],
        )

    def revalidate(self, observation: ProductManifestObservation) -> None:
        if not isinstance(observation, ProductManifestObservation):
            raise ProductManifestError("manifest observation is invalid")
        payload, identity = _read_manifest(self.state_root, self._root_identity)
        if hashlib.sha256(payload).hexdigest() != observation.digest or identity != (
            observation.device,
            observation.inode,
        ):
            raise ProductManifestError("manifest identity or content changed")


@dataclass(frozen=True)
class ProductRuntimePaths:
    state_root: Path
    runtime_control: Path
    configuration: Path
    product_catalog: Path
    tasks: Path
    execution: Path
    invocations: Path
    artifacts: Path
    runner_locks: Path
    runner_quota_waits: Path
    projects: Path

    def project_workspace_root(self, project_id: str) -> Path:
        try:
            identifier = _ID.validate_python(project_id)
        except (ValidationError, TypeError) as error:
            raise ProductResourcePathError("Project ID is invalid") from error
        return self.projects / hashlib.sha256(identifier.encode("utf-8")).hexdigest()


def derive_product_runtime_paths(state_root: Path) -> ProductRuntimePaths:
    """Derive fixed resource paths only; this function performs no filesystem writes."""
    _safe_root(state_root)
    return ProductRuntimePaths(
        state_root=state_root,
        runtime_control=state_root / "runtime-control.sqlite",
        configuration=state_root / "configuration.sqlite",
        product_catalog=state_root / "product-catalog.sqlite",
        tasks=state_root / "tasks.sqlite",
        execution=state_root / "execution.sqlite",
        invocations=state_root / "invocations.sqlite",
        artifacts=state_root / "artifacts.sqlite",
        runner_locks=state_root / "runner-locks",
        runner_quota_waits=state_root / "runner-quota-waits",
        projects=state_root / "projects",
    )
