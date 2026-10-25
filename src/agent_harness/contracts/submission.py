"""Pure immutable envelope for an explicitly supplied fixture Task payload."""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Literal

from pydantic import BeforeValidator, Field, StringConstraints, TypeAdapter, model_validator

from agent_harness.contracts.common import AwareUtcTimestamp, ContractModel, OpaqueId
from agent_harness.contracts.execution import CanonicalJsonObject, RunScope

_MAX_SPEC_BYTES = 1_048_576
_SPEC_ADAPTER: TypeAdapter[CanonicalJsonObject] = TypeAdapter(CanonicalJsonObject)
_Sha256Digest = Annotated[
    str,
    StringConstraints(strict=True, min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$"),
]


def _require_fixture_true(value: object) -> Literal[True]:
    if type(value) is not bool or value is not True:
        raise ValueError("test_only must be the boolean true")
    return True


def _canonical_bounded_spec(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("spec_json must be a JSON object string")
    try:
        raw_size = len(value.encode("utf-8", errors="strict"))
    except UnicodeEncodeError as error:
        raise ValueError("spec_json is not valid UTF-8 text") from error
    if raw_size > _MAX_SPEC_BYTES:
        raise ValueError("spec_json exceeds the UTF-8 byte limit")
    try:
        canonical = _SPEC_ADAPTER.validate_python(value, strict=True)
        normalized_size = len(canonical.encode("ascii", errors="strict"))
    except (UnicodeError, ValueError) as error:
        raise ValueError("spec_json is outside the supported canonical JSON boundary") from error
    if normalized_size > _MAX_SPEC_BYTES:
        raise ValueError("canonical spec_json exceeds the ASCII byte limit")
    return canonical


_StrictFixtureFlag = Annotated[Literal[True], BeforeValidator(_require_fixture_true)]
_BoundedCanonicalJsonObject = Annotated[
    CanonicalJsonObject,
    BeforeValidator(_canonical_bounded_spec),
    Field(strict=True),
]


class FixtureSubmissionRequest(ContractModel):
    """Opaque, bounded fixture submission data; not a Task or dispatch grant."""

    test_only: _StrictFixtureFlag
    submission_id: OpaqueId
    runtime_id: OpaqueId
    actor_ref: OpaqueId
    requested_at: AwareUtcTimestamp
    scope: RunScope
    spec_json: _BoundedCanonicalJsonObject
    spec_sha256: _Sha256Digest

    @model_validator(mode="after")
    def validate_spec_digest(self) -> FixtureSubmissionRequest:
        expected = hashlib.sha256(self.spec_json.encode("ascii")).hexdigest()
        if self.spec_sha256 != expected:
            raise ValueError("spec_sha256 does not match canonical spec_json")
        return self

    @property
    def request_sha256(self) -> str:
        """Return a deterministic hash of the complete normalized envelope."""
        payload = json.dumps(
            self.model_dump(mode="json", warnings=False),
            ensure_ascii=True,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("ascii")
        return hashlib.sha256(payload).hexdigest()


__all__ = ["FixtureSubmissionRequest"]
