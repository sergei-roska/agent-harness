"""Queue-only Product Task HTTP submission API.

This router is separate from the fixture API. It requires an explicitly composed Product service
and only records immutable requests; Product owner delivery remains in the Runtime owner loop.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Protocol, cast

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, field_validator
from starlette.concurrency import run_in_threadpool

from agent_harness.contracts.common import NonBlankText, OpaqueId, PositiveRevision
from agent_harness.contracts.configuration import ConfigurationSnapshot, ProjectDefinition
from agent_harness.contracts.product_submission import ProductTaskSubmissionRequest
from agent_harness.core.product_snapshot import (
    PRODUCT_WORKSPACE_REF,
    ProductSnapshotError,
    require_product_snapshot,
)
from agent_harness.state.interfaces import StorageError
from agent_harness.state.product_catalog import ProductCatalog, SnapshotProvenance
from agent_harness.state.product_submissions import (
    ProductSubmissionConflict,
    ProductSubmissionInvalidInput,
    ProductSubmissionStoreFull,
    StoredProductSubmission,
)

_API_PREFIX = "/api/v1"

_ID = TypeAdapter(OpaqueId)
_REVISION = TypeAdapter(PositiveRevision)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class ProductTaskApiError(Exception):
    """A sanitized Product API error with a stable local response."""

    def __init__(self, status: int, code: str, message: str) -> None:
        self.status = status
        self.code = code
        self.message = message
        super().__init__(message)


class ProductTaskSnapshotSelector(Protocol):
    """Server-owned selection of one pre-existing snapshot for an exact Project revision."""

    def select_snapshot(self, project_id: str, project_revision: int) -> str | None: ...


@dataclass(frozen=True, slots=True)
class ProductTaskSnapshotBinding:
    """One operator-configured existing snapshot for the selected Project revision."""

    project_id: str
    project_revision: int
    snapshot_id: str

    def __post_init__(self) -> None:
        try:
            _ID.validate_python(self.project_id, strict=True)
            _REVISION.validate_python(self.project_revision, strict=True)
            _ID.validate_python(self.snapshot_id, strict=True)
        except (ValidationError, TypeError, ValueError) as error:
            raise ValueError("Product snapshot binding is invalid") from error


class PinnedProductTaskSnapshotSelector:
    """Immutable, server-owned snapshot selection for the lifetime of one API process."""

    def __init__(self, bindings: Sequence[ProductTaskSnapshotBinding]) -> None:
        if not isinstance(bindings, (tuple, list)) or not 1 <= len(bindings) <= 16:
            raise ValueError("Product snapshot bindings must contain 1 to 16 entries")
        by_revision: dict[tuple[str, int], str] = {}
        project_ids: set[str] = set()
        for binding in bindings:
            if not isinstance(binding, ProductTaskSnapshotBinding):
                raise ValueError("Product snapshot binding is invalid")
            if binding.project_id in project_ids:
                raise ValueError("each Product Project can have one snapshot binding")
            project_ids.add(binding.project_id)
            by_revision[(binding.project_id, binding.project_revision)] = binding.snapshot_id
        self._by_revision = MappingProxyType(by_revision)
        self._bindings = tuple(bindings)
        self.project_ids = frozenset(project_ids)

    @property
    def bindings(self) -> tuple[ProductTaskSnapshotBinding, ...]:
        return self._bindings

    def select_snapshot(self, project_id: str, project_revision: int) -> str | None:
        return self._by_revision.get((project_id, project_revision))


class _ProductTaskProjectBinding(Protocol):
    @property
    def project_id(self) -> str: ...

    @property
    def role_id(self) -> str: ...


class _ProductTaskConfiguration(Protocol):
    def get_latest_project(self, project_id: str) -> ProjectDefinition | None: ...

    def get_project_revision(self, project_id: str, revision: int) -> ProjectDefinition | None: ...

    def get_snapshot(self, project_id: str, snapshot_id: str) -> ConfigurationSnapshot | None: ...


class _ProductTaskCatalog(Protocol):
    def get_provenance(self, project_id: str, snapshot_id: str) -> SnapshotProvenance | None: ...

    def verify_provenance(self, provenance: SnapshotProvenance) -> None: ...


class _ProductTaskSubmissionStore(Protocol):
    def get_by_request(
        self, project_id: str, client_request_id: str
    ) -> StoredProductSubmission | None: ...

    def register(self, request_json: bytes, snapshot_id: str) -> StoredProductSubmission: ...


class _ProductTaskApiResources(Protocol):
    @property
    def configuration(self) -> _ProductTaskConfiguration: ...

    @property
    def catalog(self) -> _ProductTaskCatalog: ...

    @property
    def submissions(self) -> _ProductTaskSubmissionStore: ...

    @property
    def bindings(self) -> Sequence[_ProductTaskProjectBinding]: ...

    def validate(self) -> None: ...


class ProductTaskSubmissionBody(BaseModel):
    """Caller-controlled Task intent; Product identity and execution pins stay server-owned."""

    model_config = ConfigDict(extra="forbid")

    expected_project_revision: PositiveRevision
    goal: NonBlankText
    acceptance_criteria: tuple[NonBlankText, ...] = Field(min_length=1)
    constraints: tuple[NonBlankText, ...] = ()
    client_request_id: OpaqueId

    @field_validator("goal", mode="after")
    @classmethod
    def validate_goal_text(cls, value: str) -> str:
        if _CONTROL.search(value):
            raise ValueError("goal contains control characters")
        return value

    @field_validator("acceptance_criteria", "constraints", mode="after")
    @classmethod
    def validate_text_items(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if any(_CONTROL.search(value) for value in values):
            raise ValueError("text contains control characters")
        return values


class ProductTaskSubmissionService:
    """Validate and durably queue one Product request without creating a Task or dispatching."""

    def __init__(
        self,
        resources: _ProductTaskApiResources,
        *,
        snapshot_selector: ProductTaskSnapshotSelector,
    ) -> None:
        if not callable(getattr(resources, "validate", None)):
            raise ValueError("existing Product Runtime resources are required")
        if not callable(getattr(snapshot_selector, "select_snapshot", None)):
            raise ValueError("a server-owned Product snapshot selector is required")
        self._resources = resources
        self._snapshot_selector = snapshot_selector

    def submit(self, project_id: str, body: ProductTaskSubmissionBody) -> StoredProductSubmission:
        """Queue a validated request, resolving exact retries before current Project checks."""
        try:
            valid_project_id = _ID.validate_python(project_id, strict=True)
            request = ProductTaskSubmissionRequest(
                project_id=valid_project_id,
                client_request_id=body.client_request_id,
                expected_project_revision=body.expected_project_revision,
                goal=body.goal,
                acceptance_criteria=body.acceptance_criteria,
                constraints=body.constraints,
            )
        except (ValidationError, TypeError, ValueError) as error:
            raise ProductTaskApiError(
                422, "invalid_request", "the Product request is invalid"
            ) from error

        try:
            self._resources.validate()
            existing = self._resources.submissions.get_by_request(
                request.project_id, request.client_request_id
            )
        except Exception as error:
            raise _unavailable() from error

        if existing is not None:
            if existing.request.canonical_request_json != request.canonical_request_json:
                raise ProductTaskApiError(
                    409,
                    "submission_conflict",
                    "the Project request ID already contains different request data",
                )
            return existing

        try:
            project = self._resources.configuration.get_latest_project(request.project_id)
            if project is None:
                raise ProductTaskApiError(404, "not_found", "the Product Project was not found")
            if project.config_revision != request.expected_project_revision:
                raise ProductTaskApiError(
                    409, "revision_conflict", "the expected Project revision is stale"
                )
            exact_project = self._resources.configuration.get_project_revision(
                request.project_id, request.expected_project_revision
            )
            if exact_project is None or exact_project != project:
                raise ProductTaskApiError(
                    409, "revision_conflict", "the expected Project revision is unavailable"
                )

            binding = next(
                (
                    item
                    for item in self._resources.bindings
                    if item.project_id == request.project_id
                ),
                None,
            )
            if binding is None or binding.role_id not in project.enabled_role_ids:
                raise ProductTaskApiError(404, "not_found", "the Product Project was not found")

            snapshot_id = self._snapshot_selector.select_snapshot(
                request.project_id, request.expected_project_revision
            )
            if snapshot_id is None:
                raise ProductTaskApiError(
                    409,
                    "product_snapshot_unavailable",
                    "no accepted Product snapshot is available for this Project revision",
                )
            valid_snapshot_id = _ID.validate_python(snapshot_id, strict=True)
            snapshot = self._resources.configuration.get_snapshot(
                request.project_id, valid_snapshot_id
            )
            snapshot = self._validate_snapshot(snapshot, exact_project, binding.role_id)
        except ProductTaskApiError:
            raise
        except (StorageError, OSError) as error:
            raise _unavailable() from error
        except Exception as error:
            raise ProductTaskApiError(
                409,
                "product_configuration_unavailable",
                "the accepted Product configuration is unavailable",
            ) from error

        try:
            stored = self._resources.submissions.register(
                request.canonical_request_json.encode("ascii"), snapshot.snapshot_id
            )
            return stored
        except ProductSubmissionConflict as error:
            raise ProductTaskApiError(
                409,
                "submission_conflict",
                "the Project request ID already contains different request data",
            ) from error
        except (ProductSubmissionInvalidInput, ProductSubmissionStoreFull, StorageError) as error:
            raise _unavailable() from error
        except Exception as error:
            raise _unavailable() from error

    def _validate_snapshot(
        self,
        snapshot: ConfigurationSnapshot | None,
        project: ProjectDefinition,
        role_id: str,
    ) -> ConfigurationSnapshot:
        if (
            not isinstance(snapshot, ConfigurationSnapshot)
            or snapshot.project != project
            or snapshot.project.workspace_ref != PRODUCT_WORKSPACE_REF
            or role_id not in snapshot.project.enabled_role_ids
            or not any(role.role_id == role_id for role in snapshot.roles)
            or not any(agent.role_id == role_id for agent in snapshot.agents)
        ):
            raise ProductTaskApiError(
                409,
                "product_configuration_unavailable",
                "the accepted Product snapshot does not match this Project revision",
            )
        try:
            require_product_snapshot(cast(ProductCatalog, self._resources.catalog), snapshot)
        except ProductSnapshotError as error:
            raise ProductTaskApiError(
                409,
                "product_configuration_unavailable",
                "the accepted Product snapshot is not currently approved",
            ) from error
        return snapshot


class ProductTaskApiCompositionError(Exception):
    """Existing Product resources could not be composed for the queue-only API."""


def open_existing_product_task_submission_service(
    state_root: Path,
    runtime_id: str,
    *,
    snapshot_selector: PinnedProductTaskSnapshotSelector,
) -> ProductTaskSubmissionService:
    """Open pinned Product resources without Runtime startup or invocation-store migration."""
    from agent_harness.runtime.product_control import ProductRuntimeCommandService
    from agent_harness.runtime.product_resources import ProductRuntimeResourceFactory

    if not isinstance(state_root, Path):
        raise ProductTaskApiCompositionError("Product API state root is invalid")
    if not isinstance(snapshot_selector, PinnedProductTaskSnapshotSelector):
        raise ProductTaskApiCompositionError("Product API snapshot bindings are invalid")
    try:
        commands = ProductRuntimeCommandService(state_root, runtime_id)
        before = commands.pin_launch_binding()
        resources = ProductRuntimeResourceFactory(
            state_root,
            runtime_id,
            expected_provider_runtime_digest=before.provider_runtime_digest,
            allow_invocation_migrations=False,
        ).open_existing()
        resources.validate()
        after = commands.pin_launch_binding()
        if before != after:
            raise ValueError("Product Runtime resources changed during API composition")
        project_ids = {binding.project_id for binding in resources.bindings}
        if not snapshot_selector.project_ids.issubset(project_ids):
            raise ValueError("a snapshot binding names a Project outside the Product Runtime")
        return ProductTaskSubmissionService(resources, snapshot_selector=snapshot_selector)
    except Exception as error:
        raise ProductTaskApiCompositionError(
            "existing Product API resources are unavailable or changed"
        ) from error


def _unavailable() -> ProductTaskApiError:
    return ProductTaskApiError(
        503, "product_storage_unavailable", "the Product submission could not be recorded"
    )


def install_product_api(app: FastAPI, service: ProductTaskSubmissionService | None) -> None:
    """Install additive Product routes; fixture service data remains separately namespaced."""
    app.state.product_task_submission_service = service
    router = APIRouter(prefix=f"{_API_PREFIX}/product", tags=["product-api"])

    def _service(request: Request) -> ProductTaskSubmissionService:
        selected: ProductTaskSubmissionService | None = (
            request.app.state.product_task_submission_service
        )
        if selected is None:
            raise ProductTaskApiError(
                503, "product_api_not_configured", "the Product Task API is not configured"
            )
        return selected

    @router.post("/projects/{project_id}/tasks")
    async def submit_product_task(
        request: Request, project_id: str, body: ProductTaskSubmissionBody
    ) -> JSONResponse:
        stored = await run_in_threadpool(_service(request).submit, project_id, body)
        receipt = stored.receipt
        response: dict[str, Any] = {
            "task": {
                "project_id": receipt.project_id,
                "task_id": receipt.task_id,
                "client_request_id": receipt.client_request_id,
                "snapshot_id": receipt.snapshot_id,
                "delivery_state": receipt.delivery_state,
                "task_state": None,
                "task_revision": receipt.task_revision,
                "initial_run_id": receipt.initial_run_id,
                "recorded_at": receipt.recorded_at.isoformat().replace("+00:00", "Z"),
            },
        }
        return JSONResponse(
            response,
            status_code=202,
            headers={"Cache-Control": "no-store"},
        )

    app.include_router(router)

    @app.exception_handler(ProductTaskApiError)
    async def product_api_error(request: Request, error: ProductTaskApiError) -> JSONResponse:
        del request
        return JSONResponse(
            {"error": {"code": error.code, "message": error.message}},
            status_code=error.status,
            headers={"Cache-Control": "no-store"},
        )


__all__ = [
    "PinnedProductTaskSnapshotSelector",
    "ProductTaskApiCompositionError",
    "ProductTaskApiError",
    "ProductTaskSnapshotBinding",
    "ProductTaskSnapshotSelector",
    "ProductTaskSubmissionBody",
    "ProductTaskSubmissionService",
    "install_product_api",
    "open_existing_product_task_submission_service",
]
