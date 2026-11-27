"""Pure Product Task submission request contract for the local Product API."""

from __future__ import annotations

import hashlib
import json

from pydantic import (
    Field,
    field_validator,
    model_validator,
)

from agent_harness.contracts.common import (
    ContractModel,
    DisplayTitle,
    NonBlankText,
    OpaqueId,
    PositiveRevision,
)

MAX_PRODUCT_SUBMISSION_BYTES = 131_072


class ProductTaskSubmissionRequest(ContractModel):
    """Normalized client request; it is not a Task or permission to dispatch."""

    project_id: OpaqueId
    client_request_id: OpaqueId
    expected_project_revision: PositiveRevision
    goal: NonBlankText
    acceptance_criteria: tuple[NonBlankText, ...] = Field(min_length=1)
    constraints: tuple[NonBlankText, ...] = ()
    display_title: DisplayTitle | None = Field(default=None, exclude_if=lambda value: value is None)

    @field_validator("acceptance_criteria", "constraints", mode="before")
    @classmethod
    def require_ordered_text_sequences(cls, value: object) -> object:
        if not isinstance(value, (list, tuple)):
            raise ValueError("request text collections must be ordered lists or tuples")
        return value

    @model_validator(mode="after")
    def validate_request_size(self) -> ProductTaskSubmissionRequest:
        if len(self.canonical_request_json.encode("ascii")) > MAX_PRODUCT_SUBMISSION_BYTES:
            raise ValueError("Product submission request exceeds the size limit")
        return self

    @property
    def canonical_request_json(self) -> str:
        """Return deterministic JSON for exact idempotency comparison."""
        return json.dumps(
            self.model_dump(mode="json", warnings=False),
            ensure_ascii=True,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        )

    @property
    def request_sha256(self) -> str:
        """Return an index digest; callers must compare canonical_request_json too."""
        return hashlib.sha256(self.canonical_request_json.encode("ascii")).hexdigest()


__all__ = ["MAX_PRODUCT_SUBMISSION_BYTES", "ProductTaskSubmissionRequest"]
