"""Pure immutable data contract for a fixture dispatch intent."""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Literal

from pydantic import BeforeValidator, Field, StringConstraints, model_validator

from agent_harness.contracts.common import AwareUtcTimestamp, ContractModel, OpaqueId
from agent_harness.contracts.runtime import RuntimeOwnerIdentity
from agent_harness.state.submissions import FixtureSubmissionReceipt

_Digest = Annotated[
    str,
    StringConstraints(strict=True, min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$"),
]
_ControlRevision = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]
_PreparedProjectRevision = Annotated[int, Field(strict=True, ge=1, le=64)]
_RelativeTaskRoot = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=128)]


def _require_fixture_true(value: object) -> Literal[True]:
    if type(value) is not bool or value is not True:
        raise ValueError("test_only must be the boolean true")
    return True


def _expected_relative_task_root(receipt: FixtureSubmissionReceipt) -> str:
    mapping = {
        "mapping_version": 1,
        "runtime_id": receipt.runtime_id,
        "project_id": receipt.scope.project_id,
        "task_id": receipt.scope.task_id,
    }
    encoded = json.dumps(
        mapping,
        ensure_ascii=True,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("ascii")
    key = hashlib.sha256(encoded).hexdigest()
    return f"fixture-tasks-v1/{key}"


_StrictFixtureFlag = Annotated[Literal[True], BeforeValidator(_require_fixture_true)]


class FixtureDispatchIntent(ContractModel):
    """Validated claim data for a future fixture dispatch; not execution authority."""

    test_only: _StrictFixtureFlag
    intent_id: OpaqueId
    submission_receipt: FixtureSubmissionReceipt
    owner_identity: RuntimeOwnerIdentity
    control_revision: _ControlRevision
    start_command_id: OpaqueId
    requested_at: AwareUtcTimestamp
    spec_sha256: _Digest
    history_sha256: _Digest
    prepared_project_revision: _PreparedProjectRevision
    snapshot_id: OpaqueId
    relative_task_root: _RelativeTaskRoot

    @model_validator(mode="after")
    def validate_claims(self) -> FixtureDispatchIntent:
        if self.owner_identity.runtime_id != self.submission_receipt.runtime_id:
            raise ValueError("owner Runtime does not match submission receipt")
        if self.relative_task_root != _expected_relative_task_root(self.submission_receipt):
            raise ValueError("relative Task root does not match submission receipt scope")
        return self

    @property
    def intent_sha256(self) -> str:
        """Return the digest of the complete normalized intent data."""
        payload = json.dumps(
            self.model_dump(mode="json", warnings=False),
            ensure_ascii=True,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("ascii")
        return hashlib.sha256(payload).hexdigest()


__all__ = ["FixtureDispatchIntent"]
