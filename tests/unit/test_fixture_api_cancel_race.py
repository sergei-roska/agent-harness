"""Read order and committed-cancel honesty of the fixture API (cancellation race, T review).

A cancellation request committed after an owner's pre-mint check can still see an intent minted
by that owner, so NOT_DISPATCHED may be reported as verified only when the facts were read in the
order cancellation, Runtime, intent and no owner was active. These tests interleave the reads
deterministically through instance-level hooks over real stores.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_fixture_api import API, WRITE, create_project, make_client, submit

from agent_harness.control_plane.fixture_service import (
    FixtureApplicationService,
    ServiceError,
    _RuntimeFacts,
)


def _requested_submission(client: TestClient) -> tuple[str, str]:
    project_id = create_project(client)["project_id"]
    submission_id = submit(client, project_id).json()["submission"]["submission_id"]
    response = client.post(
        f"{API}/projects/{project_id}/tasks/{submission_id}/cancel", json={}, headers=WRITE
    )
    assert response.status_code == 202
    return project_id, submission_id


def _service(client: TestClient) -> FixtureApplicationService:
    service: FixtureApplicationService = client.app.state.fixture_service  # type: ignore[attr-defined]
    return service


def _wrap(
    monkeypatch: pytest.MonkeyPatch, target: Any, name: str, label: str, log: list[str]
) -> None:
    original = getattr(target, name)

    def wrapper(*arguments: Any, **keywords: Any) -> Any:
        log.append(label)
        return original(*arguments, **keywords)

    monkeypatch.setattr(target, name, wrapper)


@pytest.mark.parametrize("surface", ["detail", "list"])
def test_cancellation_is_read_before_the_runtime_and_the_intent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, surface: str
) -> None:
    with make_client(tmp_path / "root") as client:
        project_id, submission_id = _requested_submission(client)
        service = _service(client)
        log: list[str] = []
        _wrap(monkeypatch, service._cancellations, "is_requested", "cancellation", log)
        _wrap(monkeypatch, service, "_runtime_facts", "runtime", log)
        _wrap(monkeypatch, service._resources.intents, "get_submission_intent", "intent", log)

        if surface == "detail":
            client.get(f"{API}/projects/{project_id}/tasks/{submission_id}")
        else:
            client.get(f"{API}/projects/{project_id}/tasks")

    assert "cancellation" in log and "intent" in log
    first_cancellation = log.index("cancellation")
    intent = log.index("intent")
    assert any(
        first_cancellation < index < intent for index, item in enumerate(log) if item == "runtime"
    )


def test_an_owner_active_after_the_request_keeps_the_status_unverified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with make_client(tmp_path / "root") as client:
        project_id, submission_id = _requested_submission(client)
        service = _service(client)
        original = service._runtime_facts
        calls: list[int] = []

        def interleaved() -> _RuntimeFacts:
            # The first read (before the cancellation read) sees no owner; the read that follows
            # the cancellation read sees an owner that may have passed its pre-mint check first.
            calls.append(1)
            if len(calls) == 1:
                return original()
            return _RuntimeFacts("OK", None, "MATCH", 1)

        monkeypatch.setattr(service, "_runtime_facts", interleaved)

        detail = client.get(f"{API}/projects/{project_id}/tasks/{submission_id}").json()
        calls.clear()
        row = client.get(f"{API}/projects/{project_id}/tasks").json()["tasks"][0]

    for status in (detail["status"], row):
        assert status["status"] == "QUEUED"
        assert status["cancellation"] == "REQUESTED"
        assert status["verified"] is False


def test_a_committed_cancel_with_a_failed_follow_up_read_reports_the_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with make_client(tmp_path / "root") as client:
        project_id = create_project(client)["project_id"]
        submission_id = submit(client, project_id).json()["submission"]["submission_id"]
        service = _service(client)
        url = f"{API}/projects/{project_id}/tasks/{submission_id}/cancel"
        real_get_task = service.get_task

        def failing(*arguments: Any, **keywords: Any) -> Any:
            raise ServiceError(503, "storage_busy", "the requested state is busy")

        monkeypatch.setattr(service, "get_task", failing)
        first = client.post(url, json={}, headers=WRITE)
        monkeypatch.setattr(service, "get_task", real_get_task)
        retry = client.post(url, json={}, headers=WRITE)
        retained = service._resources.cancellations.get_request(submission_id)

    assert first.status_code == 202
    assert first.json() == {"created": True, "task": None, "task_read": "UNAVAILABLE"}
    assert retained is not None
    assert retry.status_code == 200
    assert retry.json()["created"] is False
    assert retry.json()["task_read"] == "OK"
    assert retry.json()["task"]["status"]["status"] == "NOT_DISPATCHED"
