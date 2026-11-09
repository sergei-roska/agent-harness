"""Pure Product Task cancellation request contract for the local Product API."""

from __future__ import annotations

import hashlib
import json

from pydantic import model_validator

from agent_harness.contracts.common import ContractModel, OpaqueId

MAX_PRODUCT_TASK_CANCELLATION_REQUEST_BYTES = 512


class ProductTaskCancellationRequest(ContractModel):
    """Normalized cancellation intent and exact Task scope; not a Task outcome."""

    project_id: OpaqueId
    task_id: OpaqueId
    client_request_id: OpaqueId

    @model_validator(mode="after")
    def validate_request_size(self) -> ProductTaskCancellationRequest:
        if (
            len(self.canonical_request_json.encode("ascii"))
            > MAX_PRODUCT_TASK_CANCELLATION_REQUEST_BYTES
        ):
            raise ValueError("Product Task cancellation request exceeds the size limit")
        return self

    @property
    def canonical_request_json(self) -> str:
        """Return deterministic JSON for exact request identity comparison."""
        return json.dumps(
            self.model_dump(mode="json", warnings=False),
            ensure_ascii=True,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        )

    @property
    def request_sha256(self) -> str:
        """Return an index digest; callers must compare canonical JSON as well."""
        return hashlib.sha256(self.canonical_request_json.encode("ascii")).hexdigest()


__all__ = ["MAX_PRODUCT_TASK_CANCELLATION_REQUEST_BYTES", "ProductTaskCancellationRequest"]
