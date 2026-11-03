"""Task detail exposes the verified receipt outcome and per-action states of a closed Task."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from test_fixture_api import API, WRITE, create_project, make_client, submit, wait_for

from agent_harness.core.fixture_scenario import FIXTURE_SCENARIOS


def _run_scenario(root: Path, scenario: str) -> tuple[dict[str, Any], dict[str, Any]]:
    with make_client(root, enabled_scenarios=FIXTURE_SCENARIOS) as client:
        project_id = create_project(client)["project_id"]
        submission_id = submit(client, project_id, scenario=scenario).json()["submission"][
            "submission_id"
        ]
        url = f"{API}/projects/{project_id}/tasks/{submission_id}"
        assert client.post(f"{API}/runtime/start", json={}, headers=WRITE).status_code in (200, 202)
        try:
            wait_for(lambda: client.get(url).json()["status"]["status"] in ("COMPLETED", "FAILED"))
            detail = client.get(url).json()
            queued_before = client.get(f"{API}/projects/{project_id}/tasks").json()["tasks"][0]
        finally:
            client.post(f"{API}/runtime/stop", json={}, headers=WRITE)
            wait_for(lambda: client.get(f"{API}/runtime").json()["process"] == "ABSENT")
    return detail, queued_before


def test_unsafe_action_task_reports_the_refused_action_and_the_receipt_kind(
    tmp_path: Path,
) -> None:
    detail, row = _run_scenario(tmp_path / "root", "UNSAFE_ACTION")

    assert detail["status"]["status"] == "FAILED"
    assert detail["failure"]["read"] == "OK" and detail["failure"]["verified"] is True
    assert detail["failure"]["outcome"] == "FAILED"
    assert detail["failure"]["error_kind"] == "PROVIDER_FAILURE"
    assert detail["failure"]["effects"] == "NONE"
    assert isinstance(detail["failure"]["error_message"], str)
    actions = detail["actions"]
    assert actions["read"] == "OK" and actions["verified"] is True
    states = [(item["operation"], item["state"]) for item in actions["items"]]
    assert states[0] == ("external.write", "FAILED")
    assert states[1][1] == "PLANNED"
    assert all(
        set(item) == {"action_id", "operation", "target", "state"} for item in actions["items"]
    )
    # The list rows stay cheap: no failure or action facts there.
    assert "failure" not in row and "actions" not in row


def test_provider_auth_error_task_reports_the_authentication_kind(tmp_path: Path) -> None:
    detail, _row = _run_scenario(tmp_path / "root", "PROVIDER_AUTH_ERROR")

    assert detail["status"]["status"] == "FAILED"
    assert detail["failure"]["verified"] is True
    assert detail["failure"]["outcome"] == "FAILED"
    assert detail["failure"]["error_kind"] == "AUTHENTICATION"
    assert detail["failure"]["effects"] == "NONE"
    assert detail["actions"]["read"] == "OK"


def test_successful_task_reports_no_error_and_a_queued_task_reports_unverified(
    tmp_path: Path,
) -> None:
    detail, _row = _run_scenario(tmp_path / "root", "SUCCESS")

    assert detail["status"]["status"] == "COMPLETED"
    assert detail["failure"]["outcome"] == "SUCCEEDED"
    assert detail["failure"]["error_kind"] is None
    assert detail["failure"]["error_message"] is None
    assert all(item["state"] == "SUCCEEDED" for item in detail["actions"]["items"])

    with make_client(tmp_path / "queued-root") as client:
        project_id = create_project(client)["project_id"]
        submission_id = submit(client, project_id).json()["submission"]["submission_id"]
        queued = client.get(f"{API}/projects/{project_id}/tasks/{submission_id}").json()
    assert queued["failure"] == {"read": "UNVERIFIED", "verified": False}
    assert queued["actions"] == {"read": "UNVERIFIED", "verified": False, "items": []}


@pytest.mark.parametrize("scenario", ["UNSAFE_ACTION"])
def test_no_cause_is_reported_without_a_journal_verified_closure(
    tmp_path: Path, scenario: str
) -> None:
    # A crashed owner leaves facts without closure: nothing is reported as a cause.
    from test_fixture_api_restart import _crash_owner

    root = tmp_path / "root"
    with make_client(root, enabled_scenarios=FIXTURE_SCENARIOS) as client:
        project_id = create_project(client)["project_id"]
        submission_id = submit(client, project_id, scenario=scenario).json()["submission"][
            "submission_id"
        ]
        _crash_owner(root, "in_adapter")
        detail = client.get(f"{API}/projects/{project_id}/tasks/{submission_id}").json()

    assert detail["status"]["status"] == "UNRESOLVED"
    assert detail["failure"] == {"read": "UNVERIFIED", "verified": False}
    assert detail["actions"]["read"] == "UNVERIFIED"
    assert detail["actions"]["items"] == []
