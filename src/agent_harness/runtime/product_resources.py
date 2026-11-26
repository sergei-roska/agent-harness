"""Strict offline Product Runtime manifest and fixed resource path boundary."""

from __future__ import annotations

import hashlib
import json
import math
import os
import pwd
import sqlite3
import stat
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal, TypeVar, cast
from urllib.parse import quote

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, TypeAdapter, ValidationError

from agent_harness.contracts.common import OpaqueId
from agent_harness.contracts.providers import ProviderObservationEvidence, QuotaObservation
from agent_harness.contracts.runtime import RuntimeExecutionBasis
from agent_harness.core.developer_tools import DeveloperToolError, DeveloperToolPolicy
from agent_harness.core.product_runner import ProductRunner
from agent_harness.core.product_runner_types import QuotaReading
from agent_harness.core.workspaces import WorkspaceManager, WorkspaceSettings
from agent_harness.providers import FakeProviderAdapter
from agent_harness.providers.codex.client import ClientLimits
from agent_harness.providers.codex.identity import ADAPTER_ID, CLI_IDENTITY, PROVIDER_ID
from agent_harness.providers.codex.launch import ScopeSettings
from agent_harness.providers.codex.recovery_capsule import (
    ProfilePaths,
    RecoveryCapsuleV2,
    capture_recovery_capsule_v2,
    load_recovery_capsule,
    store_recovery_capsule,
    verify_capsule_physical_identities,
)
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
from agent_harness.state.sqlite_product_submissions import (
    _APPLICATION_ID as _SUBMISSIONS_APP_ID,
)
from agent_harness.state.sqlite_product_submissions import (
    _FORMAT_ID as _SUBMISSIONS_FORMAT_ID,
)
from agent_harness.state.sqlite_product_submissions import (
    _FORMAT_VERSION as _SUBMISSIONS_VERSION,
)
from agent_harness.state.sqlite_product_submissions import SQLiteProductSubmissionStore
from agent_harness.state.sqlite_product_task_cancellations import (
    _APPLICATION_ID as _TASK_CANCELLATIONS_APP_ID,
)
from agent_harness.state.sqlite_product_task_cancellations import (
    _FORMAT_ID as _TASK_CANCELLATIONS_FORMAT_ID,
)
from agent_harness.state.sqlite_product_task_cancellations import (
    _FORMAT_VERSION as _TASK_CANCELLATIONS_VERSION,
)
from agent_harness.state.sqlite_product_task_cancellations import (
    SQLiteProductTaskCancellationStore,
)
from agent_harness.state.sqlite_product_task_resumes import (
    _APPLICATION_ID as _TASK_RESUMES_APP_ID,
)
from agent_harness.state.sqlite_product_task_resumes import (
    _FORMAT_ID as _TASK_RESUMES_FORMAT_ID,
)
from agent_harness.state.sqlite_product_task_resumes import (
    _FORMAT_VERSION as _TASK_RESUMES_VERSION,
)
from agent_harness.state.sqlite_product_task_resumes import SQLiteProductTaskResumeStore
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
MAX_PROVIDER_RUNTIME_BYTES = 65536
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


class ProductProviderRuntimeConfigurationError(ProductResourceError):
    """The optional provider-runtime configuration is invalid or changed."""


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


def _reject_json_constant(value: str) -> object:
    raise ValueError(f"unsupported JSON constant: {value}")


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
class ProductProviderRuntimeSettings:
    """Validated explicit Codex process settings; this model grants no dispatch authority."""

    codex_binary: Path
    profiles_root: Path
    path: str
    busctl_binary: Path
    scope: ScopeSettings
    client_limits: ClientLimits
    developer_policies: tuple[DeveloperToolPolicy, ...] = ()


@dataclass(frozen=True)
class ProductProviderRuntimeObservation:
    """Immutable provider configuration observation pinned to exact bytes and file metadata."""

    settings: ProductProviderRuntimeSettings | None
    digest: str | None
    file_identity: tuple[int, int, int, int, int, int, int, int] | None

    @property
    def launch_digest(self) -> str:
        return self.digest if self.digest is not None else "ABSENT"


_PROVIDER_RUNTIME_FORMAT = "agent-harness-product-provider-runtime-v1"
_PROVIDER_RUNTIME_NAME = "product-provider-runtime.json"
# Owner files written before the CLI version pin was removed may still carry cli_version; its
# value is ignored and the file is never rewritten, so the digest and launch bindings stay valid.
_PROVIDER_RUNTIME_OPTIONAL_KEYS = {"cli_version", "developer_policies"}
_PROVIDER_RUNTIME_SETTING_KEYS = {
    "codex_binary",
    "profiles_root",
    "path",
    "busctl_binary",
    "scope",
    "client_limits",
}
_MAX_DEVELOPER_POLICIES = 32
_SCOPE_PATH_KEYS = ("systemd_run", "systemctl", "env_binary", "runtime_dir", "cgroup_root")
_SCOPE_STRING_KEYS = ("launcher_path",)
_SCOPE_DURATION_KEYS = (
    "command_timeout",
    "stop_timeout",
    "kill_wait",
    "join_timeout",
)
_CLIENT_DURATION_KEYS = (
    "default_call_timeout",
    "handshake_timeout",
    "server_request_timeout",
    "close_grace",
    "term_wait",
    "kill_wait",
    "exit_drain",
)
_CLIENT_INTEGER_BOUNDS = {
    "max_line_bytes": (1, 16 * 1024 * 1024),
    "stderr_ring_bytes": (1, 16 * 1024 * 1024),
    "max_buffered_notifications": (1, 4096),
    "max_pending_calls": (1, 4096),
    "max_abandoned_calls": (1, 4096),
    "max_concurrent_server_requests": (1, 256),
}


def _exact_object(value: object, expected: set[str], label: str) -> dict[str, object]:
    if type(value) is not dict:
        raise ProductProviderRuntimeConfigurationError(f"{label} must be an object")
    result = cast(dict[str, object], value)
    if set(result) != expected:
        raise ProductProviderRuntimeConfigurationError(f"{label} fields are invalid")
    return result


def _bounded_text(value: object, label: str) -> str:
    if (
        type(value) is not str
        or not value
        or not value.isascii()
        or len(value.encode("ascii")) > 4096
        or "\x00" in value
    ):
        raise ProductProviderRuntimeConfigurationError(f"{label} is invalid")
    return value


def _configuration_path(value: object, label: str) -> Path:
    text = _bounded_text(value, label)
    path = Path(text)
    if not path.is_absolute() or ".." in path.parts:
        raise ProductProviderRuntimeConfigurationError(f"{label} is invalid")
    return path


def _duration(value: object, label: str, *, poll_interval: bool = False) -> float:
    lower, upper = (0.001, 60.0) if poll_interval else (0.0, 3600.0)
    if type(value) not in (int, float):
        raise ProductProviderRuntimeConfigurationError(f"{label} is outside its bounds")
    numeric = cast(int | float, value)
    lower_ok = numeric >= lower if poll_interval else numeric > lower
    if not lower_ok or numeric > upper or not math.isfinite(numeric):
        raise ProductProviderRuntimeConfigurationError(f"{label} is outside its bounds")
    return float(numeric)


def _configuration_settings(value: object) -> ProductProviderRuntimeSettings:
    top = _exact_object(
        value,
        {"format", "provider_id", "settings"},
        "provider-runtime configuration",
    )
    if top["format"] != _PROVIDER_RUNTIME_FORMAT or top["provider_id"] != PROVIDER_ID:
        raise ProductProviderRuntimeConfigurationError("provider-runtime identity is invalid")
    settings_value = top["settings"]
    if type(settings_value) is not dict:
        raise ProductProviderRuntimeConfigurationError("settings must be an object")
    settings_keys = set(cast(dict[str, object], settings_value))
    allowed_keys = _PROVIDER_RUNTIME_SETTING_KEYS | _PROVIDER_RUNTIME_OPTIONAL_KEYS
    if not _PROVIDER_RUNTIME_SETTING_KEYS <= settings_keys <= allowed_keys:
        raise ProductProviderRuntimeConfigurationError("settings fields are invalid")
    raw = cast(dict[str, object], settings_value)
    # Resolved once here: launches, capsules and process use record this real path.
    codex_binary = Path(
        os.path.realpath(_configuration_path(raw["codex_binary"], "Codex executable"))
    )
    profiles_root = _configuration_path(raw["profiles_root"], "profiles root")
    app_server_path = _bounded_text(raw["path"], "app-server PATH")
    busctl_binary = _configuration_path(raw["busctl_binary"], "busctl executable")

    scope_keys = {
        *_SCOPE_PATH_KEYS,
        *_SCOPE_STRING_KEYS,
        *_SCOPE_DURATION_KEYS,
        "poll_interval",
    }
    scope_raw = _exact_object(raw["scope"], scope_keys, "scope settings")
    scope_paths = {
        key: _configuration_path(scope_raw[key], f"scope {key}") for key in _SCOPE_PATH_KEYS
    }
    launcher_path = _bounded_text(scope_raw["launcher_path"], "scope launcher PATH")
    scope_durations = {
        key: _duration(scope_raw[key], f"scope {key}") for key in _SCOPE_DURATION_KEYS
    }
    poll_interval = _duration(scope_raw["poll_interval"], "scope poll_interval", poll_interval=True)
    try:
        scope = ScopeSettings(
            systemd_run=scope_paths["systemd_run"],
            systemctl=scope_paths["systemctl"],
            env_binary=scope_paths["env_binary"],
            launcher_path=launcher_path,
            runtime_dir=scope_paths["runtime_dir"],
            cgroup_root=scope_paths["cgroup_root"],
            command_timeout=scope_durations["command_timeout"],
            stop_timeout=scope_durations["stop_timeout"],
            kill_wait=scope_durations["kill_wait"],
            join_timeout=scope_durations["join_timeout"],
            poll_interval=poll_interval,
        )
    except (TypeError, ValueError) as error:
        raise ProductProviderRuntimeConfigurationError("scope settings are invalid") from error

    client_keys = set(_CLIENT_INTEGER_BOUNDS) | set(_CLIENT_DURATION_KEYS)
    client_raw = _exact_object(raw["client_limits"], client_keys, "client limits")
    client_integers: dict[str, int] = {}
    for key, (minimum, maximum) in _CLIENT_INTEGER_BOUNDS.items():
        number = client_raw[key]
        if type(number) is not int or not minimum <= number <= maximum:
            raise ProductProviderRuntimeConfigurationError(f"client limit {key} is invalid")
        client_integers[key] = number
    if (
        client_integers["max_line_bytes"] * client_integers["max_buffered_notifications"]
        > 1024 * 1024 * 1024
    ):
        raise ProductProviderRuntimeConfigurationError(
            "client notification buffer exceeds its aggregate bound"
        )
    client_durations = {
        key: _duration(client_raw[key], f"client limit {key}") for key in _CLIENT_DURATION_KEYS
    }
    try:
        client_limits = ClientLimits(
            max_line_bytes=client_integers["max_line_bytes"],
            stderr_ring_bytes=client_integers["stderr_ring_bytes"],
            max_buffered_notifications=client_integers["max_buffered_notifications"],
            max_pending_calls=client_integers["max_pending_calls"],
            max_abandoned_calls=client_integers["max_abandoned_calls"],
            max_concurrent_server_requests=client_integers["max_concurrent_server_requests"],
            default_call_timeout=client_durations["default_call_timeout"],
            handshake_timeout=client_durations["handshake_timeout"],
            server_request_timeout=client_durations["server_request_timeout"],
            close_grace=client_durations["close_grace"],
            term_wait=client_durations["term_wait"],
            kill_wait=client_durations["kill_wait"],
            exit_drain=client_durations["exit_drain"],
        )
    except (TypeError, ValueError) as error:
        raise ProductProviderRuntimeConfigurationError("client limits are invalid") from error
    developer_policies = _developer_policies(raw.get("developer_policies", []))
    for policy in developer_policies:
        for command in policy.commands:
            if command.timeout_seconds >= client_limits.server_request_timeout:
                raise ProductProviderRuntimeConfigurationError(
                    f"Developer policy command {command.command_id} timeout_seconds "
                    "must be less than server_request_timeout"
                )
    return ProductProviderRuntimeSettings(
        codex_binary=codex_binary,
        profiles_root=profiles_root,
        path=app_server_path,
        busctl_binary=busctl_binary,
        scope=scope,
        client_limits=client_limits,
        developer_policies=developer_policies,
    )


def _developer_policies(value: object) -> tuple[DeveloperToolPolicy, ...]:
    if type(value) is not list or len(value) > _MAX_DEVELOPER_POLICIES:
        raise ProductProviderRuntimeConfigurationError(
            "Developer policy list is outside its bounds"
        )
    policies: list[DeveloperToolPolicy] = []
    for entry in value:
        if type(entry) is not dict:
            raise ProductProviderRuntimeConfigurationError("Developer policy entry is invalid")
        try:
            policy_json = json.dumps(
                entry,
                ensure_ascii=True,
                allow_nan=False,
                separators=(",", ":"),
                sort_keys=True,
            )
            policy = DeveloperToolPolicy.from_policy_json(policy_json)
        except (DeveloperToolError, TypeError, ValueError) as error:
            raise ProductProviderRuntimeConfigurationError(
                "Developer policy entry is invalid"
            ) from error
        policies.append(policy)
    keys = tuple((policy.project_id, policy.snapshot_id) for policy in policies)
    if len(keys) != len(set(keys)):
        raise ProductProviderRuntimeConfigurationError("Developer policy entries are duplicated")
    return tuple(policies)


def _provider_file_identity(info: os.stat_result) -> tuple[int, int, int, int, int, int, int, int]:
    return (
        info.st_dev,
        info.st_ino,
        info.st_uid,
        stat.S_IMODE(info.st_mode),
        info.st_nlink,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def _read_provider_runtime_file(
    root: Path, root_identity: tuple[int, int]
) -> tuple[bytes, tuple[int, int, int, int, int, int, int, int]] | None:
    if sys.platform != "linux" or not hasattr(os, "O_NOFOLLOW"):
        raise ProductProviderRuntimeConfigurationError("safe configuration reads are unavailable")
    descriptor: int | None = None
    root_descriptor: int | None = None
    try:
        if _safe_root(root) != root_identity:
            raise ProductResourcePathError("state root identity changed")
        root_descriptor = os.open(
            root,
            os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW,
        )
        root_opened = os.fstat(root_descriptor)
        if (root_opened.st_dev, root_opened.st_ino) != root_identity:
            raise ProductProviderRuntimeConfigurationError("state root changed during open")
        try:
            named = os.stat(
                _PROVIDER_RUNTIME_NAME,
                dir_fd=root_descriptor,
                follow_symlinks=False,
            )
        except FileNotFoundError:
            try:
                os.stat(_PROVIDER_RUNTIME_NAME, dir_fd=root_descriptor, follow_symlinks=False)
            except FileNotFoundError:
                if _safe_root(root) != root_identity:
                    raise ProductResourcePathError("state root identity changed")
                return None
            raise ProductProviderRuntimeConfigurationError(
                "provider-runtime configuration appeared during absence check"
            )
        flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
        descriptor = os.open(_PROVIDER_RUNTIME_NAME, flags, dir_fd=root_descriptor)
        opened = os.fstat(descriptor)
        expected_identity = _provider_file_identity(opened)
        if (
            not stat.S_ISREG(opened.st_mode)
            or opened.st_uid != os.getuid()
            or opened.st_mode & (stat.S_IWGRP | stat.S_IWOTH | stat.S_ISUID | stat.S_ISGID)
            or not opened.st_mode & stat.S_IRUSR
            or opened.st_nlink != 1
            or _provider_file_identity(named) != expected_identity
        ):
            raise ProductProviderRuntimeConfigurationError("configuration metadata is unsafe")
        if opened.st_size > MAX_PROVIDER_RUNTIME_BYTES:
            raise ProductProviderRuntimeConfigurationError("configuration exceeds its size limit")
        chunks = bytearray()
        while len(chunks) <= MAX_PROVIDER_RUNTIME_BYTES:
            block = os.read(
                descriptor,
                min(8192, MAX_PROVIDER_RUNTIME_BYTES + 1 - len(chunks)),
            )
            if not block:
                break
            chunks.extend(block)
        if len(chunks) > MAX_PROVIDER_RUNTIME_BYTES:
            raise ProductProviderRuntimeConfigurationError("configuration exceeds its size limit")
        final_named = os.stat(
            _PROVIDER_RUNTIME_NAME,
            dir_fd=root_descriptor,
            follow_symlinks=False,
        )
        after = os.fstat(descriptor)
        if (
            _provider_file_identity(final_named) != expected_identity
            or _provider_file_identity(after) != expected_identity
            or len(chunks) != after.st_size
            or _safe_root(root) != root_identity
        ):
            raise ProductProviderRuntimeConfigurationError("configuration changed during read")
        return bytes(chunks), expected_identity
    except (ProductResourceError, ProductProviderRuntimeConfigurationError):
        raise
    except FileNotFoundError as error:
        raise ProductProviderRuntimeConfigurationError(
            "configuration disappeared during read"
        ) from error
    except (OSError, RuntimeError, ValueError) as error:
        raise ProductProviderRuntimeConfigurationError(
            "configuration cannot be read safely"
        ) from error
    finally:
        if descriptor is not None:
            os.close(descriptor)
        if root_descriptor is not None:
            os.close(root_descriptor)


def parse_provider_runtime_payload(payload: bytes) -> ProductProviderRuntimeSettings:
    """Parse and validate provider-runtime configuration bytes exactly as the loader does."""
    try:
        raw = json.loads(
            payload.decode("utf-8", errors="strict"),
            object_pairs_hook=_pairs_without_duplicates,
            parse_constant=_reject_json_constant,
        )
        return _configuration_settings(raw)
    except (
        UnicodeDecodeError,
        json.JSONDecodeError,
        RecursionError,
        TypeError,
        ValueError,
    ) as error:
        raise ProductProviderRuntimeConfigurationError(
            "configuration content is invalid"
        ) from error


class ProductProviderRuntimeConfigurationLoader:
    """Reads the optional provider settings without creating or repairing the file."""

    def __init__(self, state_root: Path) -> None:
        if not isinstance(state_root, Path):
            raise ProductResourcePathError("state root must be a Path")
        self.state_root = state_root
        self._root_identity = _safe_root(state_root)

    def load(self) -> ProductProviderRuntimeObservation:
        result = _read_provider_runtime_file(self.state_root, self._root_identity)
        if result is None:
            return ProductProviderRuntimeObservation(None, None, None)
        payload, identity = result
        return ProductProviderRuntimeObservation(
            settings=parse_provider_runtime_payload(payload),
            digest=hashlib.sha256(payload).hexdigest(),
            file_identity=identity,
        )

    def revalidate(self, observation: ProductProviderRuntimeObservation) -> None:
        if not isinstance(observation, ProductProviderRuntimeObservation):
            raise ProductProviderRuntimeConfigurationError("configuration observation is invalid")
        current = self.load()
        if current != observation:
            raise ProductProviderRuntimeConfigurationError(
                "configuration identity or content changed"
            )


@dataclass(frozen=True)
class ProductProviderRuntimePolicyGrantReader:
    """Revalidate one pinned provider-settings observation before reading a policy digest."""

    loader: ProductProviderRuntimeConfigurationLoader
    observation: ProductProviderRuntimeObservation
    allowed_policy_keys: frozenset[tuple[str, str]] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.loader, ProductProviderRuntimeConfigurationLoader):
            raise TypeError("loader must be a ProductProviderRuntimeConfigurationLoader")
        if not isinstance(self.observation, ProductProviderRuntimeObservation):
            raise TypeError("observation must be a ProductProviderRuntimeObservation")
        if self.allowed_policy_keys is not None and (
            type(self.allowed_policy_keys) is not frozenset
            or any(
                not isinstance(key, tuple)
                or len(key) != 2
                or any(type(value) is not str for value in key)
                for key in self.allowed_policy_keys
            )
        ):
            raise TypeError("allowed policy keys must be an immutable pair set")

    def current_policy_sha256(self, project_id: str, snapshot_id: str) -> str | None:
        self.loader.revalidate(self.observation)
        current = self.loader.load()
        if current.digest != self.observation.digest or current.file_identity != (
            self.observation.file_identity
        ):
            raise ProductProviderRuntimeConfigurationError(
                "configuration identity or content changed"
            )

        def policy_digest(settings: ProductProviderRuntimeSettings | None) -> str | None:
            if settings is None:
                return None
            policy = next(
                (
                    item
                    for item in settings.developer_policies
                    if item.project_id == project_id and item.snapshot_id == snapshot_id
                ),
                None,
            )
            return None if policy is None else policy.sha256

        pinned_digest = policy_digest(self.observation.settings)
        current_digest = policy_digest(current.settings)
        if pinned_digest != current_digest:
            raise ProductProviderRuntimeConfigurationError(
                "pinned policy does not match provider settings"
            )
        if (
            self.allowed_policy_keys is not None
            and (
                project_id,
                snapshot_id,
            )
            not in self.allowed_policy_keys
        ):
            return None
        if current.settings is None:
            return None
        return current_digest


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
    product_submissions: Path
    product_task_resumes: Path
    product_task_cancellations: Path
    runner_locks: Path
    runner_quota_waits: Path
    runner_quota_observation_retries: Path
    projects: Path
    developer_tool_bindings: Path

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
        product_submissions=state_root / "product-submissions.sqlite",
        product_task_resumes=state_root / "product-task-resumes.sqlite",
        product_task_cancellations=state_root / "product-task-cancellations.sqlite",
        runner_locks=state_root / "runner-locks",
        runner_quota_waits=state_root / "runner-quota-waits",
        runner_quota_observation_retries=state_root / "runner-quota-observation-retries",
        projects=state_root / "projects",
        developer_tool_bindings=state_root / "developer-tool-bindings",
    )


def _developer_tool_bindings_identity(
    path: Path,
) -> tuple[int, int, int, int] | None:
    """Observe an optional fixed Developer ledger directory without creating it."""
    root_identity = _safe_root(path.parent)
    try:
        named = path.lstat()
    except FileNotFoundError:
        if _safe_root(path.parent) != root_identity:
            raise ProductResourcePathError("Developer binding parent identity changed")
        return None
    except OSError as error:
        raise ProductResourcePathError("Developer binding directory cannot be checked") from error
    if (
        not stat.S_ISDIR(named.st_mode)
        or named.st_uid != os.getuid()
        or stat.S_IMODE(named.st_mode) != 0o700
    ):
        raise ProductResourcePathError("Developer binding directory metadata is unsafe")
    descriptor: int | None = None
    try:
        descriptor = os.open(
            path,
            os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW,
        )
        opened = os.fstat(descriptor)
        current = path.lstat()
        identity = (opened.st_dev, opened.st_ino, opened.st_uid, stat.S_IMODE(opened.st_mode))
        if (
            not stat.S_ISDIR(opened.st_mode)
            or identity
            != (current.st_dev, current.st_ino, current.st_uid, stat.S_IMODE(current.st_mode))
            or (opened.st_dev, opened.st_ino) != (named.st_dev, named.st_ino)
            or opened.st_uid != os.getuid()
            or stat.S_IMODE(opened.st_mode) != 0o700
            or stat.S_IMODE(current.st_mode) != 0o700
            or _safe_root(path.parent) != root_identity
        ):
            raise ProductResourcePathError("Developer binding directory identity changed")
        return identity
    except ProductResourceError:
        raise
    except OSError as error:
        raise ProductResourcePathError(
            "Developer binding directory cannot be opened safely"
        ) from error
    finally:
        if descriptor is not None:
            os.close(descriptor)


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
    _StoreFormat(
        "product-submissions.sqlite",
        _SUBMISSIONS_APP_ID,
        _SUBMISSIONS_VERSION,
        _SUBMISSIONS_FORMAT_ID,
    ),
    _StoreFormat(
        "product-task-resumes.sqlite",
        _TASK_RESUMES_APP_ID,
        _TASK_RESUMES_VERSION,
        _TASK_RESUMES_FORMAT_ID,
    ),
    _StoreFormat(
        "product-task-cancellations.sqlite",
        _TASK_CANCELLATIONS_APP_ID,
        _TASK_CANCELLATIONS_VERSION,
        _TASK_CANCELLATIONS_FORMAT_ID,
    ),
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
    developer_binding_root_identity: tuple[int, int, int, int] | None
    database_identities: tuple[tuple[str, int, int], ...]
    directory_identities: tuple[tuple[str, int, int, int, int], ...]
    manifest_loader: ProductRuntimeManifestLoader
    manifest_observation: ProductManifestObservation
    provider_runtime_loader: ProductProviderRuntimeConfigurationLoader
    provider_runtime_observation: ProductProviderRuntimeObservation
    bindings: tuple[ProductProjectBinding, ...]
    workspace_managers: tuple[WorkspaceManager, ...]
    control: SQLiteRuntimeControlStore
    configuration: SQLiteConfigurationStore
    catalog: SQLiteProductCatalog
    tasks: SQLiteTaskStore
    execution: SQLiteExecutionStore
    invocations: SQLiteProviderInvocationStore
    artifacts: SQLiteArtifactContentStore
    submissions: SQLiteProductSubmissionStore
    task_resumes: SQLiteProductTaskResumeStore
    task_cancellations: SQLiteProductTaskCancellationStore

    def revalidate_manifest(self) -> None:
        self.manifest_loader.revalidate(self.manifest_observation)

    def revalidate_provider_runtime_configuration(self) -> None:
        self.provider_runtime_loader.revalidate(self.provider_runtime_observation)

    def validate(self) -> None:
        self.revalidate_manifest()
        self.revalidate_provider_runtime_configuration()
        self.validate_storage()

    def validate_storage(self) -> None:
        if (
            _developer_tool_bindings_identity(self.paths.developer_tool_bindings)
            != self.developer_binding_root_identity
        ):
            raise ProductResourcePathError("Developer binding directory identity changed")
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

    def capture_provider_recovery_capsule(self, generation: int) -> str | None:
        """Capture and immutably retain the selected Codex membership for one candidate."""
        observation = self.provider_runtime_observation
        settings = observation.settings
        if settings is None:
            return None
        if observation.digest is None:
            raise ProductResourceBindingError("provider-runtime observation has no exact digest")

        roles = self.catalog.list_roles()
        agents = self.catalog.list_agents()
        memberships: set[tuple[str, str]] = set()
        selected_profile_ids: set[str] = set()
        for requested in self.manifest_observation.manifest.projects:
            project = self.configuration.get_latest_project(requested.project_id)
            if project is None or requested.role_id not in project.enabled_role_ids:
                raise ProductResourceBindingError("Codex capsule Project or Role is not enabled")
            matching_roles = [
                item
                for item in roles
                if item.definition.role.role_id == requested.role_id
                and item.definition.status == "PRODUCT"
                and item.approval is not None
            ]
            if not matching_roles:
                raise ProductResourceBindingError(
                    "Codex capsule Role has no approved PRODUCT revision"
                )
            role = max(matching_roles, key=lambda item: item.definition.role.revision)
            eligible_agents = [
                item
                for item in agents
                if item.agent.agent_id in project.enabled_agent_ids
                and item.status == "PRODUCT"
                and item.agent.role_id == requested.role_id
                and item.agent.role_revision == role.definition.role.revision
                and item.agent.provider_id == PROVIDER_ID
            ]
            if not eligible_agents:
                continue
            candidate_ids = tuple(sorted(item.agent.agent_id for item in eligible_agents))
            try:
                resolved = self.catalog.resolve_enabled_set(candidate_ids)
            except Exception as error:
                raise ProductResourceBindingError(
                    "Codex capsule catalog membership is not valid"
                ) from error
            resolved_role = next(
                (
                    item
                    for item in resolved.roles
                    if item.definition.role.role_id == requested.role_id
                ),
                None,
            )
            resolved_agents = {item.agent.agent_id: item for item in resolved.agents}
            resolved_profiles = {item.profile.profile_id: item for item in resolved.profiles}
            if (
                resolved_role is None
                or resolved_role.definition.status != "PRODUCT"
                or resolved_role.approval is None
                or resolved_role.definition.role.revision != role.definition.role.revision
                or set(resolved_agents) != set(candidate_ids)
            ):
                raise ProductResourceBindingError(
                    "Codex capsule Role or Agent changed during catalog resolution"
                )
            for agent_id in candidate_ids:
                agent = resolved_agents[agent_id]
                if (
                    agent.status != "PRODUCT"
                    or agent.agent.provider_id != PROVIDER_ID
                    or agent.agent.role_id != requested.role_id
                    or agent.agent.role_revision != resolved_role.definition.role.revision
                ):
                    raise ProductResourceBindingError(
                        "Codex capsule Agent changed during catalog resolution"
                    )
                profile_id = agent.agent.profile_id
                profile = resolved_profiles.get(profile_id)
                if (
                    profile is None
                    or not profile.enabled
                    or profile.profile.provider_id != PROVIDER_ID
                    or profile.profiles_root_ref != str(settings.profiles_root)
                ):
                    raise ProductResourceBindingError(
                        "Codex capsule profile is disabled or bound to another provider root"
                    )
                memberships.add((requested.project_id, profile_id))
                selected_profile_ids.add(profile_id)
        if not memberships or not selected_profile_ids:
            raise ProductResourceBindingError(
                "provider-runtime settings require selected Codex profile membership"
            )

        profile_paths = tuple(
            ProfilePaths(
                profile_id,
                settings.profiles_root / profile_id,
                settings.profiles_root / profile_id / "codex",
                settings.profiles_root / profile_id / "home",
                settings.profiles_root / profile_id / "profile.lock",
            )
            for profile_id in sorted(selected_profile_ids)
        )
        try:
            username = pwd.getpwuid(os.getuid()).pw_name
            capsule = capture_recovery_capsule_v2(
                runtime_id=self.manifest_observation.manifest.runtime_id,
                candidate_generation=generation,
                adapter_identity=ADAPTER_ID,
                cli_identity=CLI_IDENTITY,
                codex_executable=settings.codex_binary,
                busctl_executable=settings.busctl_binary,
                profiles_root=settings.profiles_root,
                profiles=profile_paths,
                project_profiles=tuple(sorted(memberships)),
                runtime_uid=os.getuid(),
                runtime_username=username,
                scope=settings.scope,
                client=settings.client_limits,
                provider_runtime_digest=observation.digest,
                profile_scope_inventory_protocol=("cgroup-v2-codex-slice-directory-inventory-v1"),
            )
            verify_capsule_physical_identities(capsule)
            digest = store_recovery_capsule(
                self.invocations,
                self.manifest_observation.manifest.runtime_id,
                generation,
                capsule,
            )
            retained = load_recovery_capsule(
                self.invocations,
                self.manifest_observation.manifest.runtime_id,
                generation,
                expected_sha256=digest,
            )
            if retained != capsule:
                raise ProductResourceBindingError("retained recovery capsule differs from capture")
            verify_capsule_physical_identities(retained)
            return digest
        except ProductResourceError:
            raise
        except Exception as error:
            raise ProductResourceBindingError(
                "Codex recovery capsule capture or immutable retention failed"
            ) from error

    def validate_provider_recovery_capsule(
        self, generation: int, expected_digest: str | None
    ) -> None:
        self.revalidate_provider_runtime_configuration()
        if self.provider_runtime_observation.settings is None:
            if expected_digest is not None:
                raise ProductResourceBindingError("capsule digest exists without provider settings")
            return
        if expected_digest is None:
            raise ProductResourceBindingError("provider settings require a retained capsule")
        try:
            capsule = load_recovery_capsule(
                self.invocations,
                self.manifest_observation.manifest.runtime_id,
                generation,
                expected_sha256=expected_digest,
            )
        except Exception as error:
            raise ProductResourceBindingError(
                "retained recovery capsule is missing or invalid"
            ) from error
        if (
            not isinstance(capsule, RecoveryCapsuleV2)
            or capsule.provider_runtime_digest != self.provider_runtime_observation.digest
        ):
            raise ProductResourceBindingError("recovery capsule does not match provider settings")
        verify_capsule_physical_identities(capsule)

    def validate_retained_provider_recovery_capsule(
        self, generation: int, expected_digest: str | None
    ) -> None:
        """Validate prior-generation capsule bytes without consulting current settings."""
        if expected_digest is None:
            return
        try:
            capsule = load_recovery_capsule(
                self.invocations,
                self.manifest_observation.manifest.runtime_id,
                generation,
                expected_sha256=expected_digest,
            )
        except Exception as error:
            raise ProductResourceBindingError(
                "retained recovery capsule is missing or invalid"
            ) from error
        if not isinstance(capsule, RecoveryCapsuleV2):
            raise ProductResourceBindingError(
                "retained recovery capsule is missing or has an unsupported type"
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
            developer_binding_root_identity=self.developer_binding_root_identity,
        )


class ProductRuntimeResourceFactory:
    """Preflight and compose the offline-only Product Runtime from existing local files."""

    def __init__(
        self,
        state_root: Path,
        runtime_id: str,
        *,
        expected_provider_runtime_digest: str = "ABSENT",
        execution_basis: RuntimeExecutionBasis | None = None,
        allow_queue_only_agent_bindings: bool = False,
        allow_invocation_migrations: bool = True,
    ) -> None:
        self._state_root = state_root
        self._runtime_id = runtime_id
        if type(expected_provider_runtime_digest) is not str or (
            expected_provider_runtime_digest != "ABSENT"
            and (
                len(expected_provider_runtime_digest) != 64
                or any(
                    character not in "0123456789abcdef"
                    for character in expected_provider_runtime_digest
                )
            )
        ):
            raise ProductProviderRuntimeConfigurationError(
                "provider-runtime launch digest is invalid"
            )
        self._expected_provider_runtime_digest = expected_provider_runtime_digest
        if execution_basis is not None and execution_basis not in (
            "FIXED_FAKE_V1",
            "CODEX_PROCESS_BOUND_V1",
            "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1",
        ):
            raise ValueError("execution_basis is unsupported")
        self._execution_basis = execution_basis
        if type(allow_queue_only_agent_bindings) is not bool:
            raise ValueError("allow_queue_only_agent_bindings must be a bool")
        self._allow_queue_only_agent_bindings = allow_queue_only_agent_bindings
        if type(allow_invocation_migrations) is not bool:
            raise ValueError("allow_invocation_migrations must be a bool")
        self._allow_invocation_migrations = allow_invocation_migrations

    def open_existing(self) -> ProductRuntimeResources:
        loader = ProductRuntimeManifestLoader(self._state_root)
        observation = loader.load(self._runtime_id)
        provider_loader = ProductProviderRuntimeConfigurationLoader(self._state_root)
        provider_observation = provider_loader.load()
        if provider_observation.launch_digest != self._expected_provider_runtime_digest:
            raise ProductProviderRuntimeConfigurationError(
                "provider-runtime launch binding does not match the opened configuration"
            )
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

        if not self._allow_invocation_migrations and invocation_version != 4:
            raise ProductResourceStoreError(
                "Product invocation format requires an explicit Runtime migration"
            )

        project_ids = tuple(binding.project_id for binding in observation.manifest.projects)
        developer_binding_root_identity = _developer_tool_bindings_identity(
            paths.developer_tool_bindings
        )
        directory_identities = _check_resource_directories(paths, project_ids, allow_missing=False)
        _verify_pins(paths, root_identity, identities, project_ids, directory_identities)

        def construct(factory: Callable[[], _T]) -> _T:
            _verify_pins(paths, root_identity, identities, project_ids, directory_identities)
            if (
                _developer_tool_bindings_identity(paths.developer_tool_bindings)
                != developer_binding_root_identity
            ):
                raise ProductResourcePathError("Developer binding directory identity changed")
            try:
                return factory()
            finally:
                _verify_pins(paths, root_identity, identities, project_ids, directory_identities)
                if (
                    _developer_tool_bindings_identity(paths.developer_tool_bindings)
                    != developer_binding_root_identity
                ):
                    raise ProductResourcePathError("Developer binding directory identity changed")

        try:
            configuration = construct(lambda: SQLiteConfigurationStore(paths.configuration))
            catalog = construct(
                lambda: SQLiteProductCatalog(paths.product_catalog, test_only_opt_in=False)
            )
            execution = construct(lambda: SQLiteExecutionStore(paths.execution, configuration))
            control = construct(
                lambda: SQLiteRuntimeControlStore(
                    paths.runtime_control,
                    self._runtime_id,
                    mode="PRODUCT_DISPATCH",
                    existing_only=True,
                )
            )
            control_head = control.get_head()
            if control.mode != "PRODUCT_DISPATCH" or control_head.runtime_id != self._runtime_id:
                raise ProductResourceStoreError("Runtime control identity does not match")
            if self._execution_basis is not None:
                execution_basis = self._execution_basis
            elif control_head.owner is not None:
                execution_basis = control_head.owner.execution_basis or "FIXED_FAKE_V1"
            elif self._allow_queue_only_agent_bindings:
                execution_basis = None
            else:
                execution_basis = "FIXED_FAKE_V1"
            bindings_data = self._validate_bindings(
                observation, configuration, catalog, execution_basis=execution_basis
            )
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
            submissions = construct(lambda: SQLiteProductSubmissionStore(paths.product_submissions))
            task_resumes = construct(
                lambda: SQLiteProductTaskResumeStore(paths.product_task_resumes)
            )
            task_cancellations = construct(
                lambda: SQLiteProductTaskCancellationStore(paths.product_task_cancellations)
            )
            tasks = construct(
                lambda: SQLiteTaskStore(
                    paths.tasks,
                    configuration,
                    execution,
                    invocation_history=invocations,
                    content_store=artifacts,
                )
            )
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
            developer_binding_root_identity=developer_binding_root_identity,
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
            provider_runtime_loader=provider_loader,
            provider_runtime_observation=provider_observation,
            bindings=tuple(bindings),
            workspace_managers=tuple(workspace_managers),
            control=control,
            configuration=configuration,
            catalog=catalog,
            tasks=tasks,
            execution=execution,
            invocations=invocations,
            artifacts=artifacts,
            submissions=submissions,
            task_resumes=task_resumes,
            task_cancellations=task_cancellations,
        )
        resources.validate()
        return resources

    @staticmethod
    def _validate_bindings(
        observation: ProductManifestObservation,
        configuration: SQLiteConfigurationStore,
        catalog: SQLiteProductCatalog,
        *,
        execution_basis: RuntimeExecutionBasis | None,
    ) -> tuple[tuple[str, str, ProjectRepositoryRecord], ...]:
        if catalog.test_only_opt_in:
            raise ProductResourceBindingError("TEST_ONLY catalog opt-in is forbidden")
        stored_roles = catalog.list_roles()
        stored_agents = catalog.list_agents()
        if execution_basis == "FIXED_FAKE_V1":
            provider_ids = {FakeProviderAdapter.identity.provider_id}
        elif execution_basis is None:
            provider_ids = {FakeProviderAdapter.identity.provider_id, PROVIDER_ID}
        else:
            provider_ids = {PROVIDER_ID}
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
                and item.agent.provider_id in provider_ids
            )
            if not agent_ids:
                raise ProductResourceBindingError("Project has no eligible Agent for Runtime basis")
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
        "runner-quota-observation-retries": paths.runner_quota_observation_retries,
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
