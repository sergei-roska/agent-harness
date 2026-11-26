"""Canonical artifacts and deterministic identities of the Reviewer/Tester workflow (M2-W2).

Four artifact kinds are written by the Harness: the review request, the cross-Role handoff, the
REVIEWER_ROLE report and the diagnostic for a report that cannot be validated. Their bytes are
compact sorted-key ASCII JSON without timestamps, so rebuilding a document from the same stored
facts yields the same bytes and a lost-ack replay is exact. A decoder accepts only canonical bytes.
The identity of each artifact is its artifact ID (kind and round, plus direction for a handoff):
the same ID with other bytes is a conflict, never an update.

The Reviewer/Tester Role itself only returns a `ReviewerOutput` JSON object as its final message;
the Harness validates it against the stored request and writes the canonical report.
"""

from __future__ import annotations

import json
from typing import Annotated, Final, Literal

from pydantic import Field, StringConstraints, ValidationError

from agent_harness.contracts.common import ContractModel, OpaqueId, PositiveRevision
from agent_harness.contracts.execution import RunScope
from agent_harness.contracts.reviewer_workflow import (
    WORKFLOW_VERSION,
    GitCommitId,
    RoundNumber,
    Sha256Hex,
    Verdict,
)

DOCUMENT_ENCODING: Final = "agent-harness-reviewer-workflow-v1"
MAX_DOCUMENT_BYTES: Final = 1_048_576
REVIEWER_REPORT_KIND: Final = "REVIEWER_ROLE_REPORT"

Text = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=4096)]
ShortText = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=64)]
# Echo fields a model may add; never compared, so any short string (even empty) is accepted.
IgnoredEcho = Annotated[str, StringConstraints(strict=True, max_length=1024)]
Excerpt = Annotated[str, StringConstraints(strict=True, max_length=2048)]
HandoffDirection = Literal["TO_REVIEWER", "TO_DEVELOPER"]
DiagnosticReason = Literal["MALFORMED", "MISMATCH"]

_REQUEST_PREFIX: Final = "artifact.review_request."
_HANDOFF_PREFIX: Final = "artifact.handoff."
_REPORT_PREFIX: Final = "artifact.reviewer_report."
_DIAGNOSTIC_PREFIX: Final = "artifact.reviewer_diagnostic."
_REWORK_RESULT_PREFIX: Final = "artifact.result.rework."
RESULT_ARTIFACT_ID: Final = "artifact.result"


def result_artifact_id(index: int) -> str:
    """Developer result `index` (0 is the initial result, 1 and 2 are rework results)."""
    return RESULT_ARTIFACT_ID if index == 0 else f"{_REWORK_RESULT_PREFIX}{index}"


def request_artifact_id(round_number: int) -> str:
    return f"{_REQUEST_PREFIX}{round_number}"


def handoff_artifact_id(direction: HandoffDirection, round_number: int) -> str:
    return f"{_HANDOFF_PREFIX}{direction.lower()}.{round_number}"


def report_artifact_id(round_number: int) -> str:
    return f"{_REPORT_PREFIX}{round_number}"


def diagnostic_artifact_id(round_number: int) -> str:
    return f"{_DIAGNOSTIC_PREFIX}{round_number}"


def is_workflow_artifact_id(artifact_id: str) -> bool:
    """True for every artifact ID this workflow owns (the Developer results included)."""
    return artifact_id == RESULT_ARTIFACT_ID or artifact_id.startswith(
        (
            _REQUEST_PREFIX,
            _HANDOFF_PREFIX,
            _REPORT_PREFIX,
            _DIAGNOSTIC_PREFIX,
            _REWORK_RESULT_PREFIX,
        )
    )


class ResultBinding(ContractModel):
    """Exact Developer result a document is about: report artifact, digest and head commit."""

    artifact_id: OpaqueId
    sha256: Sha256Hex
    head_commit: GitCommitId


class _Document(ContractModel):
    encoding: Literal["agent-harness-reviewer-workflow-v1"] = DOCUMENT_ENCODING
    workflow_version: Literal[1] = WORKFLOW_VERSION
    project_id: OpaqueId
    task_id: OpaqueId
    run_id: OpaqueId
    round_number: RoundNumber

    @property
    def scope(self) -> RunScope:
        return RunScope(project_id=self.project_id, task_id=self.task_id, run_id=self.run_id)


class ReviewRequestDocument(_Document):
    """Binds one review round to one Developer result, the Role revisions and the Task input."""

    document_kind: Literal["REVIEW_REQUEST"] = "REVIEW_REQUEST"
    task_input_sha256: Sha256Hex
    result: ResultBinding
    reviewer_role_id: OpaqueId
    reviewer_role_revision: PositiveRevision
    reviewer_agent_id: OpaqueId
    reviewer_agent_revision: PositiveRevision


class HandoffDocument(_Document):
    """One cross-Role handoff: the source Step, the target Agent and Step, and the subject."""

    document_kind: Literal["HANDOFF"] = "HANDOFF"
    direction: HandoffDirection
    disposition: Literal["REVIEW", "REJECT"]
    source_step_id: OpaqueId
    source_attempt_id: OpaqueId
    target_agent_id: OpaqueId
    target_agent_revision: PositiveRevision
    target_step_id: OpaqueId
    subject_artifact_id: OpaqueId
    subject_sha256: Sha256Hex
    result: ResultBinding


class Finding(ContractModel):
    severity: ShortText
    criterion: Text
    evidence: Text
    reason: Text


class CriterionEvidence(ContractModel):
    criterion: Text
    evidence: Text


class ReviewerOutput(ContractModel):
    """What the Reviewer/Tester returns as its final message; the Harness never trusts it blindly.

    The optional request_sha256, result_sha256 and head_commit echoes are ignored.
    """

    verdict: Verdict
    round_number: RoundNumber
    request_sha256: IgnoredEcho | None = None
    result_sha256: IgnoredEcho | None = None
    head_commit: IgnoredEcho | None = None
    findings: tuple[Finding, ...] = Field(default=(), max_length=100)
    checks_reviewed: tuple[Text, ...] = Field(default=(), max_length=100)
    criterion_evidence: tuple[CriterionEvidence, ...] = Field(default=(), max_length=100)
    limits: tuple[Text, ...] = Field(default=(), max_length=100)


class ReviewerReportDocument(_Document):
    """The REVIEWER_ROLE report: a validated verdict bound to its request, result and Step."""

    document_kind: Literal["REVIEWER_ROLE_REPORT"] = REVIEWER_REPORT_KIND
    request_artifact_id: OpaqueId
    request_sha256: Sha256Hex
    result: ResultBinding
    reviewer_role_revision: PositiveRevision
    reviewer_step_id: OpaqueId
    reviewer_attempt_id: OpaqueId
    verdict: Verdict
    findings: tuple[Finding, ...] = Field(default=(), max_length=100)
    checks_reviewed: tuple[Text, ...] = Field(default=(), max_length=100)
    criterion_evidence: tuple[CriterionEvidence, ...] = Field(default=(), max_length=100)
    limits: tuple[Text, ...] = Field(default=(), max_length=100)


class ReviewerDiagnosticDocument(_Document):
    """Retained when a settled Reviewer Step returned no valid verdict; never a verdict."""

    document_kind: Literal["REVIEWER_INVALID_REPORT"] = "REVIEWER_INVALID_REPORT"
    request_artifact_id: OpaqueId
    request_sha256: Sha256Hex
    result: ResultBinding
    reviewer_step_id: OpaqueId
    reviewer_attempt_id: OpaqueId
    reason: DiagnosticReason
    detail: Text
    output_excerpt: Excerpt = ""


def _canonical_json(value: object) -> str:
    return json.dumps(
        value, ensure_ascii=True, separators=(",", ":"), sort_keys=True, allow_nan=False
    )


def _unique_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_constant(_name: str) -> object:
    raise ValueError("non-finite JSON number")


def encode_document(document: ContractModel) -> bytes:
    """Deterministic canonical bytes of one workflow document."""
    if not isinstance(
        document,
        (
            ReviewRequestDocument,
            HandoffDocument,
            ReviewerReportDocument,
            ReviewerDiagnosticDocument,
        ),
    ):
        raise TypeError("not a workflow document")
    valid = type(document).model_validate_json(document.model_dump_json())
    encoded = _canonical_json(valid.model_dump(mode="json")).encode("ascii")
    if len(encoded) > MAX_DOCUMENT_BYTES:
        raise ValueError("encoded workflow document exceeds the 1 MiB bound")
    return encoded


def decode_document[DocumentT: ContractModel](model: type[DocumentT], content: bytes) -> DocumentT:
    """Strictly decode canonical bytes of one document kind; anything else raises ValueError."""
    if type(content) is not bytes:
        raise TypeError("content must be bytes")
    if len(content) > MAX_DOCUMENT_BYTES:
        raise ValueError("workflow document exceeds the 1 MiB bound")
    try:
        text = content.decode("utf-8")
        json.loads(text, object_pairs_hook=_unique_pairs, parse_constant=_reject_constant)
        document = model.model_validate_json(text)
    except (UnicodeError, ValidationError, ValueError, RecursionError) as error:
        raise ValueError("content is not a valid workflow document") from error
    if encode_document(document) != content:
        raise ValueError("workflow document bytes are not in canonical form")
    return document


def parse_reviewer_output(message: str) -> ReviewerOutput:
    """Parse one JSON object, ignoring unknown top-level fields."""
    if not isinstance(message, str):
        raise TypeError("message must be text")
    text = message.strip()
    if not text or len(text.encode("utf-8")) > MAX_DOCUMENT_BYTES:
        raise ValueError("the Reviewer output is empty or too large")
    try:
        data = json.loads(text, object_pairs_hook=_unique_pairs, parse_constant=_reject_constant)
        if isinstance(data, dict):
            fields = {
                key: value for key, value in data.items() if key in ReviewerOutput.model_fields
            }
            text = json.dumps(fields)
        output = ReviewerOutput.model_validate_json(text)
    except (ValidationError, ValueError, RecursionError) as error:
        raise ValueError("the Reviewer output is not a valid report object") from error
    if output.verdict == "REJECT" and not output.findings:
        raise ValueError("a REJECT verdict needs at least one finding")
    return output


__all__ = [
    "DOCUMENT_ENCODING",
    "RESULT_ARTIFACT_ID",
    "CriterionEvidence",
    "DiagnosticReason",
    "Finding",
    "HandoffDirection",
    "HandoffDocument",
    "ResultBinding",
    "ReviewRequestDocument",
    "ReviewerDiagnosticDocument",
    "ReviewerOutput",
    "ReviewerReportDocument",
    "decode_document",
    "diagnostic_artifact_id",
    "encode_document",
    "handoff_artifact_id",
    "is_workflow_artifact_id",
    "parse_reviewer_output",
    "report_artifact_id",
    "request_artifact_id",
    "result_artifact_id",
]
