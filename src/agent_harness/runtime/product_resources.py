"""Strict offline Product Runtime manifest and fixed resource path boundary."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal, TypeVar
from urllib.parse import quote

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, TypeAdapter, ValidationError

from agent_harness.contracts.common import OpaqueId
from agent_harness.contracts.providers import ProviderObservationEvidence, QuotaObservation
from agent_harness.core.product_runner import ProductRunner
from agent_harness.core.product_runner_types import QuotaReading
from agent_harness.core.workspaces import WorkspaceManager, WorkspaceSettings
from agent_harness.providers import FakeProviderAdapter
from agent_harness.runtime.product_launch_binding import product_runtime_resource_digest
from agent_harness.runtime.product_scheduler import ProductProjectBinding
from agent_harness.state.product_catalog import ProjectRepositoryRecord
from agent_harness.state.sqlite_artifacts import (
    _APPLICATION_ID as _ARTIFACTS_APP_ID,
)
from agent_harness.state.sqlite_artifacts import (
    _FORMAT_ID as _ARTIFACTS_FORMAT_ID,
)
from agent_harness.state.sqlite_artifacts import (
    _FORMAT_VERSION as _ARTIFACTS_VERSION,
)
from agent_harness.state.sqlite_artifacts import (
    SQLiteArtifactContentStore,
)
from agent_harness.state.sqlite_configuration import (
    _FORMAT_APPLICATION_ID as _CONFIG_APP_ID,
)
from agent_harness.state.sqlite_configuration import (
    _FORMAT_ID as _CONFIG_FORMAT_ID,
)
from agent_harness.state.sqlite_configuration import (
    _FORMAT_VERSION as _CONFIG_VERSION,
)
from agent_harness.state.sqlite_configuration import (
    SQLiteConfigurationStore,
)
from agent_harness.state.sqlite_execution import (
    _APPLICATION_ID as _EXECUTION_APP_ID,
)
from agent_harness.state.sqlite_execution import (
    _FORMAT_ID as _EXECUTION_FORMAT_ID,
)
from agent_harness.state.sqlite_execution import (
    _FORMAT_VERSION as _EXECUTION_VERSION,
)
from agent_harness.state.sqlite_execution import (
    SQLiteExecutionStore,
)
from agent_harness.state.sqlite_invocations import (
    _APPLICATION_ID as _INVOCATIONS_APP_ID,
)
from agent_harness.state.sqlite_invocations import (
    _FORMAT_ID as _INVOCATIONS_FORMAT_ID,
)
from agent_harness.state.sqlite_invocations import (
    SQLiteProviderInvocationStore,
    migrate_provider_invocation_store_v2_to_v3,
    migrate_provider_invocation_store_v3_to_v4,
)
from agent_harness.state.sqlite_product_catalog import (
    _FORMAT_APPLICATION_ID as _CATALOG_APP_ID,
)
from agent_harness.state.sqlite_product_catalog import (
    _FORMAT_ID as _CATALOG_FORMAT_ID,
)
from agent_harness.state.sqlite_product_catalog import (
    _FORMAT_VERSION as _CATALOG_VERSION,
)
from agent_harness.state.sqlite_product_catalog import (
    SQLiteProductCatalog,
)
from agent_harness.state.sqlite_runtime_control import (
    _APPLICATION_ID as _CONTROL_APP_ID,
)
from agent_harness.state.sqlite_runtime_control import (
    _FORMAT_ID as _CONTROL_FORMAT_ID,
)
from agent_harness.state.sqlite_runtime_control import (
    _VERSION as _CONTROL_VERSION,
)
from agent_harness.state.sqlite_runtime_control import (
    SQLiteRuntimeControlStore,
)
from agent_harness.state.sqlite_tasks import (
    _APPLICATION_ID as _TASKS_APP_ID,
)
from agent_harness.state.sqlite_tasks import (
    _FORMAT_ID as _TASKS_FORMAT_ID,
)
from agent_harness.state.sqlite_tasks import (
    _FORMAT_VERSION as _TASKS_VERSION,
)
from agent_harness.state.sqlite_tasks import (
    SQLiteTaskStore,
)

MAX_MANIFEST_BYTES = 65536
_GIT_PATH = "/usr/bin:/bin"
_ID = TypeAdapter(OpaqueId)
_T = TypeVar("_T")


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


class ProductResourceStoreError(ProductResourceError):
    """A pre-provisioned Product Runtime database is missing or unsupported."""


class ProductResourceBindingError(ProductResourceError):
    """A manifest Project or Role cannot be bound to approved local resources."""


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


@dataclass(frozen=True)
class _StoreFormat:
    filename: str
    application_id: int
    version: int
    format_id: str


_STORE_FORMATS = (
    _StoreFormat("runtime-control.sqlite", _CONTROL_APP_ID, _CONTROL_VERSION, _CONTROL_FORMAT_ID),
    _StoreFormat("configuration.sqlite", _CONFIG_APP_ID, _CONFIG_VERSION, _CONFIG_FORMAT_ID),
    _StoreFormat("product-catalog.sqlite", _CATALOG_APP_ID, _CATALOG_VERSION, _CATALOG_FORMAT_ID),
    _StoreFormat("tasks.sqlite", _TASKS_APP_ID, _TASKS_VERSION, _TASKS_FORMAT_ID),
    _StoreFormat("execution.sqlite", _EXECUTION_APP_ID, _EXECUTION_VERSION, _EXECUTION_FORMAT_ID),
    _StoreFormat("invocations.sqlite", _INVOCATIONS_APP_ID, 4, _INVOCATIONS_FORMAT_ID),
    _StoreFormat("artifacts.sqlite", _ARTIFACTS_APP_ID, _ARTIFACTS_VERSION, _ARTIFACTS_FORMAT_ID),
)
_SQLITE_MAGIC = b"SQLite format 3\x00"
_SQLITE_HEADER_SIZE = 100
_SQLITE_COMPANIONS = ("-journal", "-wal", "-shm")


def _preflight_file(path: Path) -> tuple[int, int]:
    try:
        info = path.lstat()
    except FileNotFoundError as error:
        raise ProductResourceStoreError("a required Product Runtime database is missing") from error
    except OSError as error:
        raise ProductResourceStoreError("database metadata cannot be checked safely") from error
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o600
        or info.st_nlink != 1
    ):
        raise ProductResourceStoreError("database metadata is unsafe")
    return info.st_dev, info.st_ino


def _preflight_owner_lock(path: Path) -> tuple[int, int, int, int]:
    try:
        info = path.lstat()
    except OSError as error:
        raise ProductResourcePathError("owner lock metadata is unavailable") from error
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
        or info.st_nlink != 1
    ):
        raise ProductResourcePathError("owner lock metadata is unsafe")
    return info.st_dev, info.st_ino, info.st_uid, stat.S_IMODE(info.st_mode)


def _preflight_sqlite(
    path: Path,
    identity: tuple[int, int],
    store_format: _StoreFormat,
    runtime_id: str,
    *,
    accepted_versions: tuple[int, ...] = (),
) -> int:
    descriptor: int | None = None
    try:
        descriptor = os.open(
            path,
            os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0),
        )
        before = os.fstat(descriptor)
        header = bytearray()
        while len(header) < _SQLITE_HEADER_SIZE:
            data = os.read(descriptor, _SQLITE_HEADER_SIZE - len(header))
            if not data:
                break
            header.extend(data)
        named = path.lstat()
        after = os.fstat(descriptor)
        if (
            (before.st_dev, before.st_ino) != identity
            or (named.st_dev, named.st_ino) != identity
            or (after.st_dev, after.st_ino) != identity
            or not stat.S_ISREG(after.st_mode)
            or after.st_uid != os.getuid()
            or after.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
            or after.st_nlink != 1
            or len(header) != _SQLITE_HEADER_SIZE
            or bytes(header[:16]) != _SQLITE_MAGIC
            or int.from_bytes(header[60:64], "big")
            not in (accepted_versions or (store_format.version,))
            or int.from_bytes(header[68:72], "big") != store_format.application_id
        ):
            raise ProductResourceStoreError("database file format or identity is unsupported")
    except ProductResourceError:
        raise
    except OSError as error:
        raise ProductResourceStoreError("database cannot be opened safely") from error
    finally:
        if descriptor is not None:
            try:
                os.close(descriptor)
            except OSError as error:
                raise ProductResourceStoreError(
                    "database descriptor could not be closed"
                ) from error

    uri_path = quote(str(path), safe="/")
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(f"file:{uri_path}?mode=ro", uri=True, timeout=1.0)
        app_id = connection.execute("PRAGMA application_id").fetchone()[0]
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if (
            type(version) is not int
            or app_id != store_format.application_id
            or version not in (accepted_versions or (store_format.version,))
        ):
            raise ProductResourceStoreError("database format identity or version is unsupported")
        metadata = dict(connection.execute("SELECT key,value FROM metadata").fetchall())
        expected_metadata = {
            "format_id": store_format.format_id,
            "format_version": str(version),
        }
        if store_format.filename == "runtime-control.sqlite":
            expected_metadata.update(runtime_id=runtime_id, mode="PRODUCT_DISPATCH")
            row = connection.execute(
                "SELECT runtime_id FROM control_head WHERE singleton=1"
            ).fetchone()
            if row is None or row[0] != runtime_id:
                raise ProductResourceStoreError("Runtime control identity does not match")
        if metadata != expected_metadata:
            raise ProductResourceStoreError("database format metadata is unsupported")
    except ProductResourceError:
        raise
    except (sqlite3.DatabaseError, OSError, ValueError) as error:
        raise ProductResourceStoreError("database metadata cannot be verified safely") from error
    finally:
        if connection is not None:
            connection.close()
    if _preflight_file(path) != identity:
        raise ProductResourceStoreError("database identity changed during preflight")
    return version


def _validate_companions(root: Path) -> None:
    for store_format in _STORE_FORMATS:
        for suffix in _SQLITE_COMPANIONS:
            companion = root / f"{store_format.filename}{suffix}"
            try:
                info = companion.lstat()
            except FileNotFoundError:
                continue
            except OSError as error:
                raise ProductResourceStoreError("database companion is unsafe") from error
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
                or info.st_nlink != 1
            ):
                raise ProductResourceStoreError("database companion metadata is unsafe")


@dataclass(frozen=True)
class ProductRuntimeResources:
    """Existing-only Product stores and immutable per-Project runner bindings."""

    paths: ProductRuntimePaths
    root_device: int
    root_inode: int
    database_identities: tuple[tuple[str, int, int], ...]
    directory_identities: tuple[tuple[str, int, int, int, int], ...]
    manifest_loader: ProductRuntimeManifestLoader
    manifest_observation: ProductManifestObservation
    bindings: tuple[ProductProjectBinding, ...]
    workspace_managers: tuple[WorkspaceManager, ...]
    control: SQLiteRuntimeControlStore
    configuration: SQLiteConfigurationStore
    catalog: SQLiteProductCatalog
    tasks: SQLiteTaskStore
    execution: SQLiteExecutionStore
    invocations: SQLiteProviderInvocationStore
    artifacts: SQLiteArtifactContentStore

    def revalidate_manifest(self) -> None:
        self.manifest_loader.revalidate(self.manifest_observation)

    def validate(self) -> None:
        self.revalidate_manifest()
        self.validate_storage()

    def validate_storage(self) -> None:
        _verify_pins(
            self.paths,
            (self.root_device, self.root_inode),
            {name: (device, inode) for name, device, inode in self.database_identities},
            tuple(binding.project_id for binding in self.bindings),
            {
                name: (device, inode, owner, mode)
                for name, device, inode, owner, mode in self.directory_identities
            },
        )

    def fixed_resource_digest(self, owner_lock_identity: tuple[int, int, int, int]) -> str:
        project_ids = tuple(binding.project_id for binding in self.bindings)
        return product_runtime_resource_digest(
            runtime_id=self.manifest_observation.manifest.runtime_id,
            project_ids=project_ids,
            root_identity=(self.root_device, self.root_inode),
            manifest_identity=(
                self.manifest_observation.device,
                self.manifest_observation.inode,
                self.manifest_observation.digest,
            ),
            database_identities={
                name: (device, inode) for name, device, inode in self.database_identities
            },
            owner_lock_identity=owner_lock_identity,
            directory_identities={
                name: (device, inode, owner, mode)
                for name, device, inode, owner, mode in self.directory_identities
            },
        )


class ProductRuntimeResourceFactory:
    """Preflight and compose the offline-only Product Runtime from existing local files."""

    def __init__(self, state_root: Path, runtime_id: str) -> None:
        self._state_root = state_root
        self._runtime_id = runtime_id

    def open_existing(self) -> ProductRuntimeResources:
        loader = ProductRuntimeManifestLoader(self._state_root)
        observation = loader.load(self._runtime_id)
        paths = derive_product_runtime_paths(self._state_root)
        root_identity = _safe_root(self._state_root)

        identities: dict[str, tuple[int, int]] = {}
        for store_format in _STORE_FORMATS:
            path = paths.state_root / store_format.filename
            identities[store_format.filename] = _preflight_file(path)
        if len(set(identities.values())) != len(identities):
            raise ProductResourceStoreError("Product Runtime database paths alias one file")
        _validate_companions(paths.state_root)
        invocation_version = 0
        for store_format in _STORE_FORMATS:
            path = paths.state_root / store_format.filename
            version = _preflight_sqlite(
                path,
                identities[store_format.filename],
                store_format,
                self._runtime_id,
                accepted_versions=(2, 3, 4)
                if store_format.filename == "invocations.sqlite"
                else (),
            )
            if store_format.filename == "invocations.sqlite":
                invocation_version = version

        project_ids = tuple(binding.project_id for binding in observation.manifest.projects)
        directory_identities = _check_resource_directories(paths, project_ids, allow_missing=False)
        _verify_pins(paths, root_identity, identities, project_ids, directory_identities)

        def construct(factory: Callable[[], _T]) -> _T:
            _verify_pins(paths, root_identity, identities, project_ids, directory_identities)
            try:
                return factory()
            finally:
                _verify_pins(paths, root_identity, identities, project_ids, directory_identities)

        try:
            configuration = construct(lambda: SQLiteConfigurationStore(paths.configuration))
            catalog = construct(
                lambda: SQLiteProductCatalog(paths.product_catalog, test_only_opt_in=False)
            )
            execution = construct(lambda: SQLiteExecutionStore(paths.execution, configuration))
            bindings_data = self._validate_bindings(observation, configuration, catalog)
            if invocation_version == 2:
                construct(
                    lambda: migrate_provider_invocation_store_v2_to_v3(paths.invocations, execution)
                )
                invocation_format = next(
                    item for item in _STORE_FORMATS if item.filename == "invocations.sqlite"
                )
                _preflight_sqlite(
                    paths.invocations,
                    identities["invocations.sqlite"],
                    invocation_format,
                    self._runtime_id,
                    accepted_versions=(3,),
                )
                invocation_version = 3
            if invocation_version == 3:
                construct(
                    lambda: migrate_provider_invocation_store_v3_to_v4(paths.invocations, execution)
                )
                invocation_format = next(
                    item for item in _STORE_FORMATS if item.filename == "invocations.sqlite"
                )
                _preflight_sqlite(
                    paths.invocations,
                    identities["invocations.sqlite"],
                    invocation_format,
                    self._runtime_id,
                    accepted_versions=(4,),
                )
                invocation_version = 4
            invocations = construct(
                lambda: SQLiteProviderInvocationStore(
                    paths.invocations, execution, format_version=4
                )
            )
            artifacts = construct(lambda: SQLiteArtifactContentStore(paths.artifacts))
            tasks = construct(
                lambda: SQLiteTaskStore(
                    paths.tasks,
                    configuration,
                    execution,
                    invocation_history=invocations,
                    content_store=artifacts,
                )
            )
            control = construct(
                lambda: SQLiteRuntimeControlStore(
                    paths.runtime_control,
                    self._runtime_id,
                    mode="PRODUCT_DISPATCH",
                    existing_only=True,
                )
            )
            if (
                control.mode != "PRODUCT_DISPATCH"
                or control.get_head().runtime_id != self._runtime_id
            ):
                raise ProductResourceStoreError("Runtime control identity does not match")
        except ProductResourceError:
            raise
        except Exception as error:
            raise ProductResourceBindingError(
                "Product Runtime stores or bindings are invalid"
            ) from error

        bindings: list[ProductProjectBinding] = []
        workspace_managers: list[WorkspaceManager] = []
        workspace_settings = WorkspaceSettings(path=_GIT_PATH)
        for project_id, role_id, repository in bindings_data:
            workspaces = construct(
                lambda: WorkspaceManager(
                    paths.state_root,
                    repository.to_settings(),
                    workspace_settings,
                    project_namespace=project_id,
                    existing_only_directories=True,
                )
            )
            runner = construct(
                lambda: ProductRunner(
                    state_root=paths.state_root,
                    project_id=project_id,
                    role_id=role_id,
                    configuration_store=configuration,
                    execution_store=execution,
                    invocation_store=invocations,
                    content_store=artifacts,
                    task_store=tasks,
                    catalog=catalog,
                    workspaces=workspaces,
                    adapter_factory=lambda _context: FakeProviderAdapter(fixture_test_only=True),
                    quota_observer=_fake_quota_observer,
                    existing_only_directories=True,
                )
            )
            bindings.append(
                ProductProjectBinding(
                    project_id=project_id,
                    role_id=role_id,
                    task_store=tasks,
                    runner=runner,
                )
            )
            workspace_managers.append(workspaces)
        resources = ProductRuntimeResources(
            paths=paths,
            root_device=root_identity[0],
            root_inode=root_identity[1],
            database_identities=tuple(
                (name, identity[0], identity[1]) for name, identity in identities.items()
            ),
            directory_identities=tuple(
                (
                    name,
                    identity[0],
                    identity[1],
                    identity[2],
                    identity[3],
                )
                for name, identity in directory_identities.items()
            ),
            manifest_loader=loader,
            manifest_observation=observation,
            bindings=tuple(bindings),
            workspace_managers=tuple(workspace_managers),
            control=control,
            configuration=configuration,
            catalog=catalog,
            tasks=tasks,
            execution=execution,
            invocations=invocations,
            artifacts=artifacts,
        )
        resources.validate()
        return resources

    @staticmethod
    def _validate_bindings(
        observation: ProductManifestObservation,
        configuration: SQLiteConfigurationStore,
        catalog: SQLiteProductCatalog,
    ) -> tuple[tuple[str, str, ProjectRepositoryRecord], ...]:
        if catalog.test_only_opt_in:
            raise ProductResourceBindingError("TEST_ONLY catalog opt-in is forbidden")
        stored_roles = catalog.list_roles()
        stored_agents = catalog.list_agents()
        validated: list[tuple[str, str, ProjectRepositoryRecord]] = []
        for requested in observation.manifest.projects:
            project = configuration.get_latest_project(requested.project_id)
            if project is None or requested.role_id not in project.enabled_role_ids:
                raise ProductResourceBindingError("manifest Project or Role is not enabled")
            matching_roles = [
                role for role in stored_roles if role.definition.role.role_id == requested.role_id
            ]
            if not matching_roles:
                raise ProductResourceBindingError("manifest Role does not exist in the catalog")
            role = max(matching_roles, key=lambda item: item.definition.role.revision)
            if (
                role.definition.status != "PRODUCT"
                or role.approval is None
                or role.definition.role.role_id != requested.role_id
            ):
                raise ProductResourceBindingError(
                    "manifest Role is not an approved PRODUCT revision"
                )
            agent_ids = tuple(
                item.agent.agent_id
                for item in stored_agents
                if item.agent.agent_id in project.enabled_agent_ids
                and item.status == "PRODUCT"
                and item.agent.role_id == requested.role_id
                and item.agent.role_revision == role.definition.role.revision
                and item.agent.provider_id == FakeProviderAdapter.identity.provider_id
            )
            if not agent_ids:
                raise ProductResourceBindingError("Project has no eligible offline Role Agent")
            resolved = catalog.resolve_enabled_set(agent_ids)
            if not any(
                item.definition.role.role_id == requested.role_id
                and item.definition.role.revision == role.definition.role.revision
                and item.definition.status == "PRODUCT"
                and item.approval is not None
                for item in resolved.roles
            ):
                raise ProductResourceBindingError("Project Role approval is unavailable")
            if any(item.status != "PRODUCT" for item in resolved.agents):
                raise ProductResourceBindingError("Project Agent is not PRODUCT")
            repository = catalog.get_repository(requested.project_id)
            if repository is None or repository.project_id != requested.project_id:
                raise ProductResourceBindingError("Project repository settings are missing")
            validated.append((requested.project_id, requested.role_id, repository))
        return tuple(validated)


async def _fake_quota_observer(_profile_id: str) -> QuotaReading:
    now = datetime.now(UTC)
    evidence = ProviderObservationEvidence(
        source="TEST_FIXTURE",
        reference="offline Product Runtime fake quota observer",
        observed_at=now,
        test_only=True,
    )
    return QuotaReading(
        observation=QuotaObservation(
            availability="UNKNOWN",
            billing="UNKNOWN",
            observed_at=now,
            quota_evidence=evidence,
        )
    )


def _verify_pins(
    paths: ProductRuntimePaths,
    root_identity: tuple[int, int],
    identities: dict[str, tuple[int, int]],
    project_ids: tuple[str, ...] = (),
    directory_identities: dict[str, tuple[int, int, int, int]] | None = None,
) -> None:
    if _safe_root(paths.state_root) != root_identity:
        raise ProductResourcePathError("state root identity changed")
    for store_format in _STORE_FORMATS:
        name = store_format.filename
        if _preflight_file(paths.state_root / name) != identities.get(name):
            raise ProductResourceStoreError("database identity changed")
    _validate_companions(paths.state_root)
    _check_resource_directories(
        paths,
        project_ids,
        expected=directory_identities,
        allow_missing=directory_identities is None,
    )


def _resource_directory_paths(
    paths: ProductRuntimePaths, project_ids: tuple[str, ...]
) -> dict[str, Path]:
    directories = {
        "runner-locks": paths.runner_locks,
        "runner-quota-waits": paths.runner_quota_waits,
        "projects": paths.projects,
    }
    for project_id in project_ids:
        project_root = paths.project_workspace_root(project_id)
        project_name = str(project_root.relative_to(paths.state_root))
        directories[project_name] = project_root
        for child in ("workspaces", "workspace-records", "git-home"):
            directories[f"{project_name}/{child}"] = project_root / child
        directories[f"runner-locks/{project_id}"] = paths.runner_locks / project_id
    return directories


def _check_resource_directories(
    paths: ProductRuntimePaths,
    project_ids: tuple[str, ...],
    *,
    expected: dict[str, tuple[int, int, int, int]] | None = None,
    allow_missing: bool = True,
) -> dict[str, tuple[int, int, int, int]]:
    pins: dict[str, tuple[int, int, int, int]] = {}
    for name, path in _resource_directory_paths(paths, project_ids).items():
        try:
            info = path.lstat()
        except FileNotFoundError as error:
            if allow_missing:
                if expected is not None and name in expected:
                    raise ProductResourcePathError(
                        "Product Runtime directory disappeared"
                    ) from error
                continue
            raise ProductResourcePathError("Product Runtime directory is missing") from error
        except OSError as error:
            raise ProductResourcePathError("Product Runtime directory cannot be checked") from error
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o700
        ):
            raise ProductResourcePathError("Product Runtime directory metadata is unsupported")
        pin = (info.st_dev, info.st_ino, info.st_uid, stat.S_IMODE(info.st_mode))
        if expected is not None and expected.get(name) != pin:
            raise ProductResourcePathError("Product Runtime directory identity or metadata changed")
        pins[name] = pin
    if expected is not None and set(pins) != set(expected):
        raise ProductResourcePathError("Product Runtime directory set changed")
    return pins
