"""Explicit Product catalog settings access for an existing Product Runtime root."""

from __future__ import annotations

import os
import stat
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts.common import OpaqueId
from agent_harness.runtime.product_resources import (
    _STORE_FORMATS,
    ProductResourceError,
    _check_resource_directories,
    _preflight_file,
    _preflight_sqlite,
    _safe_root,
    _validate_companions,
    derive_product_runtime_paths,
)
from agent_harness.state.interfaces import SaveResult
from agent_harness.state.product_catalog import CatalogProfile, ProjectRepositoryRecord
from agent_harness.state.sqlite_product_catalog import SQLiteProductCatalog
from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore

_ID = TypeAdapter(OpaqueId)


class ProductRepositoryServiceError(Exception):
    """Base class for explicit Product repository operator failures."""


class ProductRepositoryServicePathError(ProductRepositoryServiceError):
    """The existing Product Runtime root is missing, unsafe, or mismatched."""


class ProductRepositoryServiceInvalidInput(ProductRepositoryServiceError):
    """A Product repository operator argument is invalid."""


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
            _validate_existing_root(paths.state_root, self._root_identity, self._runtime_id)
        except ProductRepositoryServiceError:
            raise
        except (ProductResourceError, OSError, RuntimeError, ValidationError, ValueError) as error:
            raise ProductRepositoryServicePathError(
                "Product Runtime root is unavailable"
            ) from error
        self._root = state_root
        self._catalog_path = paths.product_catalog

    def save_repository(
        self, record: ProjectRepositoryRecord, expected_settings_revision: int | None
    ) -> SaveResult:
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
        return catalog.put_repository(valid_record, expected_settings_revision)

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

    def _catalog(self) -> SQLiteProductCatalog:
        try:
            return SQLiteProductCatalog(self._catalog_path, existing_only=True)
        except (OSError, RuntimeError, ValueError) as error:
            raise ProductRepositoryServicePathError("Product catalog is unavailable") from error

    def _validate_existing_root(self, runtime_id: str) -> None:
        if _safe_root(self._root) != self._root_identity:
            raise ProductRepositoryServicePathError("Product Runtime root identity changed")
        paths = derive_product_runtime_paths(self._root)
        _validate_existing_root(paths.state_root, self._root_identity, runtime_id)


def _validate_existing_root(root: Path, root_identity: tuple[int, int], runtime_id: str) -> None:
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
    except ProductRepositoryServiceError:
        raise
    except (ProductResourceError, OSError, RuntimeError, ValueError) as error:
        raise ProductRepositoryServicePathError("Product Runtime root is unavailable") from error


__all__ = [
    "ProductRepositoryService",
    "ProductRepositoryServiceError",
    "ProductRepositoryServiceInvalidInput",
    "ProductRepositoryServicePathError",
]
