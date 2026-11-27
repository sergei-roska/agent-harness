"""Explicit Product catalog settings access for an existing Product Runtime root."""

from __future__ import annotations

import ctypes
import errno
import hashlib
import json
import os
import secrets
import stat
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts import ConfigurationSnapshot, GlobalInstructionBundle
from agent_harness.contracts.common import OpaqueId
from agent_harness.core.developer_tools import DeveloperToolError, DeveloperToolPolicy
from agent_harness.core.product_snapshot import (
    ProductSnapshotBuild,
    build_product_snapshot,
    check_snapshot_provenance,
)
from agent_harness.providers.codex.identity import PROVIDER_ID
from agent_harness.providers.codex.recovery_capsule import capture_executable_identity
from agent_harness.runtime.product_resources import (
    _PROVIDER_RUNTIME_FORMAT,
    _STORE_FORMATS,
    MAX_MANIFEST_BYTES,
    MAX_PROVIDER_RUNTIME_BYTES,
    ProductManifestError,
    ProductProviderRuntimeConfigurationError,
    ProductProviderRuntimeConfigurationLoader,
    ProductProviderRuntimeSettings,
    ProductResourceError,
    ProductRuntimeManifest,
    ProductRuntimeManifestLoader,
    _check_resource_directories,
    _pairs_without_duplicates,
    _preflight_file,
    _preflight_sqlite,
    _read_manifest,
    _read_provider_runtime_file,
    _resource_directory_paths,
    _safe_root,
    _validate_companions,
    derive_product_runtime_paths,
    parse_provider_runtime_payload,
)
from agent_harness.state.interfaces import SaveResult
from agent_harness.state.product_catalog import (
    CatalogAgent,
    CatalogProfile,
    ProductCatalogConflict,
    ProjectRepositoryRecord,
    SnapshotProvenance,
    StoredRole,
)
from agent_harness.state.sqlite_configuration import SQLiteConfigurationStore
from agent_harness.state.sqlite_product_catalog import SQLiteProductCatalog
from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore

_ID = TypeAdapter(OpaqueId)


class ProductRepositoryServiceError(Exception):
    """Base class for explicit Product repository operator failures."""


class ProductRepositoryServicePathError(ProductRepositoryServiceError):
    """The existing Product Runtime root is missing, unsafe, or mismatched."""


class ProductRepositoryServiceInvalidInput(ProductRepositoryServiceError):
    """A Product repository operator argument is invalid."""


class ProductSnapshotMissingProject(ProductRepositoryServiceError):
    """The requested Project does not exist in the existing Product root."""


class ProductProviderSettingsMissing(ProductRepositoryServiceError):
    """The Product root has no provider settings file yet."""


class ProductProviderSettingsRefused(ProductRepositoryServiceInvalidInput):
    """Provider settings were refused; `field` names the offending setting, never its value."""

    def __init__(self, message: str, field: str) -> None:
        super().__init__(message)
        self.field = field


class ProductRepositoryService:
    """Read or update catalog settings without composing Product Runtime resources."""

    def __init__(self, state_root: Path, runtime_id: str) -> None:
        if not isinstance(state_root, Path):
            raise ProductRepositoryServiceInvalidInput("state_root must be a pathlib.Path")
        try:
            self._runtime_id = _ID.validate_python(runtime_id, strict=True)
        except (TypeError, ValidationError) as error:
            raise ProductRepositoryServiceInvalidInput("runtime_id is invalid") from error
        try:
            paths = derive_product_runtime_paths(state_root)
            self._root_identity = _safe_root(state_root)
            self._store_identities = _validate_existing_root(
                paths.state_root, self._root_identity, self._runtime_id
            )
        except ProductRepositoryServiceError:
            raise
        except (ProductResourceError, OSError, RuntimeError, ValidationError, ValueError) as error:
            raise ProductRepositoryServicePathError(
                "Product Runtime root is unavailable"
            ) from error
        self._root = state_root
        self._catalog_path = paths.product_catalog
        self._configuration_path = paths.configuration

    def save_repository(
        self, record: ProjectRepositoryRecord, expected_settings_revision: int | None
    ) -> tuple[SaveResult, str]:
        """Save the repository settings, then ensure the Project directories (idempotent)."""
        if not isinstance(record, ProjectRepositoryRecord):
            raise ProductRepositoryServiceInvalidInput("repository record is invalid")
        try:
            valid_record = ProjectRepositoryRecord.model_validate(
                record.model_dump(mode="python", warnings=False)
            )
        except (ValidationError, ValueError, TypeError) as error:
            raise ProductRepositoryServiceInvalidInput("repository record is invalid") from error
        self._validate_existing_root(self._runtime_id)
        catalog = self._catalog()
        result = catalog.put_repository(valid_record, expected_settings_revision)
        # Idempotent, so an UNCHANGED retry also repairs or verifies the Project directories.
        return result, self.ensure_project_directories(valid_record.project_id)

    def ensure_project_directories(self, project_id: str) -> str:
        """Create or verify one Project's 0700 workspace and runner-lock directories.

        Returns "created" when anything was created and "verified" otherwise. An existing path
        that is not an owned 0700 directory is refused, never repaired.
        """
        try:
            valid_id = _ID.validate_python(project_id, strict=True)
        except (ValidationError, TypeError) as error:
            raise ProductRepositoryServiceInvalidInput("project_id is invalid") from error
        paths = derive_product_runtime_paths(self._root)
        fixed = _resource_directory_paths(paths, ())
        created = False
        try:
            # Insertion order puts each parent before its children.
            for name, path in _resource_directory_paths(paths, (valid_id,)).items():
                if name in fixed:
                    continue
                try:
                    os.mkdir(path, 0o700)
                except FileExistsError:
                    continue
                os.chmod(path, 0o700)
                created = True
            _check_resource_directories(paths, (valid_id,), allow_missing=False)
        except (ProductResourceError, OSError) as error:
            raise ProductRepositoryServicePathError(
                "Project directories could not be created or verified"
            ) from error
        return "created" if created else "verified"

    def save_agent(
        self, record: CatalogAgent, expected_previous_revision: int | None
    ) -> tuple[SaveResult, CatalogAgent]:
        """Put one catalog Agent with the catalog's revision CAS and read it back."""
        if not isinstance(record, CatalogAgent):
            raise ProductRepositoryServiceInvalidInput("agent record is invalid")
        try:
            valid_record = CatalogAgent.model_validate(
                record.model_dump(mode="python", warnings=False)
            )
        except (ValidationError, ValueError, TypeError) as error:
            raise ProductRepositoryServiceInvalidInput("agent record is invalid") from error
        self._validate_existing_root(self._runtime_id)
        catalog = self._catalog()
        result = catalog.put_agent(valid_record, expected_previous_revision)
        stored = catalog.get_agent(valid_record.agent.agent_id)
        if stored is None:
            raise ProductRepositoryServicePathError("saved Agent did not read back")
        return result, stored

    def enable_profile(self, profile_id: str) -> dict[str, Any]:
        """Enable a disabled Codex profile through the Product API's enable code path.

        Refused unless the credential is ELIGIBLE, while the profile is in use, and while the
        Product Runtime owner is active. Raises CodexProfileOperationRefused with a fixed code.
        """
        from agent_harness.control_plane.codex_profile_operations import (
            CodexProfileOperations,
            TerminalCommandLoginPort,
        )

        try:
            valid_id = _ID.validate_python(profile_id, strict=True)
        except (ValidationError, TypeError) as error:
            raise ProductRepositoryServiceInvalidInput("profile_id is invalid") from error
        self._validate_existing_root(self._runtime_id)
        paths = derive_product_runtime_paths(self._root)
        try:
            observation = ProductProviderRuntimeConfigurationLoader(self._root).load()
        except ProductProviderRuntimeConfigurationError as error:
            raise ProductRepositoryServicePathError(
                "Product provider settings are unavailable"
            ) from error
        resources = SimpleNamespace(
            catalog=self._catalog(), provider_runtime_observation=observation
        )
        operations = CodexProfileOperations(
            resources,
            runtime_head_reader=SQLiteRuntimeControlStore(
                paths.runtime_control,
                self._runtime_id,
                mode="PRODUCT_DISPATCH",
                existing_only=True,
            ),
            verifier_factory=None,
            login_port=TerminalCommandLoginPort(),
        )
        return operations.enable(valid_id)

    def save_provider_settings(self, settings: dict[str, Any]) -> dict[str, Any]:
        """Create product-provider-runtime.json from a settings object; never replaces it."""
        document: dict[str, Any] = {
            "format": _PROVIDER_RUNTIME_FORMAT,
            "provider_id": PROVIDER_ID,
            "settings": settings,
        }
        payload = _provider_payload(document)
        parsed = _checked_provider_settings(document, payload)
        self._validate_existing_root(self._runtime_id)
        digest = hashlib.sha256(payload).hexdigest()
        existing = self._provider_observation()
        if existing is not None:
            if existing.digest == digest:
                return _provider_result("unchanged", existing.digest, parsed)
            raise ProductCatalogConflict("different Product provider settings already exist")
        try:
            self._publish_file("product-provider-runtime.json", ".product-provider-", payload)
        except FileExistsError:
            raced = self._provider_observation()
            if raced is not None and raced.digest == digest:
                return _provider_result("unchanged", digest, parsed)
            raise ProductCatalogConflict(
                "different Product provider settings already exist"
            ) from None
        stored = self._provider_observation()
        if stored is None or stored.digest != digest:
            raise ProductRepositoryServicePathError("published provider settings did not verify")
        return _provider_result("created", digest, parsed)

    def read_provider_settings(self) -> dict[str, Any] | None:
        """Report digests for the existing provider settings and Developer policies."""
        self._validate_existing_root(self._runtime_id)
        current = self._read_provider_file()
        if current is None:
            return None
        payload, _ = current
        try:
            settings = parse_provider_runtime_payload(payload)
        except ProductProviderRuntimeConfigurationError as error:
            raise ProductRepositoryServicePathError(
                "existing provider settings are invalid or unsafe"
            ) from error
        return _provider_result("read", hashlib.sha256(payload).hexdigest(), settings)

    def add_developer_policy(
        self, policy: dict[str, Any], expected_settings_sha256: str
    ) -> dict[str, Any]:
        """Append one Developer policy for a new Project/snapshot pair, with digest CAS."""
        self._validate_existing_root(self._runtime_id)
        current = self._read_provider_file()
        if current is None:
            raise ProductProviderSettingsMissing("provider settings do not exist")
        payload, identity = current
        previous_digest = hashlib.sha256(payload).hexdigest()
        if previous_digest != expected_settings_sha256:
            raise ProductCatalogConflict("provider settings changed since the expected digest")
        try:
            existing_settings = parse_provider_runtime_payload(payload)
            document = json.loads(payload, object_pairs_hook=_pairs_without_duplicates)
            new_policy = DeveloperToolPolicy.from_policy_json(_canonical_json(policy))
        except (ProductProviderRuntimeConfigurationError, DeveloperToolError, ValueError) as error:
            raise ProductProviderSettingsRefused(
                "Developer policy or existing settings are invalid", "developer_policy"
            ) from error
        if any(
            item.project_id == new_policy.project_id and item.snapshot_id == new_policy.snapshot_id
            for item in existing_settings.developer_policies
        ):
            raise ProductCatalogConflict("a policy for this Project and snapshot already exists")
        settings = document["settings"]
        settings["developer_policies"] = [*settings.get("developer_policies", []), policy]
        new_payload = _provider_payload(document)
        parsed = _checked_provider_settings(document, new_payload)

        def unchanged_since_read() -> None:
            latest = self._read_provider_file()
            if latest is None or latest[1] != identity or latest[0] != payload:
                raise ProductCatalogConflict("provider settings changed during the update")

        self._publish_file(
            "product-provider-runtime.json",
            ".product-provider-",
            new_payload,
            replace_if=unchanged_since_read,
        )
        stored = self._provider_observation()
        new_digest = hashlib.sha256(new_payload).hexdigest()
        if stored is None or stored.digest != new_digest:
            raise ProductRepositoryServicePathError("updated provider settings did not verify")
        return {
            **_provider_result("added", new_digest, parsed),
            "previous_settings_sha256": previous_digest,
        }

    def _read_provider_file(self) -> tuple[bytes, tuple[int, ...]] | None:
        try:
            return _read_provider_runtime_file(self._root, self._root_identity)
        except ProductResourceError as error:
            raise ProductRepositoryServicePathError("provider settings are unsafe") from error

    def _provider_observation(self) -> Any:
        try:
            observation = ProductProviderRuntimeConfigurationLoader(self._root).load()
        except ProductProviderRuntimeConfigurationError as error:
            raise ProductRepositoryServicePathError(
                "existing provider settings are invalid or unsafe"
            ) from error
        return None if observation.settings is None else observation

    def save_staged_profile(
        self, record: CatalogProfile, expected_settings_revision: int | None
    ) -> SaveResult:
        valid_record = self._validate_staged_profile(record)
        self._validate_existing_root(self._runtime_id)
        return self._catalog().put_profile(valid_record, expected_settings_revision)

    def get_staged_profile(self, profile_id: str) -> CatalogProfile | None:
        try:
            valid_id = _ID.validate_python(profile_id, strict=True)
        except (ValidationError, TypeError) as error:
            raise ProductRepositoryServiceInvalidInput("profile_id is invalid") from error
        self._validate_existing_root(self._runtime_id)
        record = self._catalog().get_profile(valid_id)
        if record is None:
            return None
        self._validate_staged_profile(record)
        return record

    @staticmethod
    def _validate_staged_profile(record: CatalogProfile) -> CatalogProfile:
        if not isinstance(record, CatalogProfile):
            raise ProductRepositoryServiceInvalidInput("profile record is invalid")
        try:
            valid_record = CatalogProfile.model_validate(
                record.model_dump(mode="python", warnings=False)
            )
        except (ValidationError, ValueError, TypeError) as error:
            raise ProductRepositoryServiceInvalidInput("profile record is invalid") from error
        if (
            valid_record.enabled
            or valid_record.retired
            or valid_record.allow_credit_use
            or valid_record.profile.credential_ref is not None
            or valid_record.account_id_sha256 is not None
        ):
            raise ProductRepositoryServiceInvalidInput(
                "profile staging requires disabled no-credit/no-credential settings"
            )
        return valid_record

    def get_repository(self, project_id: str) -> ProjectRepositoryRecord | None:
        try:
            valid_id = _ID.validate_python(project_id, strict=True)
        except (ValidationError, TypeError) as error:
            raise ProductRepositoryServiceInvalidInput("project_id is invalid") from error
        self._validate_existing_root(self._runtime_id)
        return self._catalog().get_repository(valid_id)

    def save_manifest(self, manifest: ProductRuntimeManifest) -> str:
        valid_manifest = self._validate_manifest(manifest)
        payload = json.dumps(
            valid_manifest.model_dump(mode="json"),
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
            allow_nan=False,
        ).encode("ascii")
        if len(payload) > MAX_MANIFEST_BYTES:
            raise ProductRepositoryServiceInvalidInput("manifest exceeds the size limit")

        store_identities = self._validate_existing_root(self._runtime_id)
        existing = self._read_existing_manifest()
        if existing is not None:
            if existing[0] == payload:
                return "unchanged"
            raise ProductCatalogConflict("a different Product manifest already exists")

        configuration = SQLiteConfigurationStore(
            self._configuration_path,
            existing_only=True,
            read_only=True,
            expected_identity=store_identities["configuration.sqlite"],
        )
        catalog = self._catalog()
        self._validate_manifest_bindings(valid_manifest, configuration, catalog)
        try:
            self._publish_manifest(payload)
        except FileExistsError:
            existing = self._read_existing_manifest()
            if existing is not None and existing[0] == payload:
                return "unchanged"
            raise ProductCatalogConflict("a different Product manifest already exists") from None
        stored = self._read_existing_manifest()
        if stored is None or stored[0] != payload:
            raise ProductRepositoryServicePathError("published Product manifest did not verify")
        return "created"

    def get_manifest(self) -> ProductRuntimeManifest | None:
        self._validate_existing_root(self._runtime_id)
        existing = self._read_existing_manifest()
        return None if existing is None else existing[1]

    def build_snapshot(
        self,
        *,
        project_id: str,
        agent_ids: tuple[str, ...],
        global_instructions: GlobalInstructionBundle,
        snapshot_id: str,
        created_at: datetime,
        expected_developer_tool_policy_sha256: str | None = None,
    ) -> ProductSnapshotBuild:
        """Build one snapshot from already-enabled Product catalog records."""
        store_identities = self._validate_existing_root(self._runtime_id)
        read_configuration = SQLiteConfigurationStore(
            self._configuration_path,
            existing_only=True,
            read_only=True,
            expected_identity=store_identities["configuration.sqlite"],
        )
        if read_configuration.get_latest_project(project_id) is None:
            raise ProductSnapshotMissingProject("Project does not exist")
        developer_tool_policy: DeveloperToolPolicy | None = None
        if expected_developer_tool_policy_sha256 is not None:
            provider_loader = ProductProviderRuntimeConfigurationLoader(self._root)
            try:
                provider_observation = provider_loader.load()
            except ProductProviderRuntimeConfigurationError as error:
                raise ProductRepositoryServicePathError(
                    "Product provider settings are unavailable"
                ) from error
            settings = provider_observation.settings
            matching_policies = (
                ()
                if settings is None
                else tuple(
                    policy
                    for policy in settings.developer_policies
                    if policy.project_id == project_id and policy.snapshot_id == snapshot_id
                )
            )
            if (
                len(matching_policies) != 1
                or matching_policies[0].sha256 != expected_developer_tool_policy_sha256
            ):
                raise ProductCatalogConflict(
                    "expected Developer policy digest does not match exact Product settings"
                )
            developer_tool_policy = matching_policies[0]
            try:
                provider_loader.revalidate(provider_observation)
            except ProductProviderRuntimeConfigurationError as error:
                raise ProductRepositoryServicePathError(
                    "Product provider settings changed during snapshot preparation"
                ) from error
        configuration = SQLiteConfigurationStore(
            self._configuration_path,
            existing_only=True,
            expected_identity=store_identities["configuration.sqlite"],
        )
        try:
            return build_product_snapshot(
                self._catalog(),
                configuration,
                project_id=project_id,
                agent_ids=agent_ids,
                global_instructions=global_instructions,
                snapshot_id=snapshot_id,
                created_at=created_at,
                developer_tool_policy=developer_tool_policy,
            )
        except ValueError as error:
            raise ProductCatalogConflict(
                "Product snapshot inputs conflict with current Project"
            ) from error

    def get_verified_snapshot(
        self, project_id: str, snapshot_id: str
    ) -> tuple[ConfigurationSnapshot, SnapshotProvenance] | None:
        """Read a Product snapshot only when its exact catalog provenance verifies."""
        store_identities = self._validate_existing_root(self._runtime_id)
        configuration = SQLiteConfigurationStore(
            self._configuration_path,
            existing_only=True,
            read_only=True,
            expected_identity=store_identities["configuration.sqlite"],
        )
        snapshot = configuration.get_snapshot(project_id, snapshot_id)
        if snapshot is None:
            return None
        provenance = check_snapshot_provenance(self._catalog(), snapshot)
        return snapshot, provenance

    def _validate_manifest(self, manifest: ProductRuntimeManifest) -> ProductRuntimeManifest:
        if not isinstance(manifest, ProductRuntimeManifest):
            raise ProductRepositoryServiceInvalidInput("manifest is invalid")
        try:
            valid = ProductRuntimeManifest.model_validate(manifest.model_dump(mode="json"))
        except (ValidationError, TypeError, ValueError) as error:
            raise ProductRepositoryServiceInvalidInput("manifest is invalid") from error
        if valid.runtime_id != self._runtime_id:
            raise ProductRepositoryServiceInvalidInput("manifest Runtime ID does not match")
        return valid

    def _validate_manifest_bindings(
        self,
        manifest: ProductRuntimeManifest,
        configuration: SQLiteConfigurationStore,
        catalog: SQLiteProductCatalog,
    ) -> None:
        roles = catalog.list_roles()
        latest_roles: dict[str, StoredRole] = {}
        for candidate_role in roles:
            role_definition = candidate_role.definition.role
            previous = latest_roles.get(role_definition.role_id)
            if previous is None or role_definition.revision > previous.definition.role.revision:
                latest_roles[role_definition.role_id] = candidate_role
        for binding in manifest.projects:
            project = configuration.get_latest_project(binding.project_id)
            if project is None or binding.role_id not in project.enabled_role_ids:
                raise ProductRepositoryServiceInvalidInput(
                    "manifest Role must be enabled in its existing Project"
                )
            latest_role = latest_roles.get(binding.role_id)
            if (
                latest_role is None
                or latest_role.definition.status != "PRODUCT"
                or latest_role.approval is None
            ):
                raise ProductRepositoryServiceInvalidInput(
                    "manifest Role must have an approved PRODUCT revision"
                )

    def _read_existing_manifest(
        self,
    ) -> tuple[bytes, ProductRuntimeManifest] | None:
        path = self._root / "product-runtime.json"
        try:
            payload, _identity = _read_manifest(self._root, self._root_identity)
        except ProductManifestError as error:
            try:
                path.lstat()
            except FileNotFoundError:
                return None
            except OSError as metadata_error:
                raise ProductRepositoryServicePathError(
                    "Product manifest metadata is unavailable"
                ) from metadata_error
            raise ProductRepositoryServicePathError(
                "existing Product manifest is invalid or unsafe"
            ) from error
        try:
            observation = ProductRuntimeManifestLoader(self._root).load(self._runtime_id)
        except ProductManifestError as error:
            raise ProductRepositoryServicePathError(
                "existing Product manifest is invalid or unsafe"
            ) from error
        if hashlib.sha256(payload).hexdigest() != observation.digest:
            raise ProductRepositoryServicePathError("Product manifest changed during read")
        return payload, observation.manifest

    def _publish_manifest(self, payload: bytes) -> None:
        self._publish_file("product-runtime.json", ".product-runtime-", payload)

    def _publish_file(
        self, name: str, temp_prefix: str, payload: bytes, *, replace_if: Any = None
    ) -> None:
        """Publish one 0600 root file atomically; `replace_if` replaces instead of no-replace.

        When given, `replace_if` is called right before the rename and must raise to abort.
        """
        if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
            raise ProductRepositoryServicePathError(
                "atomic Product file publication is unavailable"
            )
        root_fd = -1
        temp_fd = -1
        temp_name = f"{temp_prefix}{secrets.token_hex(16)}.tmp"
        published = False
        try:
            root_fd = os.open(
                self._root,
                os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW,
            )
            root_info = os.fstat(root_fd)
            if (root_info.st_dev, root_info.st_ino) != self._root_identity:
                raise ProductRepositoryServicePathError("Product Runtime root identity changed")
            temp_fd = os.open(
                temp_name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | os.O_NOFOLLOW,
                0o600,
                dir_fd=root_fd,
            )
            os.fchmod(temp_fd, 0o600)
            temp_info = os.fstat(temp_fd)
            if (
                not stat.S_ISREG(temp_info.st_mode)
                or temp_info.st_uid != os.getuid()
                or stat.S_IMODE(temp_info.st_mode) != 0o600
                or temp_info.st_nlink != 1
            ):
                raise ProductRepositoryServicePathError("temporary file is unsafe")
            view = memoryview(payload)
            while view:
                written = os.write(temp_fd, view)
                if written <= 0:
                    raise OSError("file write made no progress")
                view = view[written:]
            os.fsync(temp_fd)
            os.close(temp_fd)
            temp_fd = -1
            if _safe_root(self._root) != self._root_identity:
                raise ProductRepositoryServicePathError("Product Runtime root identity changed")
            if replace_if is None:
                _rename_file_noreplace(root_fd, temp_name, name)
            else:
                replace_if()
                os.rename(temp_name, name, src_dir_fd=root_fd, dst_dir_fd=root_fd)
            published = True
            os.fsync(root_fd)
        except FileExistsError:
            raise
        except ProductRepositoryServiceError:
            raise
        except OSError as error:
            raise ProductRepositoryServicePathError(
                "Product file could not be published safely"
            ) from error
        finally:
            if temp_fd >= 0:
                os.close(temp_fd)
            if root_fd >= 0:
                if not published:
                    try:
                        os.unlink(temp_name, dir_fd=root_fd)
                    except FileNotFoundError:
                        pass
                os.close(root_fd)

    def preparation_status(
        self,
        project_id: str,
        profile_ids: tuple[str, ...] = (),
    ) -> dict[str, object]:
        """Report selected Product preparation facts without returning sensitive profile data."""
        try:
            valid_project_id = _ID.validate_python(project_id, strict=True)
            valid_profile_ids = tuple(
                _ID.validate_python(item, strict=True) for item in profile_ids
            )
        except (ValidationError, TypeError) as error:
            raise ProductRepositoryServiceInvalidInput(
                "preparation status IDs are invalid"
            ) from error
        if len(valid_profile_ids) != len(set(valid_profile_ids)):
            raise ProductRepositoryServiceInvalidInput("profile_ids must be unique")

        store_identities = self._validate_existing_root(self._runtime_id)
        configuration = SQLiteConfigurationStore(
            self._configuration_path,
            existing_only=True,
            read_only=True,
            expected_identity=store_identities["configuration.sqlite"],
        )
        catalog = self._catalog()
        project = configuration.get_latest_project(valid_project_id)
        repository = catalog.get_repository(valid_project_id)
        all_roles = catalog.list_roles()
        latest_roles: dict[str, StoredRole] = {}
        relevant_role_ids = set(() if project is None else project.enabled_role_ids)
        for stored_role in all_roles:
            role_definition = stored_role.definition.role
            if role_definition.role_id not in relevant_role_ids:
                continue
            previous = latest_roles.get(role_definition.role_id)
            if previous is None or role_definition.revision > previous.definition.role.revision:
                latest_roles[role_definition.role_id] = stored_role

        role_rows: list[dict[str, object]] = []
        for role_id in sorted(relevant_role_ids):
            latest_role = latest_roles.get(role_id)
            role_rows.append(
                {
                    "role_id": role_id,
                    "present": latest_role is not None,
                    "revision": (
                        None if latest_role is None else latest_role.definition.role.revision
                    ),
                    "status": None if latest_role is None else latest_role.definition.status,
                    "approved": None if latest_role is None else latest_role.approval is not None,
                    "approval_event_count": (
                        None if latest_role is None else latest_role.approval_event_count
                    ),
                }
            )

        agent_rows: list[dict[str, object]] = []
        requested_profile_ids = set(valid_profile_ids)
        if project is not None:
            for agent_id in project.enabled_agent_ids:
                agent = catalog.get_agent(agent_id)
                if agent is None:
                    agent_rows.append({"agent_id": agent_id, "present": False})
                    continue
                agent_definition = agent.agent
                requested_profile_ids.add(agent_definition.profile_id)
                pinned_role = catalog.get_role(
                    agent_definition.role_id, agent_definition.role_revision
                )
                agent_rows.append(
                    {
                        "agent_id": agent_id,
                        "present": True,
                        "revision": agent_definition.revision,
                        "status": agent.status,
                        "role_id": agent_definition.role_id,
                        "role_revision": agent_definition.role_revision,
                        "role_status": (
                            None if pinned_role is None else pinned_role.definition.status
                        ),
                        "role_approved": (
                            None if pinned_role is None else pinned_role.approval is not None
                        ),
                        "profile_id": agent_definition.profile_id,
                    }
                )

        profile_rows: list[dict[str, object]] = []
        for profile_id in sorted(requested_profile_ids):
            profile = catalog.get_profile(profile_id)
            profile_rows.append(
                {
                    "profile_id": profile_id,
                    "present": profile is not None,
                    "settings_revision": None if profile is None else profile.settings_revision,
                    "enabled": None if profile is None else profile.enabled,
                    "allow_credit_use": None if profile is None else profile.allow_credit_use,
                    "credential_reference_present": (
                        None if profile is None else profile.profile.credential_ref is not None
                    ),
                    "account_identity_hash_present": (
                        None if profile is None else profile.account_id_sha256 is not None
                    ),
                }
            )

        manifest_state = "UNKNOWN"
        manifest_project_roles: tuple[str, ...] = ()
        manifest_path = self._root / "product-runtime.json"
        try:
            observation = ProductRuntimeManifestLoader(self._root).load(self._runtime_id)
        except ProductManifestError:
            try:
                manifest_path.lstat()
            except FileNotFoundError:
                manifest_state = "MISSING"
            except OSError:
                manifest_state = "UNKNOWN"
            else:
                manifest_state = "INVALID_OR_UNSAFE"
        else:
            manifest_state = "VALID"
            manifest_project_roles = tuple(
                binding.role_id
                for binding in observation.manifest.projects
                if binding.project_id == valid_project_id
            )

        issues: list[str] = []
        if project is None:
            issues.append("project_missing")
        if repository is None:
            issues.append("repository_settings_missing")
        if project is not None and not project.enabled_role_ids:
            issues.append("project_has_no_enabled_roles")
        if project is not None and not project.enabled_agent_ids:
            issues.append("project_has_no_enabled_agents")
        for role in role_rows:
            if not role["present"]:
                issues.append(f"role_missing:{role['role_id']}")
            elif role["status"] != "PRODUCT":
                issues.append(f"role_not_product:{role['role_id']}")
            elif role["approved"] is not True:
                issues.append(f"role_not_approved:{role['role_id']}")
        for agent_row in agent_rows:
            if not agent_row["present"]:
                issues.append(f"agent_missing:{agent_row['agent_id']}")
            elif agent_row["status"] != "PRODUCT":
                issues.append(f"agent_not_product:{agent_row['agent_id']}")
            elif agent_row["role_status"] != "PRODUCT":
                issues.append(f"agent_role_not_product:{agent_row['agent_id']}")
            elif agent_row["role_approved"] is not True:
                issues.append(f"agent_role_not_approved:{agent_row['agent_id']}")
            elif project is not None and agent_row["role_id"] not in project.enabled_role_ids:
                issues.append(f"agent_role_not_enabled:{agent_row['agent_id']}")
        for profile_row in profile_rows:
            if not profile_row["present"]:
                issues.append(f"profile_missing:{profile_row['profile_id']}")
            elif profile_row["enabled"] is not True:
                issues.append(f"profile_disabled:{profile_row['profile_id']}")
            elif profile_row["allow_credit_use"] is True:
                issues.append(f"profile_credit_use_enabled:{profile_row['profile_id']}")
            if profile_row["present"] and profile_row["account_identity_hash_present"] is not True:
                issues.append(f"profile_account_identity_unknown:{profile_row['profile_id']}")
        if manifest_state != "VALID":
            issues.append(f"manifest_{manifest_state.lower()}")
        elif project is not None and not manifest_project_roles:
            issues.append("manifest_project_binding_missing")
        elif project is not None and any(
            role_id not in project.enabled_role_ids for role_id in manifest_project_roles
        ):
            issues.append("manifest_role_not_enabled")

        return {
            "project_id": valid_project_id,
            "preparation_state": "INCOMPLETE" if issues else "NO_REPORTED_GAPS",
            "startup_readiness": "NOT_ASSESSED",
            "project": {
                "present": project is not None,
                "revision": None if project is None else project.config_revision,
                "enabled_role_ids": () if project is None else project.enabled_role_ids,
                "enabled_agent_ids": () if project is None else project.enabled_agent_ids,
            },
            "repository_settings_present": repository is not None,
            "roles": role_rows,
            "agents": agent_rows,
            "profiles": profile_rows,
            "snapshot_discovery": "NOT_CHECKED",
            "manifest": {
                "state": manifest_state,
                "project_role_ids": manifest_project_roles,
            },
            "issues": tuple(issues),
            "not_checked": (
                "Product Runtime startup validation",
                "profile home contents and existence",
                "authentication state or credential usability",
                "provider configuration or availability",
                "quota availability",
                "repository checkout state",
                "snapshot discovery",
            ),
        }

    def _catalog(self) -> SQLiteProductCatalog:
        try:
            return SQLiteProductCatalog(self._catalog_path, existing_only=True)
        except (OSError, RuntimeError, ValueError) as error:
            raise ProductRepositoryServicePathError("Product catalog is unavailable") from error

    def _validate_existing_root(self, runtime_id: str) -> dict[str, tuple[int, int]]:
        if _safe_root(self._root) != self._root_identity:
            raise ProductRepositoryServicePathError("Product Runtime root identity changed")
        paths = derive_product_runtime_paths(self._root)
        identities = _validate_existing_root(paths.state_root, self._root_identity, runtime_id)
        if identities != self._store_identities:
            raise ProductRepositoryServicePathError("Product Runtime store identity changed")
        return identities


def _validate_existing_root(
    root: Path, root_identity: tuple[int, int], runtime_id: str
) -> dict[str, tuple[int, int]]:
    try:
        paths = derive_product_runtime_paths(root)
        if _safe_root(root) != root_identity:
            raise ProductRepositoryServicePathError("Product Runtime root identity changed")
        identities: dict[str, tuple[int, int]] = {}
        for store_format in _STORE_FORMATS:
            path = root / store_format.filename
            identity = _preflight_file(path)
            _preflight_sqlite(path, identity, store_format, runtime_id)
            identities[store_format.filename] = identity
        if len(set(identities.values())) != len(identities):
            raise ProductRepositoryServicePathError("Product Runtime stores alias one file")
        _validate_companions(root)
        _check_resource_directories(paths, (), allow_missing=False)
        lock = root / "runtime-owner.lock"
        info = lock.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_nlink != 1
        ):
            raise ProductRepositoryServicePathError("Product Runtime owner lock is unsafe")
        control = SQLiteRuntimeControlStore(
            paths.runtime_control,
            runtime_id,
            mode="PRODUCT_DISPATCH",
            existing_only=True,
        )
        head = control.get_head()
        if head.runtime_id != runtime_id:
            raise ProductRepositoryServicePathError("Runtime identity does not match")
        return identities
    except ProductRepositoryServiceError:
        raise
    except (ProductResourceError, OSError, RuntimeError, ValueError) as error:
        raise ProductRepositoryServicePathError("Product Runtime root is unavailable") from error


def _canonical_json(value: object) -> str:
    try:
        return json.dumps(
            value, ensure_ascii=True, allow_nan=False, separators=(",", ":"), sort_keys=True
        )
    except (TypeError, ValueError) as error:
        raise ProductRepositoryServiceInvalidInput("request is not canonical JSON") from error


def _provider_payload(document: dict[str, Any]) -> bytes:
    try:
        payload = json.dumps(
            document, ensure_ascii=True, allow_nan=False, separators=(",", ":")
        ).encode("ascii")
    except (TypeError, ValueError) as error:
        raise ProductRepositoryServiceInvalidInput(
            "provider settings are not valid JSON"
        ) from error
    if len(payload) > MAX_PROVIDER_RUNTIME_BYTES:
        raise ProductRepositoryServiceInvalidInput("provider settings exceed the size limit")
    return payload


def _checked_provider_settings(
    document: dict[str, Any], payload: bytes
) -> ProductProviderRuntimeSettings:
    """Validate through the loader's parser, then apply the recovery-capsule executable rule."""
    try:
        settings = parse_provider_runtime_payload(payload)
    except ProductProviderRuntimeConfigurationError as error:
        raise ProductProviderSettingsRefused(
            "provider settings failed validation", "settings"
        ) from error
    raw = document["settings"]
    scope = settings.scope
    runtime_uid = os.getuid()
    # The loader resolves codex_binary and normalizes the other paths; require the written text
    # of the rest to be canonical already, as the capsule does.
    raw_scope = raw["scope"]
    for field, raw_value in (
        ("busctl_binary", raw["busctl_binary"]),
        *((f"scope.{key}", raw_scope[key]) for key in ("systemd_run", "systemctl", "env_binary")),
    ):
        if str(Path(raw_value)) != raw_value:
            raise ProductProviderSettingsRefused("executable path is not canonical", field)
    for field, path in (
        ("codex_binary", settings.codex_binary),
        ("busctl_binary", settings.busctl_binary),
        ("scope.systemd_run", scope.systemd_run),
        ("scope.systemctl", scope.systemctl),
        ("scope.env_binary", scope.env_binary),
    ):
        try:
            capture_executable_identity(path, runtime_uid)
        except (ValueError, OSError) as error:
            raise ProductProviderSettingsRefused(
                "executable would be refused by recovery capsule capture", field
            ) from error
    return settings


def _provider_result(
    result: str, digest: str, settings: ProductProviderRuntimeSettings
) -> dict[str, Any]:
    return {
        "result": result,
        "settings_sha256": digest,
        "developer_policies": [
            {
                "project_id": policy.project_id,
                "snapshot_id": policy.snapshot_id,
                "sha256": policy.sha256,
            }
            for policy in settings.developer_policies
        ],
    }


def _rename_file_noreplace(directory_fd: int, source: str, target: str) -> None:
    try:
        renameat2 = ctypes.CDLL(None, use_errno=True).renameat2
    except AttributeError as error:
        raise ProductRepositoryServicePathError(
            "atomic Product manifest publication is unavailable"
        ) from error
    renameat2.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    renameat2.restype = ctypes.c_int
    result = renameat2(
        directory_fd,
        os.fsencode(source),
        directory_fd,
        os.fsencode(target),
        1,
    )
    if result == 0:
        return
    error_number = ctypes.get_errno()
    if error_number == errno.EEXIST:
        raise FileExistsError(error_number, "Product manifest already exists", target)
    raise OSError(error_number, "atomic Product manifest publication failed")


__all__ = [
    "ProductRepositoryService",
    "ProductRepositoryServiceError",
    "ProductRepositoryServiceInvalidInput",
    "ProductRepositoryServicePathError",
    "ProductProviderSettingsMissing",
    "ProductProviderSettingsRefused",
]
