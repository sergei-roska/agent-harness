"""Pure Product Task submission request contract checks."""

from __future__ import annotations

import hashlib
import unicodedata

import pytest
from pydantic import ValidationError

from agent_harness.contracts import ProductTaskSubmissionRequest
from agent_harness.contracts.product_submission import MAX_PRODUCT_SUBMISSION_BYTES


def test_product_submission_normalizes_json_order_and_whitespace() -> None:
    first = ProductTaskSubmissionRequest.model_validate_json(
        '{"project_id":"project.alpha","client_request_id":"request.one",'
        '"expected_project_revision":2,"goal":"Do the task.",'
        '"acceptance_criteria":["Check the result."],"constraints":[]}'
    )
    second = ProductTaskSubmissionRequest.model_validate_json(
        '{ "constraints": [], "acceptance_criteria": ["Check the result."], '
        '"goal": "Do the task.", "expected_project_revision": 2, '
        '"client_request_id": "request.one", "project_id": "project.alpha" }'
    )

    assert first == second
    assert first.canonical_request_json == second.canonical_request_json
    assert first.canonical_request_json == (
        '{"acceptance_criteria":["Check the result."],"client_request_id":"request.one",'
        '"constraints":[],"expected_project_revision":2,"goal":"Do the task.",'
        '"project_id":"project.alpha","schema_version":1}'
    )
    assert first.request_sha256 == second.request_sha256
    assert (
        first.request_sha256
        == hashlib.sha256(first.canonical_request_json.encode("ascii")).hexdigest()
    )


def test_product_submission_title_is_normalized_bounded_and_idempotency_bound() -> None:
    base = ProductTaskSubmissionRequest(
        project_id="project.alpha",
        client_request_id="request.one",
        expected_project_revision=2,
        goal="Do the task.",
        acceptance_criteria=("Check the result.",),
    )
    titled = ProductTaskSubmissionRequest.model_validate(
        {**base.model_dump(), "display_title": " Review   the result "}
    )
    normalized = ProductTaskSubmissionRequest.model_validate(
        {**base.model_dump(), "display_title": "Review   the result"}
    )

    assert titled.display_title == "Review   the result"
    assert titled.canonical_request_json == normalized.canonical_request_json
    assert titled.canonical_request_json != base.canonical_request_json
    assert titled.request_sha256 != base.request_sha256


@pytest.mark.parametrize(
    "title",
    ["  ", "x" * 121, "line\nbreak", "tab\there", chr(0xFDD0), chr(0x1FFFF)],
)
def test_product_submission_rejects_invalid_display_title(title: str) -> None:
    with pytest.raises(ValidationError):
        ProductTaskSubmissionRequest(
            project_id="project.alpha",
            client_request_id="request.one",
            expected_project_revision=1,
            goal="Do the task.",
            acceptance_criteria=("Check the result.",),
            display_title=title,
        )


def test_product_submission_accepts_newer_unassigned_unicode_printables() -> None:
    newer_printable = chr(0x1FAE9)
    assert unicodedata.category(newer_printable) == "Cn"

    request = ProductTaskSubmissionRequest(
        project_id="project.alpha",
        client_request_id="request.one",
        expected_project_revision=1,
        goal="Do the task.",
        acceptance_criteria=("Check the result.",),
        display_title=f"Review {newer_printable}",
    )

    assert request.display_title == f"Review {newer_printable}"


def test_product_submission_digest_binds_project_and_request_identity() -> None:
    request = ProductTaskSubmissionRequest(
        project_id="project.alpha",
        client_request_id="request.one",
        expected_project_revision=1,
        goal="Do the task.",
        acceptance_criteria=("Check the result.",),
    )
    other_project = request.model_copy(update={"project_id": "project.beta"})
    other_identity = request.model_copy(update={"client_request_id": "request.two"})

    assert request.request_sha256 != other_project.request_sha256
    assert request.request_sha256 != other_identity.request_sha256


def test_product_submission_rejects_empty_criteria_and_fixture_fields() -> None:
    fields = {
        "project_id": "project.alpha",
        "client_request_id": "request.one",
        "expected_project_revision": 1,
        "goal": "Do the task.",
    }
    with pytest.raises(ValidationError):
        ProductTaskSubmissionRequest.model_validate({**fields, "acceptance_criteria": ()})
    with pytest.raises(ValidationError):
        ProductTaskSubmissionRequest.model_validate(
            {
                **fields,
                "acceptance_criteria": ("Check the result.",),
                "scenario": "SUCCESS",
            }
        )
    with pytest.raises(ValidationError, match="ordered lists or tuples"):
        ProductTaskSubmissionRequest.model_validate(
            {
                **fields,
                "acceptance_criteria": {"Check the result."},
            }
        )


def test_product_submission_request_is_bounded_by_normalized_size() -> None:
    with pytest.raises(ValidationError, match="exceeds the size limit"):
        ProductTaskSubmissionRequest(
            project_id="project.alpha",
            client_request_id="request.one",
            expected_project_revision=1,
            goal="x" * MAX_PRODUCT_SUBMISSION_BYTES,
            acceptance_criteria=("Check the result.",),
        )
