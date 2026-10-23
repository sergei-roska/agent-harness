"""Provider-neutral artifact byte persistence contracts and verification."""

from __future__ import annotations

import hashlib
import re
from typing import Protocol

from pydantic import ValidationError

from agent_harness.contracts import ArtifactRecord, ArtifactReference
from agent_harness.state.execution import ArtifactHistoryError, ExecutionHistory
from agent_harness.state.interfaces import (
    SaveResult,
    StorageCorruptionError,
    StorageError,
    StorageUnavailable,
)

_HARD_CONTENT_LIMIT = 16_777_216
_DIGEST = re.compile(r"^[0-9a-f]{64}$")


class ArtifactContentStore(Protocol):
    """Store immutable artifact bytes under the record's scoped identity."""

    def save_artifact(self, record: ArtifactRecord, content: bytes) -> SaveResult: ...

    def read_artifact(self, record: ArtifactRecord) -> bytes | None: ...


class ArtifactContentConflict(StorageError):
    """An existing scoped artifact identity has different immutable facts."""


class ArtifactContentSizeError(StorageError):
    """Persisted artifact bytes exceed the configured safe read bound."""


def artifact_locator(content_sha256: str) -> str:
    """Return the owned locator for a validated lowercase SHA-256 digest."""
    if not isinstance(content_sha256, str) or _DIGEST.fullmatch(content_sha256) is None:
        raise ValueError("content_sha256 must be a lowercase SHA-256 digest")
    return f"harness-artifact:sha256:{content_sha256}"


def read_verified_artifact(
    reference: ArtifactReference, history: ExecutionHistory, content_store: ArtifactContentStore
) -> bytes:
    """Resolve exact historical metadata, then independently verify returned bytes."""
    if not isinstance(reference, ArtifactReference):
        raise TypeError("reference must be an ArtifactReference")
    try:
        valid_reference = ArtifactReference.model_validate_json(reference.model_dump_json())
    except (ValidationError, ValueError, TypeError) as error:
        raise TypeError("reference must be a valid ArtifactReference") from error
    record = history.get_artifact(valid_reference)
    if record is None or not isinstance(record, ArtifactRecord):
        raise ArtifactHistoryError("artifact reference is missing from execution history")
    try:
        valid_record = _validate_artifact_record(record)
    except (TypeError, ValueError) as error:
        raise ArtifactHistoryError("artifact history returned invalid metadata") from error
    if (
        valid_record.artifact_id != valid_reference.artifact_id
        or valid_record.scope != valid_reference.scope
    ):
        raise ArtifactHistoryError("artifact history returned mismatched metadata")
    content = content_store.read_artifact(valid_record)
    if content is None:
        raise StorageUnavailable("artifact content is missing")
    if type(content) is not bytes:
        raise StorageCorruptionError("artifact content port returned a non-byte value")
    if len(content) > _HARD_CONTENT_LIMIT or len(content) != valid_record.byte_count:
        raise StorageCorruptionError("artifact content length does not match historical metadata")
    if hashlib.sha256(content).hexdigest() != valid_record.content_sha256:
        raise StorageCorruptionError("artifact content digest does not match historical metadata")
    if valid_record.locator != artifact_locator(valid_record.content_sha256):
        raise StorageCorruptionError("artifact locator does not match historical content digest")
    return content


def _validate_artifact_record(record: ArtifactRecord) -> ArtifactRecord:
    if not isinstance(record, ArtifactRecord):
        raise TypeError("record must be an ArtifactRecord")
    try:
        valid = ArtifactRecord.model_validate_json(record.model_dump_json())
    except (ValidationError, ValueError, TypeError) as error:
        raise ValueError("record is not a valid ArtifactRecord") from error
    if valid.locator != artifact_locator(valid.content_sha256):
        raise ValueError("artifact locator must match its content digest")
    if valid.byte_count > _HARD_CONTENT_LIMIT:
        raise ValueError("artifact byte_count exceeds the storage format ceiling")
    return valid


__all__ = [
    "ArtifactContentConflict",
    "ArtifactContentSizeError",
    "ArtifactContentStore",
    "artifact_locator",
    "read_verified_artifact",
]
