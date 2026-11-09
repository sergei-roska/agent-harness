"""Pure Product Task resume request contract checks."""

from __future__ import annotations

import hashlib

import pytest
from pydantic import ValidationError

from agent_harness.contracts import ProductTaskResumeRequest


def test_product_task_resume_normalizes_json_order_and_whitespace() -> None:
    first = ProductTaskResumeRequest.model_validate_json(
        '{"project_id":"project.alpha","task_id":"task.one","client_request_id":"request.one"}'
    )
    second = ProductTaskResumeRequest.model_validate_json(
        '{ "client_request_id": "request.one", "task_id": "task.one", '
        '"project_id": "project.alpha" }'
    )

    assert first == second
    assert first.canonical_request_json == second.canonical_request_json
    assert first.request_sha256 == second.request_sha256
    assert (
        first.request_sha256
        == hashlib.sha256(first.canonical_request_json.encode("ascii")).hexdigest()
    )


def test_product_task_resume_digest_binds_task_scope_and_request_identity() -> None:
    request = ProductTaskResumeRequest(
        project_id="project.alpha",
        task_id="task.one",
        client_request_id="request.one",
    )
    other_project = request.model_copy(update={"project_id": "project.beta"})
    other_task = request.model_copy(update={"task_id": "task.two"})
    other_request = request.model_copy(update={"client_request_id": "request.two"})

    assert request.request_sha256 != other_project.request_sha256
    assert request.request_sha256 != other_task.request_sha256
    assert request.request_sha256 != other_request.request_sha256


def test_product_task_resume_rejects_invalid_ids_and_unapproved_fields() -> None:
    fields = {
        "project_id": "project.alpha",
        "task_id": "task.one",
        "client_request_id": "request.one",
    }
    with pytest.raises(ValidationError):
        ProductTaskResumeRequest.model_validate({**fields, "task_id": "Task One"})
    with pytest.raises(ValidationError):
        ProductTaskResumeRequest.model_validate({**fields, "attempt_id": "attempt.one"})


def test_product_task_resume_request_is_frozen() -> None:
    request = ProductTaskResumeRequest(
        project_id="project.alpha",
        task_id="task.one",
        client_request_id="request.one",
    )

    with pytest.raises(ValidationError):
        request.task_id = "task.two"
