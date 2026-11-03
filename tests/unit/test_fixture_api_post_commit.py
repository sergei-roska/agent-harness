"""Write routes never report a committed effect as a failure (T re-review blocker B1).

The service validates its pinned Runtime resources before and after every operation. A failure
before the commit is a fixed 503 and records nothing. A failure after the commit must not turn
the durable effect into a 503: the response reports the commit.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_fixture_api import API, WRITE, create_project, make_client, submit

from agent_harness.control_plane.fixture_service import FixtureApplicationService, ServiceError
from agent_harness.state.interfaces import StorageUnavailable


class FailingFrom:
    """Resources proxy whose validate() fails persistently from its n-th call on."""

    def __init__(self, resources: Any, first_failure: int) -> None:
        self._resources = resources
        self._first_failure = first_failure
        self.calls = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self._resources, name)

    def validate(self) -> None:
        self.calls += 1
        if self.calls >= self._first_failure:
            raise StorageUnavailable("busy")
        self._resources.validate()


def _service(client: TestClient) -> FixtureApplicationService:
    service: FixtureApplicationService = client.app.state.fixture_service  # type: ignore[attr-defined]
    return service


def _fail_from(service: FixtureApplicationService, call: int) -> tuple[Any, FailingFrom]:
    real = service._resources
    proxy = FailingFrom(real, call)
    service._resources = proxy  # type: ignore[assignment]
    return real, proxy


def test_cancel_with_a_validation_failure_after_the_commit_reports_the_commit(
    tmp_path: Path,
) -> None:
    with make_client(tmp_path / "root") as client:
        project_id = create_project(client)["project_id"]
        submission_id = submit(client, project_id).json()["submission"]["submission_id"]
        service = _service(client)
        url = f"{API}/projects/{project_id}/tasks/{submission_id}/cancel"
        real, _proxy = _fail_from(service, 2)

        first = client.post(url, json={}, headers=WRITE)
        service._resources = real
        retained = real.cancellations.get_request(submission_id)
        retry = client.post(url, json={}, headers=WRITE)

    assert first.status_code == 202
    assert first.json() == {"created": True, "task": None, "task_read": "UNAVAILABLE"}
    assert retained is not None
    assert retry.status_code == 200 and retry.json()["created"] is False


def test_cancel_with_a_validation_failure_before_the_commit_is_a_503_with_no_row(
    tmp_path: Path,
) -> None:
    with make_client(tmp_path / "root") as client:
        project_id = create_project(client)["project_id"]
        submission_id = submit(client, project_id).json()["submission"]["submission_id"]
        service = _service(client)
        real, _proxy = _fail_from(service, 1)

        response = client.post(
            f"{API}/projects/{project_id}/tasks/{submission_id}/cancel", json={}, headers=WRITE
        )
        service._resources = real
        retained = real.cancellations.get_request(submission_id)

    assert response.status_code == 503
    assert retained is None


def test_submit_with_a_validation_failure_after_the_commit_reports_the_commit(
    tmp_path: Path,
) -> None:
    with make_client(tmp_path / "root") as client:
        project_id = create_project(client)["project_id"]
        service = _service(client)
        real, _proxy = _fail_from(service, 2)

        created = submit(client, project_id, request_id="request.post")
        service._resources = real
        replay = submit(client, project_id, request_id="request.post")

    assert created.status_code == 201, created.text
    submission_id = created.json()["submission"]["submission_id"]
    assert replay.status_code == 200
    assert replay.json()["submission"]["submission_id"] == submission_id


def test_submit_with_a_validation_failure_before_the_commit_is_a_503_with_no_row(
    tmp_path: Path,
) -> None:
    with make_client(tmp_path / "root") as client:
        project_id = create_project(client)["project_id"]
        service = _service(client)
        real, _proxy = _fail_from(service, 1)

        response = submit(client, project_id, request_id="request.pre")
        service._resources = real
        listing = client.get(f"{API}/projects/{project_id}/tasks").json()["tasks"]

    assert response.status_code == 503
    assert listing == []


def test_project_create_and_revise_with_a_validation_failure_after_the_commit_report_it(
    tmp_path: Path,
) -> None:
    with make_client(tmp_path / "root") as client:
        service = _service(client)
        real, _proxy = _fail_from(service, 2)
        created = client.post(
            f"{API}/projects",
            json={"name": "Post commit", "project_id": "project.post"},
            headers=WRITE,
        )
        service._resources = real
        assert created.status_code == 201, created.text
        project_id = created.json()["project_id"]

        real, _proxy = _fail_from(service, 2)
        revised = client.post(
            f"{API}/projects/{project_id}/revisions",
            json={"expected_revision": 1, "name": "Revised"},
            headers=WRITE,
        )
        service._resources = real
        latest = client.get(f"{API}/projects/{project_id}").json()

    assert revised.status_code == 201, revised.text
    assert revised.json()["revision"] == 2
    assert latest["revision"] == 2 and latest["name"] == "Revised"


def test_project_create_with_a_validation_failure_before_the_commit_records_nothing(
    tmp_path: Path,
) -> None:
    with make_client(tmp_path / "root") as client:
        service = _service(client)
        real, _proxy = _fail_from(service, 1)

        response = client.post(
            f"{API}/projects",
            json={"name": "Pre commit", "project_id": "project.pre"},
            headers=WRITE,
        )
        service._resources = real
        listing = client.get(f"{API}/projects").json()["projects"]

    assert response.status_code == 503
    assert listing == []


def test_a_snapshot_failure_after_the_project_commit_keeps_the_commit_and_is_saved_lazily(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with make_client(tmp_path / "root") as client:
        service = _service(client)
        original = service._ensure_snapshot
        failing = {"on": True}

        def snapshot(project: Any) -> Any:
            if failing["on"]:
                raise ServiceError(503, "storage_busy", "busy")
            return original(project)

        monkeypatch.setattr(service, "_ensure_snapshot", snapshot)
        created = client.post(f"{API}/projects", json={"name": "Lazy snapshot"}, headers=WRITE)
        failing["on"] = False
        project_id = created.json()["project_id"]
        submitted = submit(client, project_id)

    assert created.status_code == 201, created.text
    assert submitted.status_code == 201, submitted.text
