"""Standalone, data-only evidence for a selected Attempt account bucket.

The model deliberately does not validate an enclosing Attempt or snapshot. A later integration
slice must compare this evidence with the exact ExecutionBundle before persistence or dispatch.
"""

from __future__ import annotations

import json
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from agent_harness.contracts.common import (
    AwareUtcTimestamp,
    ContractModel,
    OpaqueId,
    PositiveRevision,
)
from agent_harness.contracts.execution import RunScope
from agent_harness.contracts.providers import ProviderObservationEvidence

Sha256Hex = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$")]

AccountBucketKind = Literal[
    "CATALOG_ACCOUNT_HASH",
    "SNAPSHOT_SHARED_QUOTA_ID",
    "PROFILE_ID_FALLBACK",
]
IdentityStatus = Literal["MATCHED", "OBSERVED_ONLY", "CONFIGURED_ONLY", "UNAVAILABLE"]

_MAX_CANONICAL_BYTES = 4096
_CODEX_EVIDENCE = (
    "READ_ONLY_SNAPSHOT",
    "codex app-server account/rateLimits/read 0.166.0",
)
_FIXTURE_EVIDENCE = ("TEST_FIXTURE", "runner test observation")


class AttemptAccountBinding(ContractModel):
    """Immutable selector evidence, not provider identity proof or dispatch permission."""

    scope: RunScope
    snapshot_id: OpaqueId
    snapshot_sha256: Sha256Hex = Field(repr=False)
    step_id: OpaqueId
    attempt_id: OpaqueId
    agent_id: OpaqueId
    provider_id: OpaqueId
    profile_id: OpaqueId
    profile_revision: PositiveRevision
    catalog_settings_revision: PositiveRevision
    catalog_bucket_kind: AccountBucketKind
    catalog_account_id_sha256: Sha256Hex | None = Field(default=None, repr=False)
    shared_quota_id: OpaqueId | None = None
    observed_account_id_sha256: Sha256Hex | None = Field(default=None, repr=False)
    identity_status: IdentityStatus
    observation_evidence: ProviderObservationEvidence | None = None
    bound_at: AwareUtcTimestamp

    @model_validator(mode="after")
    def validate_binding_shape(self) -> AttemptAccountBinding:
        if self.catalog_bucket_kind == "CATALOG_ACCOUNT_HASH":
            if self.catalog_account_id_sha256 is None or self.shared_quota_id is not None:
                raise ValueError("CATALOG_ACCOUNT_HASH requires only catalog_account_id_sha256")
        elif self.catalog_bucket_kind == "SNAPSHOT_SHARED_QUOTA_ID":
            if self.catalog_account_id_sha256 is not None or self.shared_quota_id is None:
                raise ValueError("SNAPSHOT_SHARED_QUOTA_ID requires only shared_quota_id")
        elif self.catalog_account_id_sha256 is not None or self.shared_quota_id is not None:
            raise ValueError("PROFILE_ID_FALLBACK carries no Catalog hash or shared quota ID")

        if (
            self.catalog_account_id_sha256 is not None
            and self.observed_account_id_sha256 is not None
            and self.catalog_account_id_sha256 != self.observed_account_id_sha256
        ):
            raise ValueError("observed account hash conflicts with the Catalog account hash")

        has_catalog_hash = self.catalog_account_id_sha256 is not None
        has_observed_hash = self.observed_account_id_sha256 is not None
        expected_status: IdentityStatus
        if has_catalog_hash and has_observed_hash:
            expected_status = "MATCHED"
        elif has_observed_hash:
            expected_status = "OBSERVED_ONLY"
        elif has_catalog_hash:
            expected_status = "CONFIGURED_ONLY"
        else:
            expected_status = "UNAVAILABLE"
        if self.identity_status != expected_status:
            raise ValueError("identity_status does not match the available account hashes")

        evidence = self.observation_evidence
        if self.observed_account_id_sha256 is not None and evidence is None:
            raise ValueError("an observed account hash requires observation evidence")
        if evidence is not None:
            self._validate_evidence(evidence)
            if self.bound_at < evidence.observed_at:
                raise ValueError("bound_at cannot precede observation evidence")

        encoded = json.dumps(
            self.model_dump(mode="json"),
            ensure_ascii=True,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("ascii")
        if len(encoded) > _MAX_CANONICAL_BYTES:
            raise ValueError("AttemptAccountBinding exceeds the canonical byte limit")
        return self

    @staticmethod
    def _validate_evidence(evidence: ProviderObservationEvidence) -> None:
        pair = (evidence.source, evidence.reference)
        if pair == _CODEX_EVIDENCE:
            if evidence.test_only or evidence.authorized_model_probe:
                raise ValueError("Codex read-only evidence cannot be test-only or a model probe")
            return
        if pair == _FIXTURE_EVIDENCE:
            if not evidence.test_only or evidence.authorized_model_probe:
                raise ValueError("fixture evidence must be test-only and cannot be a model probe")
            return
        raise ValueError("observation evidence source/reference is not allowlisted")

    @property
    def canonical_catalog_bucket(self) -> tuple[str, str]:
        """Return the tagged selector bucket without exposing it in repr or logs."""
        if self.catalog_bucket_kind == "CATALOG_ACCOUNT_HASH":
            assert self.catalog_account_id_sha256 is not None
            return (self.catalog_bucket_kind, self.catalog_account_id_sha256)
        if self.catalog_bucket_kind == "SNAPSHOT_SHARED_QUOTA_ID":
            assert self.shared_quota_id is not None
            return (self.catalog_bucket_kind, self.shared_quota_id)
        return (self.catalog_bucket_kind, self.profile_id)


__all__ = ["AttemptAccountBinding"]
