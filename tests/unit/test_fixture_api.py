from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agent_harness.contracts import ProjectDefinition
from agent_harness.contracts.runtime import RuntimeCommand, RuntimeCommandRecord
from agent_harness.control_plane.app import create_app
from agent_harness.control_plane.fixture_api import MAX_BODY_BYTES
from agent_harness.control_plane.fixture_root import (
    FIXTURE_RUNTIME_ID,
    FixtureRootError,
    provision_or_validate_fixture_root,
)
from agent_harness.control_plane.fixture_service import (
    FixtureApplicationService,
    derive_ids,
    render_ascii_text,
)
from agent_harness.runtime.fixture_owner import (
    FixtureOwnerCommandResult,
    FixtureOwnerInspection,
)
from agent_harness.runtime.local import observe_process
from agent_harness.state.interfaces import StorageUnavailable
from agent_harness.state.runtime_control import (
    RegisterCommand,
    RuntimeControlHead,
    RuntimeControlStoreConflict,
    RuntimeControlWriteRequest,
)
from agent_harness.state.sqlite_configuration import SQLiteConfigurationStore
from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore

PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"
WRITE = {"X-Agent-Harness": "1"}
API = "/api/v1"
STORES = (
    "cancellations.sqlite",
    "configuration.sqlite",
    "dispatch-intents.sqlite",
    "dispatch-observations.sqlite",
    "runtime-control.sqlite",
    "submissions.sqlite",
)


def make_client(
    root: Path, **options: Any
) -> TestClient:  # the caller closes nothing: no lifespan state is held
    app = create_app(root, port=PORT, **options)
    return TestClient(app, base_url=BASE, raise_server_exceptions=False)


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    with make_client(tmp_path / "fixture-root") as value:
        yield value


def tree(root: Path) -> dict[str, tuple[int, int, str]]:
    """Every path under the root with size, mtime and a content digest."""
    snapshot: dict[str, tuple[int, int, str]] = {}
    for path in sorted(root.rglob("*")):
        info = path.lstat()
        digest = ""
        if stat.S_ISREG(info.st_mode):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        snapshot[str(path.relative_to(root))] = (info.st_size, info.st_mtime_ns, digest)
    return snapshot


def create_project(client: TestClient, name: str = "Project one", **fields: Any) -> dict[str, Any]:
    response = client.post(f"{API}/projects", json={"name": name, **fields}, headers=WRITE)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def submit(
    client: TestClient,
    project_id: str,
    *,
    goal: str = "Write the fixture result",
    request_id: str = "request.one",
    revision: int = 1,
    scenario: str = "SUCCESS",
) -> Any:
    return client.post(
        f"{API}/projects/{project_id}/tasks",
        json={
            "expected_revision": revision,
            "goal": goal,
            "scenario": scenario,
            "client_request_id": request_id,
        },
        headers=WRITE,
    )


def wait_for(predicate: Callable[[], bool], *, seconds: float = 90.0) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.2)
    raise AssertionError("condition was not reached before timeout")


# ----------------------------------------------------------------- root and service


def test_absent_root_is_provisioned_with_every_fixed_store(tmp_path: Path) -> None:
    root = tmp_path / "fixture-root"

    with make_client(root) as client:
        status = client.get(f"{API}/status").json()

    assert stat.S_IMODE(root.lstat().st_mode) == 0o700
    assert root.lstat().st_uid == os.getuid()
    assert {path.name for path in root.iterdir()} == {*STORES, "runtime-owner.lock"}
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", FIXTURE_RUNTIME_ID, mode="FIXTURE_DISPATCH"
    )
    assert control.get_head().runtime_id == FIXTURE_RUNTIME_ID
    assert status["fixture_runtime_configured"] is True
    assert status["runtime"]["state"] == "NOT_STARTED"
    assert status["runtime"]["lock"] == "AVAILABLE"


def test_existing_root_is_only_validated_and_keeps_its_data(tmp_path: Path) -> None:
    root = tmp_path / "fixture-root"
    with make_client(root) as first:
        project = create_project(first)
    before = {name: (root / name).read_bytes() for name in STORES}

    with make_client(root) as second:
        listing = second.get(f"{API}/projects").json()

    assert listing["projects"] == [
        {"project_id": project["project_id"], "name": "Project one", "revision": 1}
    ]
    assert {name: (root / name).read_bytes() for name in STORES} == before


def test_status_without_a_root_answers_and_every_other_route_is_503(tmp_path: Path) -> None:
    app = create_app(None)
    with TestClient(app, base_url=BASE) as client:
        status = client.get(f"{API}/status")
        projects = client.get(f"{API}/projects")
        created = client.post(f"{API}/projects", json={"name": "x"}, headers=WRITE)
        runtime = client.post(f"{API}/runtime/start", json={}, headers=WRITE)

    assert status.status_code == 200
    assert status.json()["fixture_runtime_configured"] is False
    assert status.json()["runtime"] is None
    for response in (projects, created, runtime):
        assert response.status_code == 503
        assert response.json() == {
            "error": {
                "code": "fixture_runtime_not_configured",
                "message": "fixture runtime not configured",
            }
        }


def test_health_response_is_unchanged_with_and_without_a_root(client: TestClient) -> None:
    expected = {
        "status": "ok",
        "service": "agent-harness-control-plane",
        "product_runtime": {"available": False, "status": "not_implemented"},
    }

    assert client.get("/health").json() == expected
    with TestClient(create_app(None)) as bare:
        assert bare.get("/health").json() == expected


def partial_root(tmp_path: Path, drop: str) -> Path:
    root = tmp_path / "partial"
    provision_or_validate_fixture_root(root)
    (root / drop).unlink()
    return root


@pytest.mark.parametrize("missing", STORES)
def test_existing_root_missing_a_store_is_refused_and_never_repaired(
    tmp_path: Path, missing: str
) -> None:
    root = partial_root(tmp_path, missing)
    before = sorted(path.name for path in root.iterdir())

    with pytest.raises(FixtureRootError) as caught:
        create_app(root, port=PORT)

    assert "missing" in str(caught.value)
    assert str(root) not in str(caught.value)
    assert sorted(path.name for path in root.iterdir()) == before


def test_unsafe_roots_are_refused_without_touching_them(tmp_path: Path) -> None:
    group_writable = tmp_path / "group-writable"
    provision_or_validate_fixture_root(group_writable)
    group_writable.chmod(0o770)
    real = tmp_path / "real"
    provision_or_validate_fixture_root(real)
    link = tmp_path / "link"
    link.symlink_to(real)
    plain_file = tmp_path / "plain-file"
    plain_file.write_text("x")
    foreign = tmp_path / "foreign"
    provision_or_validate_fixture_root(foreign)
    (foreign / "submissions.sqlite").write_bytes(b"not sqlite" * 20)
    empty = tmp_path / "empty-directory"
    empty.mkdir(mode=0o700)

    for unsafe in (group_writable, link, plain_file, foreign, empty):
        with pytest.raises(FixtureRootError):
            provision_or_validate_fixture_root(unsafe)

    assert stat.S_IMODE(group_writable.lstat().st_mode) == 0o770
    assert list(empty.iterdir()) == []
    assert (foreign / "submissions.sqlite").read_bytes() == b"not sqlite" * 20
    assert link.is_symlink()


def test_provisioning_refuses_relative_missing_parent_and_unsafe_parent(tmp_path: Path) -> None:
    with pytest.raises(FixtureRootError):
        provision_or_validate_fixture_root(Path("relative-root"))
    with pytest.raises(FixtureRootError):
        provision_or_validate_fixture_root(tmp_path / "absent-parent" / "root")
    real = tmp_path / "real-parent"
    real.mkdir()
    link = tmp_path / "parent-link"
    link.symlink_to(real)
    with pytest.raises(FixtureRootError):
        provision_or_validate_fixture_root(link / "root")
    assert list(real.iterdir()) == []
    writable = tmp_path / "writable-parent"
    writable.mkdir()
    writable.chmod(0o777)
    with pytest.raises(FixtureRootError):
        provision_or_validate_fixture_root(writable / "root")
    assert list(writable.iterdir()) == []


def test_service_requires_the_explicit_test_only_opt_in(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        FixtureApplicationService.provision(tmp_path / "root")
    assert not (tmp_path / "root").exists()


# ------------------------------------------------------------------------ projects


def test_project_create_read_list_and_revision_history(client: TestClient) -> None:
    created = create_project(
        client,
        "Alpha",
        instructions="Project text",
        project_role_instructions="Role text",
        agent_instructions="Agent text",
    )

    assert created["revision"] == 1
    assert created["fixture_role_id"] == "fixture.role"
    assert created["fixture_agent_id"] == "fixture.agent"
    assert created["test_only"] is True
    project_id = created["project_id"]
    read = client.get(f"{API}/projects/{project_id}").json()
    assert read == created
    revision = client.get(f"{API}/projects/{project_id}/revisions/1").json()
    assert revision == created
    assert client.get(f"{API}/projects").json()["projects"] == [
        {"project_id": project_id, "name": "Alpha", "revision": 1}
    ]
    missing = client.get(f"{API}/projects/{project_id}/revisions/2")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "revision_not_found"
    assert client.get(f"{API}/projects/unknown-project").status_code == 404


def test_project_creation_pins_exactly_the_fixture_role_agent_and_snapshot(
    tmp_path: Path,
) -> None:
    root = tmp_path / "fixture-root"
    with make_client(root) as client:
        created = create_project(client, agent_instructions="")
    store = SQLiteConfigurationStore(root / "configuration.sqlite")

    project = store.get_latest_project(created["project_id"])
    snapshot = store.get_snapshot(created["project_id"], "snapshot.r1")

    assert project is not None and snapshot is not None
    assert project.enabled_role_ids == ("fixture.role",)
    assert project.enabled_agent_ids == ("fixture.agent",)
    assert project.enabled_plugin_ids == ()
    assert project.workspace_ref == "fixture-workspace"
    assert [item.agent_id for item in project.agent_instruction_overrides] == ["fixture.agent"]
    assert project.role_instruction_overrides == ()
    assert snapshot.project == project
    assert snapshot.created_at < datetime.now(UTC) - timedelta(seconds=5)


def test_project_revise_uses_expected_revision_and_reports_conflicts(
    client: TestClient,
) -> None:
    created = create_project(client, "Alpha", instructions="one")
    project_id = created["project_id"]

    revised = client.post(
        f"{API}/projects/{project_id}/revisions",
        json={"expected_revision": 1, "name": "Alpha", "instructions": "two"},
        headers=WRITE,
    )
    stale = client.post(
        f"{API}/projects/{project_id}/revisions",
        json={"expected_revision": 1, "name": "Alpha", "instructions": "three"},
        headers=WRITE,
    )

    assert revised.status_code == 201
    assert revised.json()["revision"] == 2
    assert revised.json()["instructions"] == "two"
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "stale_revision"
    assert stale.json()["error"]["current_revision"] == 2
    assert client.get(f"{API}/projects/{project_id}/revisions/1").json()["instructions"] == "one"
    assert client.get(f"{API}/projects/{project_id}").json()["revision"] == 2
    unknown = client.post(
        f"{API}/projects/unknown-project/revisions",
        json={"expected_revision": 1, "name": "x", "instructions": ""},
        headers=WRITE,
    )
    assert unknown.status_code == 404


def test_duplicate_client_project_id_and_revision_limit_conflict(client: TestClient) -> None:
    first = create_project(client, project_id="project.client")
    duplicate = client.post(
        f"{API}/projects", json={"name": "Again", "project_id": "project.client"}, headers=WRITE
    )

    assert first["project_id"] == "project.client"
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "project_exists"
    revision = 1
    for _ in range(63):
        response = client.post(
            f"{API}/projects/project.client/revisions",
            json={"expected_revision": revision, "name": "P", "instructions": ""},
            headers=WRITE,
        )
        assert response.status_code == 201
        revision += 1
    limit = client.post(
        f"{API}/projects/project.client/revisions",
        json={"expected_revision": 64, "name": "P", "instructions": ""},
        headers=WRITE,
    )
    assert limit.status_code == 409
    assert limit.json()["error"]["code"] == "revision_limit"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"name": ""},
        {"name": "   "},
        {"name": "x" * 129},
        {"name": "x", "instructions": "y" * 4001},
        {"name": "x", "instructions": "bad\x00byte"},
        {"name": "x", "extra": 1},
        {"name": 5},
        {"name": "x", "project_id": "Bad Id"},
    ],
)
def test_project_input_is_strictly_validated_with_fixed_errors(
    client: TestClient, body: dict[str, Any]
) -> None:
    response = client.post(f"{API}/projects", json=body, headers=WRITE)

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert "bad" not in response.text.lower().replace("bad id", "")
    assert client.get(f"{API}/projects").json()["projects"] == []


def test_unknown_validation_keys_are_not_echoed_as_fields(client: TestClient) -> None:
    key = "../../path/SECRET_SENTINEL"
    response = client.post(f"{API}/projects", json={"name": "safe", key: "value"}, headers=WRITE)

    assert response.status_code == 422
    assert "SECRET_SENTINEL" not in response.text
    assert response.json()["error"]["fields"] == []


def test_project_text_with_non_ascii_text_stays_within_the_submission_limits(
    client: TestClient,
) -> None:
    text = "\u00e9\u4e2d" * 2000
    created = create_project(
        client,
        instructions=text,
        project_role_instructions=text,
        agent_instructions=text,
    )

    response = submit(client, created["project_id"], goal="\u4e2d" * 1500)

    assert response.status_code == 201, response.text


# ------------------------------------------------------------------------- preview


def test_preview_lists_the_seven_layers_and_a_passing_preflight(client: TestClient) -> None:
    created = create_project(
        client,
        instructions="Project text",
        project_role_instructions="Role text",
        agent_instructions="Agent text",
    )

    response = client.get(
        f"{API}/projects/{created['project_id']}/preview", params={"goal": "Do the thing"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["revision"] == 1
    assert body["preflight_passed"] is True
    preview = body["preview"]
    assert [layer["layer_id"] for layer in preview["layers"]] == [
        "FIXED_POLICY",
        "GLOBAL",
        "ROLE_BASE",
        "PROJECT",
        "PROJECT_ROLE",
        "AGENT",
        "TASK",
    ]
    texts = {layer["layer_id"]: layer["text"] for layer in preview["layers"]}
    assert texts["PROJECT"] == "Project text"
    assert texts["PROJECT_ROLE"] == "Role text"
    assert texts["AGENT"] == "Agent text"
    assert texts["TASK"] == "Do the thing"
    assert "not precedence" in preview["ordering_notice"]
    assert "machine-enforced" in preview["enforcement_notice"]
    assert [check["status"] for check in preview["preflight"]["checks"]] == ["PASS"] * 5
    assert "credential" not in response.text.lower().replace("no credential", "")


def test_preview_of_a_revision_marks_empty_layers_and_rejects_bad_input(
    client: TestClient,
) -> None:
    created = create_project(client, instructions="First")
    project_id = created["project_id"]
    client.post(
        f"{API}/projects/{project_id}/revisions",
        json={"expected_revision": 1, "name": "Project one", "instructions": "Second"},
        headers=WRITE,
    )

    first = client.get(f"{API}/projects/{project_id}/preview", params={"revision": 1}).json()
    latest = client.get(f"{API}/projects/{project_id}/preview").json()

    assert first["revision"] == 1 and latest["revision"] == 2
    first_layers = {layer["layer_id"]: layer for layer in first["preview"]["layers"]}
    assert first_layers["PROJECT"]["text"] == "First"
    assert first_layers["PROJECT_ROLE"]["empty"] is True
    assert first_layers["TASK"]["empty"] is True
    assert client.get(f"{API}/projects/{project_id}/preview?revision=9").status_code == 404
    assert client.get(f"{API}/projects/{project_id}/preview?revision=0").status_code == 422
    assert client.get(f"{API}/projects/{project_id}/preview?goal=a%00b").status_code == 422
    assert client.get(f"{API}/projects/missing/preview").status_code == 404


def test_preflight_failure_refuses_submission_with_its_reasons(tmp_path: Path) -> None:
    root = tmp_path / "fixture-root"
    with make_client(root) as client:
        created = create_project(client)
        project_id = created["project_id"]
        store = SQLiteConfigurationStore(root / "configuration.sqlite")
        latest = store.get_latest_project(project_id)
        assert latest is not None
        broken = ProjectDefinition.model_validate(
            {
                **latest.model_dump(mode="python"),
                "config_revision": 2,
                "enabled_plugin_ids": ("plugin.unsupported",),
            }
        )
        store.save_project_revision(broken, 1)

        preview = client.get(f"{API}/projects/{project_id}/preview").json()
        refused = submit(client, project_id, revision=2)

    assert preview["preflight_passed"] is False
    assert refused.status_code == 422
    error = refused.json()["error"]
    assert error["code"] == "preflight_failed"
    assert {item["check_id"] for item in error["failed_checks"]} >= {"UNSUPPORTED_CATALOGS_ABSENT"}
    assert str(root) not in refused.text


# -------------------------------------------------------------------------- tasks


def test_submit_returns_the_submission_and_replays_the_same_request(client: TestClient) -> None:
    project_id = create_project(client)["project_id"]

    first = submit(client, project_id)
    replay = submit(client, project_id)

    assert first.status_code == 201
    assert replay.status_code == 200
    created = first.json()
    assert created["created"] is True
    assert replay.json() == {"created": False, "submission": created["submission"]}
    submission = created["submission"]
    assert (submission["submission_id"], submission["task_id"], submission["run_id"]) == derive_ids(
        "request.one"
    )
    assert submission["project_id"] == project_id
    assert submission["project_revision"] == 1
    assert submission["goal"] == "Write the fixture result"
    assert submission["scenario"] == "SUCCESS"
    assert submission["sequence"] == 1
    listing = client.get(f"{API}/projects/{project_id}/tasks").json()["tasks"]
    assert [item["submission_id"] for item in listing] == [submission["submission_id"]]


def test_same_client_request_id_with_a_different_body_conflicts(client: TestClient) -> None:
    project_id = create_project(client)["project_id"]
    other_id = create_project(client, "Other")["project_id"]
    assert submit(client, project_id).status_code == 201

    different_goal = submit(client, project_id, goal="Another goal")
    other_project = submit(client, other_id)

    for response in (different_goal, other_project):
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "client_request_conflict"
    assert len(client.get(f"{API}/projects/{project_id}/tasks").json()["tasks"]) == 1
    assert client.get(f"{API}/projects/{other_id}/tasks").json()["tasks"] == []


def test_stale_revision_unknown_project_scenarios_and_bad_input_are_refused(
    client: TestClient,
) -> None:
    project_id = create_project(client)["project_id"]
    client.post(
        f"{API}/projects/{project_id}/revisions",
        json={"expected_revision": 1, "name": "Project one", "instructions": "v2"},
        headers=WRITE,
    )

    stale = submit(client, project_id, revision=1)
    missing = submit(client, "missing-project")
    unknown_scenario = submit(client, project_id, revision=2, scenario="NOPE")
    disabled = submit(client, project_id, revision=2, scenario="UNSAFE_ACTION")
    blank = submit(client, project_id, revision=2, goal="   ")
    control = submit(client, project_id, revision=2, goal="bad\x07goal")
    long_goal = submit(client, project_id, revision=2, goal="g" * 2001)
    bad_id = submit(client, project_id, revision=2, request_id="Bad Request")

    assert stale.status_code == 409
    assert stale.json()["error"] == {
        "code": "stale_revision",
        "message": "the project was revised since the expected revision",
        "current_revision": 2,
    }
    assert missing.status_code == 404
    assert unknown_scenario.status_code == 422
    assert disabled.status_code == 422
    assert disabled.json()["error"]["code"] == "scenario_unavailable"
    for refused in (blank, control, long_goal, bad_id):
        assert refused.status_code == 422
    assert client.get(f"{API}/projects/{project_id}/tasks").json()["tasks"] == []


def test_enabled_scenarios_are_recorded_in_the_submission(tmp_path: Path) -> None:
    with make_client(tmp_path / "root", enabled_scenarios=("SUCCESS", "HOLD")) as client:
        project_id = create_project(client)["project_id"]
        held = submit(client, project_id, scenario="HOLD")
        status = client.get(f"{API}/status").json()

    assert held.status_code == 201
    assert held.json()["submission"]["scenario"] == "HOLD"
    assert status["enabled_scenarios"] == ["SUCCESS", "HOLD"]


def test_queued_list_and_detail_before_start_read_no_task_facts(
    client: TestClient, tmp_path: Path
) -> None:
    project_id = create_project(client)["project_id"]
    submission_id = submit(client, project_id).json()["submission"]["submission_id"]

    listing = client.get(f"{API}/projects/{project_id}/tasks").json()
    detail = client.get(f"{API}/projects/{project_id}/tasks/{submission_id}").json()

    row = listing["tasks"][0]
    assert row["status"] == "QUEUED"
    assert row["verified"] is True
    assert row["cancellation"] is None
    assert row["reports"] == []
    assert detail["status"]["status"] == "QUEUED"
    assert detail["dispatch"]["intent"] is None
    assert detail["task"]["read"] == "NOT_READ"
    assert detail["result"] is None and detail["evaluation"] is None
    assert detail["spec"]["scenario"] == "SUCCESS"
    assert detail["spec"]["acceptance_criteria"]
    assert not (tmp_path / "fixture-root" / "fixture-tasks-v1").exists()


def test_installed_owner_dispatches_the_task_to_a_verified_completed_closure(
    tmp_path: Path,
) -> None:
    root = tmp_path / "fixture-root"
    with make_client(root) as client:
        project_id = create_project(client)["project_id"]
        submission = submit(client, project_id, goal="Result goal").json()["submission"]
        submission_id = submission["submission_id"]
        url = f"{API}/projects/{project_id}/tasks/{submission_id}"

        started = client.post(f"{API}/runtime/start", json={}, headers=WRITE)
        assert started.status_code == 200, started.text
        runtime = started.json()["runtime"]
        assert runtime["state"] == "RUNNING"
        assert runtime["generation"] == 1
        assert runtime["process"] == "MATCH"
        assert "owner_token" not in started.text and "pid" not in started.text

        wait_for(lambda: client.get(url).json()["status"]["status"] == "COMPLETED")
        detail = client.get(url).json()
        listing = client.get(f"{API}/projects/{project_id}/tasks").json()["tasks"][0]

        stopped = client.post(f"{API}/runtime/stop", json={}, headers=WRITE)
        assert stopped.status_code == 200, stopped.text
        wait_for(lambda: client.get(f"{API}/runtime").json()["process"] == "ABSENT")
        after_stop = client.get(url).json()
        after_stop_row = client.get(f"{API}/projects/{project_id}/tasks").json()["tasks"][0]
        runtime_after = client.get(f"{API}/runtime").json()

    assert detail["status"] == {
        "status": "COMPLETED",
        "basis": "journal-verified Task closure",
        "verified": True,
        "cancellation": None,
        "cancellation_read": "NONE",
    }
    assert detail["task"]["task_state"] == "COMPLETED"
    assert detail["task"]["run_state"] == "COMPLETED"
    assert detail["task"]["invocation_phase"] == "RECEIVED"
    result = detail["result"]
    assert result["verified"] is True
    assert "Goal: Result goal" in result["text"]
    assert result["sha256"] == hashlib.sha256(result["text"].encode("ascii")).hexdigest()
    assert result["byte_count"] == len(result["text"])
    assert detail["evaluation"]["outcome"] == "PASSED"
    assert detail["evaluation"]["criteria"][0]["passed"] is True
    assert detail["dispatch"]["intent"]["owner_generation"] == 1
    report = detail["dispatch"]["reports"][0]
    assert report["label"] == "caller report"
    assert report["claimed_status"] == "CLOSED"
    assert report["audited_support"] == "JOURNAL_CLOSURE"
    assert listing["status"] == "COMPLETED"
    assert listing["verified"] is True
    assert runtime_after["state"] == "STOPPED"
    assert after_stop["status"]["status"] == "COMPLETED"
    assert after_stop_row["status"] == "COMPLETED"


def test_started_owner_with_a_task_in_flight_is_busy_not_a_fabricated_state(
    tmp_path: Path,
) -> None:
    root = tmp_path / "fixture-root"
    with make_client(root) as client:
        project_id = create_project(client)["project_id"]
        submission_id = submit(client, project_id).json()["submission"]["submission_id"]
        url = f"{API}/projects/{project_id}/tasks/{submission_id}"
        assert client.post(f"{API}/runtime/start", json={}, headers=WRITE).status_code == 200
        wait_for(lambda: client.get(url).json()["status"]["status"] == "COMPLETED")
        assert client.post(f"{API}/runtime/stop", json={}, headers=WRITE).status_code == 200
        wait_for(lambda: client.get(f"{API}/runtime").json()["process"] == "ABSENT")
        service: FixtureApplicationService = client.app.state.fixture_service  # type: ignore[attr-defined]

        with service._resources.preparer.prepare(submission_id):
            busy = client.get(url).json()
            busy_row = client.get(f"{API}/projects/{project_id}/tasks").json()["tasks"][0]

        recovered = client.get(url).json()

    assert busy["task"]["read"] == "BUSY"
    assert busy["status"]["status"] == "BUSY"
    assert busy["status"]["verified"] is False
    assert busy["result"] is None
    # A closure verified once is immutable, so the list may keep serving it from its cache.
    assert busy_row["status"] == "COMPLETED"
    assert recovered["status"]["status"] == "COMPLETED"


CRASH_SCRIPT = """
import os
import signal
import sys
from pathlib import Path

import agent_harness.runtime.fixture_dispatch_lane as lane
from agent_harness.runtime.fixture_owner import _OwnerCandidate
from agent_harness.runtime.fixture_resources import open_fixture_runtime_resources

root, runtime_id, command_id = sys.argv[1:4]
resources = open_fixture_runtime_resources(Path(root), runtime_id, fixture_test_only=True)


def die(*args, **keywords):
    os.kill(os.getpid(), signal.SIGKILL)


lane.visit_bound_fixture_dispatch = die
raise SystemExit(_OwnerCandidate(resources, lambda: False, None).run(command_id))
"""


def test_original_of_a_crashed_owner_is_unresolved_never_completed(tmp_path: Path) -> None:
    root = tmp_path / "fixture-root"
    with make_client(root) as client:
        project_id = create_project(client)["project_id"]
        submission_id = submit(client, project_id).json()["submission"]["submission_id"]
        store = SQLiteRuntimeControlStore(
            root / "runtime-control.sqlite", FIXTURE_RUNTIME_ID, mode="FIXTURE_DISPATCH"
        )
        now = datetime.now(UTC)
        command = RuntimeCommand(
            command_id="command.crash.start",
            runtime_id=FIXTURE_RUNTIME_ID,
            actor_ref="actor.test",
            operation="START",
            target_generation=0,
            requested_at=now,
            deadline=now + timedelta(seconds=120),
        )
        for attempt in range(50):
            try:
                store.apply(
                    RuntimeControlWriteRequest(
                        write_id=f"write.crash.{attempt}",
                        runtime_id=FIXTURE_RUNTIME_ID,
                        expected_revision=store.get_head().revision,
                        operation=RegisterCommand(command=command),
                    )
                )
                break
            except RuntimeControlStoreConflict:
                continue
        process = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-c",
                CRASH_SCRIPT,
                str(root),
                FIXTURE_RUNTIME_ID,
                "command.crash.start",
            ],
            env={},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        assert process.wait(60) == -9
        head = store.get_head()
        assert head.owner is not None and head.owner.state == "RUNNING"
        assert observe_process(head.owner.process).status == "ABSENT"

        url = f"{API}/projects/{project_id}/tasks/{submission_id}"
        detail = client.get(url).json()
        row = client.get(f"{API}/projects/{project_id}/tasks").json()["tasks"][0]
        runtime = client.get(f"{API}/runtime").json()

    assert detail["status"]["status"] == "UNRESOLVED", detail
    assert (
        detail["status"]["basis"] == "intent of an earlier owner generation without journal closure"
    )
    assert detail["dispatch"]["intent"]["owner_generation"] == 1
    assert detail["result"] is None and detail["evaluation"] is None
    assert detail["task"]["task_state"] is None
    assert row["status"] == "UNRESOLVED"
    assert runtime["state"] == "RUNNING"
    assert runtime["process"] == "ABSENT"


# ------------------------------------------------------------------------- runtime


class FakeController:
    """Stands in for the owner controller to exercise PENDING and refusal handling."""

    def __init__(self, head: RuntimeControlHead, outcome: str = "PENDING") -> None:
        self.head = head
        self.outcome = outcome
        self.inspections = 0
        self.commands: list[RuntimeCommand] = []

    def inspect(self) -> FixtureOwnerInspection:
        self.inspections += 1
        return FixtureOwnerInspection(
            observed_at=datetime.now(UTC), head=self.head, process=None, lock_status="AVAILABLE"
        )

    def _result(self, command: RuntimeCommand) -> FixtureOwnerCommandResult:
        self.commands.append(command)
        if self.outcome == "PENDING":
            record = RuntimeCommandRecord(command=command, outcome="PENDING")
        else:
            record = RuntimeCommandRecord(
                command=command,
                outcome="REJECTED",
                acknowledged_at=command.requested_at + timedelta(seconds=1),
                reason="refused for the test",
            )
        return FixtureOwnerCommandResult(
            command=record,
            registration_receipt=None,
            inspection=self.inspect(),
            wait_status="TIMED_OUT" if self.outcome == "PENDING" else "RESOLVED",
            spawned_candidate=True,
        )

    def start(self, command: RuntimeCommand) -> FixtureOwnerCommandResult:
        return self._result(command)

    def stop(self, command: RuntimeCommand) -> FixtureOwnerCommandResult:
        return self._result(command)


def test_pending_start_is_reported_as_pending_with_server_built_command(tmp_path: Path) -> None:
    with make_client(tmp_path / "root") as client:
        service: FixtureApplicationService = client.app.state.fixture_service  # type: ignore[attr-defined]
        fake = FakeController(
            RuntimeControlHead(runtime_id=FIXTURE_RUNTIME_ID, revision=0, last_generation=0)
        )
        service._controller = fake  # type: ignore[assignment]

        response = client.post(f"{API}/runtime/start", json={}, headers=WRITE)

    assert response.status_code == 202
    body = response.json()
    assert body["outcome"] == "PENDING"
    assert body["wait_status"] == "TIMED_OUT"
    command = fake.commands[0]
    assert command.operation == "START"
    assert command.actor_ref == "operator.local"
    assert command.target_generation == 0
    assert command.runtime_id == FIXTURE_RUNTIME_ID
    assert command.deadline - command.requested_at == timedelta(seconds=600)
    assert command.command_id.startswith("command.")


def test_status_does_not_probe_the_owner_lock_while_a_start_may_be_launching(
    tmp_path: Path,
) -> None:
    with make_client(tmp_path / "root") as client:
        service: FixtureApplicationService = client.app.state.fixture_service  # type: ignore[attr-defined]
        fake = FakeController(
            RuntimeControlHead(runtime_id=FIXTURE_RUNTIME_ID, revision=0, last_generation=0)
        )
        service._controller = fake  # type: ignore[assignment]
        assert client.post(f"{API}/runtime/start", json={}, headers=WRITE).status_code == 202
        probes_after_start = fake.inspections

        quiet = client.get(f"{API}/runtime").json()
        service._probe_quiet_until = 0.0
        probed = client.get(f"{API}/runtime").json()

    assert quiet["lock"] == "NOT_PROBED"
    assert quiet["state"] == "NOT_STARTED"
    assert fake.inspections == probes_after_start + 1
    assert probed["lock"] == "AVAILABLE"


def test_rejected_runtime_command_is_a_409_with_its_reason(tmp_path: Path) -> None:
    with make_client(tmp_path / "root") as client:
        service: FixtureApplicationService = client.app.state.fixture_service  # type: ignore[attr-defined]
        fake = FakeController(
            RuntimeControlHead(runtime_id=FIXTURE_RUNTIME_ID, revision=0, last_generation=0),
            outcome="REJECTED",
        )
        service._controller = fake  # type: ignore[assignment]

        response = client.post(f"{API}/runtime/start", json={}, headers=WRITE)

    assert response.status_code == 409
    assert response.json()["outcome"] == "REJECTED"
    assert response.json()["reason"] == "refused for the test"


def test_stop_before_any_start_is_a_409_and_registers_nothing(client: TestClient) -> None:
    response = client.post(f"{API}/runtime/stop", json={}, headers=WRITE)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "runtime_not_started"


# ---------------------------------------------------------------------- cancellation


class FakeCancellations:
    def __init__(self) -> None:
        self.requested: set[str] = set()

    def is_requested(self, submission_id: str) -> bool:
        return submission_id in self.requested

    def request(self, project_id: str, submission_id: str, actor_ref: str) -> bool:
        assert actor_ref == "operator.local"
        created = submission_id not in self.requested
        self.requested.add(submission_id)
        return created


def test_cancel_before_dispatch_uses_durable_facade_and_is_project_scoped(
    tmp_path: Path,
) -> None:
    root = tmp_path / "root"
    with make_client(root) as client:
        project_id = create_project(client)["project_id"]
        other_id = create_project(client, "Other")["project_id"]
        submission_id = submit(client, project_id).json()["submission"]["submission_id"]
        foreign = client.post(
            f"{API}/projects/{other_id}/tasks/{submission_id}/cancel", json={}, headers=WRITE
        )
        first = client.post(
            f"{API}/projects/{project_id}/tasks/{submission_id}/cancel", json={}, headers=WRITE
        )
        again = client.post(
            f"{API}/projects/{project_id}/tasks/{submission_id}/cancel", json={}, headers=WRITE
        )
        row = client.get(f"{API}/projects/{project_id}/tasks").json()["tasks"][0]
        missing = client.post(
            f"{API}/projects/{project_id}/tasks/submission.missing/cancel",
            json={},
            headers=WRITE,
        )
        service: FixtureApplicationService = client.app.state.fixture_service  # type: ignore[attr-defined]
        retained = service._resources.cancellations.get_request(submission_id)
        submission_bytes = (root / "submissions.sqlite").read_bytes()
        assert not (root / "fixture-tasks-v1").exists()

    with make_client(root) as restarted:
        replayed_status = restarted.get(
            f"{API}/projects/{project_id}/tasks/{submission_id}"
        ).json()["status"]

    assert foreign.status_code == 404
    assert missing.status_code == 404
    assert first.status_code == 202 and first.json()["created"] is True
    assert again.status_code == 200 and again.json()["created"] is False
    status = first.json()["task"]["status"]
    assert status["status"] == "NOT_DISPATCHED"
    assert status["cancellation"] == "NOT_DISPATCHED"
    assert row["status"] == "NOT_DISPATCHED"
    assert row["cancellation"] == "NOT_DISPATCHED"
    assert retained is not None
    assert retained.request.actor_ref == "operator.local"
    assert replayed_status["status"] == "NOT_DISPATCHED"
    assert replayed_status["cancellation_read"] == "REQUESTED"
    assert (root / "submissions.sqlite").read_bytes() == submission_bytes
    assert not (root / "fixture-tasks-v1").exists()


def test_failed_cancellation_read_is_busy_not_queued(tmp_path: Path) -> None:
    class Failing(FakeCancellations):
        def is_requested(self, submission_id: str) -> bool:
            raise StorageUnavailable("busy")

    with make_client(tmp_path / "root", cancellations=Failing()) as client:
        project_id = create_project(client)["project_id"]
        submit(client, project_id)

        row = client.get(f"{API}/projects/{project_id}/tasks").json()["tasks"][0]

    assert row["status"] == "BUSY"
    assert row["verified"] is False


def test_cancel_write_store_busy_returns_retryable_503(tmp_path: Path) -> None:
    class Failing(FakeCancellations):
        def request(self, project_id: str, submission_id: str, actor_ref: str) -> bool:
            raise StorageUnavailable("busy")

    with make_client(tmp_path / "root", cancellations=Failing()) as client:
        project_id = create_project(client)["project_id"]
        submission_id = submit(client, project_id).json()["submission"]["submission_id"]
        response = client.post(
            f"{API}/projects/{project_id}/tasks/{submission_id}/cancel", json={}, headers=WRITE
        )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "storage_busy"


# ------------------------------------------------------------------------ isolation


def test_task_routes_are_scoped_by_project(client: TestClient) -> None:
    first = create_project(client, "First")["project_id"]
    second = create_project(client, "Second")["project_id"]
    mine = submit(client, first, request_id="request.first").json()["submission"]["submission_id"]
    theirs = submit(client, second, request_id="request.second").json()["submission"][
        "submission_id"
    ]

    cross_detail = client.get(f"{API}/projects/{first}/tasks/{theirs}")
    own_detail = client.get(f"{API}/projects/{first}/tasks/{mine}")

    assert cross_detail.status_code == 404
    assert cross_detail.json()["error"]["code"] == "task_not_found"
    assert own_detail.status_code == 200
    assert {
        item["submission_id"]
        for item in client.get(f"{API}/projects/{first}/tasks").json()["tasks"]
    } == {mine}
    assert {
        item["submission_id"]
        for item in client.get(f"{API}/projects/{second}/tasks").json()["tasks"]
    } == {theirs}
    assert client.get(f"{API}/projects/{first}/tasks/unknown-task").status_code == 404


def test_listing_pages_newest_first(client: TestClient) -> None:
    project_id = create_project(client)["project_id"]
    for index in range(3):
        assert submit(client, project_id, request_id=f"request.n{index}").status_code == 201

    first = client.get(f"{API}/projects/{project_id}/tasks", params={"limit": 2}).json()
    second = client.get(
        f"{API}/projects/{project_id}/tasks",
        params={"limit": 2, "before_sequence": first["next_before_sequence"]},
    ).json()

    assert [item["sequence"] for item in first["tasks"]] == [3, 2]
    assert first["next_before_sequence"] == 2
    assert [item["sequence"] for item in second["tasks"]] == [1]
    assert second["next_before_sequence"] is None
    assert client.get(f"{API}/projects/{project_id}/tasks?limit=0").status_code == 422
    assert client.get(f"{API}/projects/{project_id}/tasks?limit=65").status_code == 422


# --------------------------------------------------------------------- GET purity


def test_status_does_not_recreate_a_deleted_owner_lock_file(tmp_path: Path) -> None:
    root = tmp_path / "fixture-root"
    with make_client(root) as client:
        (root / "runtime-owner.lock").unlink()
        before = tree(root)

        status = client.get(f"{API}/runtime")
        overview = client.get(f"{API}/status")

    assert status.status_code == 200
    assert status.json()["lock"] == "MISSING"
    assert overview.json()["runtime"]["lock"] == "MISSING"
    assert tree(root) == before


def test_paths_that_dodge_the_api_prefix_never_reach_a_route(client: TestClient) -> None:
    for path in ("//api/v1/status", "/API/v1/status", "/api//v1/status"):
        response = client.get(path)
        assert response.status_code in (307, 404, 403), (path, response.status_code)
        assert "fixture_runtime_configured" not in response.text


def test_get_routes_create_and_modify_no_file(tmp_path: Path) -> None:
    root = tmp_path / "fixture-root"
    with make_client(root) as client:
        project_id = create_project(client)["project_id"]
        submission_id = submit(client, project_id).json()["submission"]["submission_id"]
        assert client.post(f"{API}/runtime/start", json={}, headers=WRITE).status_code == 200
        wait_for(
            lambda: (
                client.get(f"{API}/projects/{project_id}/tasks/{submission_id}").json()["status"][
                    "status"
                ]
                == "COMPLETED"
            )
        )
        assert client.post(f"{API}/runtime/stop", json={}, headers=WRITE).status_code == 200
        wait_for(lambda: client.get(f"{API}/runtime").json()["process"] == "ABSENT")
        before = tree(root)

        responses = [
            client.get(f"{API}/status"),
            client.get(f"{API}/projects"),
            client.get(f"{API}/projects/{project_id}"),
            client.get(f"{API}/projects/{project_id}/revisions/1"),
            client.get(f"{API}/projects/{project_id}/preview"),
            client.get(f"{API}/projects/{project_id}/tasks"),
            client.get(f"{API}/projects/{project_id}/tasks/{submission_id}"),
            client.get(f"{API}/runtime"),
            client.get(f"{API}/projects/missing"),
            client.get(f"{API}/projects/{project_id}/tasks/submission.missing"),
        ]
        after = tree(root)

    assert [item.status_code for item in responses] == [200] * 8 + [404, 404]
    assert after == before


def test_queued_task_reads_never_create_task_directories(tmp_path: Path) -> None:
    root = tmp_path / "fixture-root"
    with make_client(root) as client:
        project_id = create_project(client)["project_id"]
        submission_id = submit(client, project_id).json()["submission"]["submission_id"]
        before = tree(root)

        for _ in range(3):
            client.get(f"{API}/projects/{project_id}/tasks")
            client.get(f"{API}/projects/{project_id}/tasks/{submission_id}")
        after = tree(root)

    assert after == before
    assert "fixture-tasks-v1" not in {name.split("/")[0] for name in after}


def test_get_rejects_a_missing_fixed_store_without_recreating_it(tmp_path: Path) -> None:
    root = tmp_path / "fixture-root"
    with make_client(root) as client:
        project_id = create_project(client)["project_id"]
        store = root / "submissions.sqlite"
        store.unlink()
        before = tree(root)

        response = client.get(f"{API}/projects/{project_id}/tasks")

        assert response.status_code == 503
        assert not store.exists()
        assert tree(root) == before


def test_get_rejects_a_foreign_configuration_symlink(tmp_path: Path) -> None:
    local_root = tmp_path / "local-root"
    foreign_root = tmp_path / "foreign-root"
    with make_client(foreign_root) as foreign_client:
        foreign_project = create_project(foreign_client, "Foreign")
        foreign_before = tree(foreign_root)
        with make_client(local_root) as local_client:
            create_project(local_client, "Local")
            configuration = local_root / "configuration.sqlite"
            configuration.unlink()
            configuration.symlink_to(foreign_root / "configuration.sqlite")
            before = tree(local_root)

            response = local_client.get(f"{API}/projects")

            assert response.status_code == 503
            assert foreign_project["project_id"] not in response.text
            assert tree(local_root) == before
        assert tree(foreign_root) == foreign_before


def test_get_rejects_a_replaced_fixture_root(tmp_path: Path) -> None:
    root = tmp_path / "fixture-root"
    foreign = tmp_path / "foreign-root"
    with make_client(root) as client, make_client(foreign) as foreign_client:
        create_project(foreign_client, "Foreign")
        displaced = tmp_path / "displaced-root"
        root.rename(displaced)
        root.symlink_to(foreign, target_is_directory=True)
        before = tree(foreign)

        response = client.get(f"{API}/projects")

        assert response.status_code == 503
        assert tree(foreign) == before


def test_detail_reads_existing_task_only_after_service_restart(tmp_path: Path) -> None:
    root = tmp_path / "fixture-root"
    with make_client(root) as client:
        project_id = create_project(client)["project_id"]
        submission_id = submit(client, project_id).json()["submission"]["submission_id"]
        url = f"{API}/projects/{project_id}/tasks/{submission_id}"
        assert client.post(f"{API}/runtime/start", json={}, headers=WRITE).status_code == 200
        wait_for(lambda: client.get(url).json()["status"]["status"] == "COMPLETED")
        assert client.post(f"{API}/runtime/stop", json={}, headers=WRITE).status_code == 200
        wait_for(lambda: client.get(f"{API}/runtime").json()["process"] == "ABSENT")

    manifest_path = next((root / "fixture-tasks-v1").rglob("fixture-submission.json"))
    task_directory = manifest_path.parent
    manifest = json.loads(manifest_path.read_text())
    assert manifest["submission_id"] == submission_id

    with make_client(root) as client:
        detail = client.get(url).json()
    assert detail["status"]["status"] == "COMPLETED"
    assert detail["status"]["verified"] is True

    foreign_root = tmp_path / "foreign-task-root"
    with make_client(foreign_root) as foreign_client:
        foreign_project = create_project(foreign_client, "Foreign task root")
        foreign_before = tree(foreign_root)
        displaced = tmp_path / "displaced-task-root"
        task_directory.rename(displaced)
        task_directory.symlink_to(foreign_root, target_is_directory=True)
        with make_client(root) as client:
            before = tree(root)
            response = client.get(url)
            after = tree(root)
        assert response.status_code == 200
        assert response.json()["status"]["status"] == "UNKNOWN"
        assert response.json()["status"]["verified"] is False
        assert foreign_project["project_id"] not in response.text
        assert after == before
        task_directory.unlink()
        displaced.rename(task_directory)
        assert tree(foreign_root) == foreign_before

    for missing_name in (
        None,
        "configuration.sqlite",
        "fixture-submission.json",
        "runtime-owner.lock",
        ".agent-harness-fixture-task.lock",
    ):
        missing_path = task_directory if missing_name is None else task_directory / missing_name
        backup = tmp_path / f"backup-{missing_name or 'task-root'}"
        if missing_name is None:
            task_directory.rename(backup)
        else:
            payload = missing_path.read_bytes()
            mode = stat.S_IMODE(missing_path.stat().st_mode)
            missing_path.unlink()
        with make_client(root) as client:
            before = tree(root)
            response = client.get(url)
            after = tree(root)
        assert response.status_code == 200, response.text
        detail = response.json()
        assert detail["status"]["status"] == "UNKNOWN"
        assert detail["status"]["verified"] is False
        assert detail["task"]["read"] == "UNKNOWN"
        assert after == before
        if missing_name is None:
            backup.rename(task_directory)
            assert task_directory.exists()
        else:
            with missing_path.open("xb") as handle:
                handle.write(payload)
            missing_path.chmod(mode)


# ---------------------------------------------------------------- write protection


def loopback_client(client: TestClient, host: str) -> TestClient:
    return TestClient(
        client.app,
        base_url=BASE,
        headers={"Host": host},
        raise_server_exceptions=False,
    )


@pytest.mark.parametrize(
    "host",
    [
        "evil.example",
        "evil.example:8765",
        "127.0.0.1:9999",
        "localhost:9999",
        "127.0.0.1",
        "localhost",
        "[::1]:8765",
        "0.0.0.0:8765",
        "127.0.0.1.evil.example:8765",
        "evil.example:8765@127.0.0.1:8765",
        "127.0.0.1:8765:1",
        "127.0.0.1:0",
    ],
)
def test_foreign_or_unbound_hosts_are_refused_on_every_api_route(
    client: TestClient, host: str
) -> None:
    project_id = create_project(client)["project_id"]
    other = loopback_client(client, host)

    for response in (
        other.get(f"{API}/status"),
        other.get(f"{API}/projects"),
        other.get(f"{API}/runtime"),
        other.post(f"{API}/projects", json={"name": "x"}, headers=WRITE),
        other.get(f"{API}/projects/{project_id}/tasks"),
    ):
        assert response.status_code == 403, (host, response.text)
        assert response.json()["error"]["code"] == "forbidden_host"
    assert len(client.get(f"{API}/projects").json()["projects"]) == 1


def test_localhost_authority_with_the_bound_port_is_accepted(client: TestClient) -> None:
    other = loopback_client(client, f"localhost:{PORT}")

    assert other.get(f"{API}/status").status_code == 200
    assert other.post(f"{API}/projects", json={"name": "x"}, headers=WRITE).status_code == 201


def test_duplicate_host_headers_are_refused(client: TestClient) -> None:
    response = client.get(
        f"{API}/status",
        headers=[("Host", f"127.0.0.1:{PORT}"), ("Host", "evil.example")],
    )

    assert response.status_code == 403


def test_app_without_a_known_port_accepts_any_loopback_port_only() -> None:
    app = create_app(None)
    with TestClient(app, base_url="http://127.0.0.1:4242") as ok:
        assert ok.get(f"{API}/status").status_code == 200
    with TestClient(app, base_url="http://localhost:1") as ok:
        assert ok.get(f"{API}/status").status_code == 200
    with TestClient(app, base_url="http://evil.example:4242") as bad:
        assert bad.get(f"{API}/status").status_code == 403


@pytest.mark.parametrize(
    ("headers", "content", "status", "code"),
    [
        ({"Origin": "http://evil.example"}, None, 403, "forbidden_origin"),
        ({"Origin": f"http://127.0.0.1:{PORT + 1}"}, None, 403, "forbidden_origin"),
        ({"Origin": "null"}, None, 403, "forbidden_origin"),
        ({"Origin": f"https://127.0.0.1:{PORT}"}, None, 403, "forbidden_origin"),
        ({"Sec-Fetch-Site": "cross-site"}, None, 403, "forbidden_origin"),
        ({"Sec-Fetch-Site": "same-site"}, None, 403, "forbidden_origin"),
        ({"X-Agent-Harness": "0"}, None, 403, "missing_request_header"),
        ({"X-Agent-Harness": ""}, None, 403, "missing_request_header"),
        ({"X-Agent-Harness": None}, None, 403, "missing_request_header"),
        ({"Content-Type": "text/plain"}, b'{"name":"x"}', 415, "unsupported_content_type"),
        (
            {"Content-Type": "application/x-www-form-urlencoded"},
            b"name=x",
            415,
            "unsupported_content_type",
        ),
        (
            {"Content-Type": "multipart/form-data; boundary=x"},
            b"--x--",
            415,
            "unsupported_content_type",
        ),
        (
            {"Content-Type": "application/json; charset=latin-1"},
            b'{"name":"x"}',
            415,
            "unsupported_content_type",
        ),
        ({"Content-Type": "application/jsonx"}, b'{"name":"x"}', 415, "unsupported_content_type"),
        ({"Content-Type": None}, b'{"name":"x"}', 415, "unsupported_content_type"),
    ],
)
def test_write_protection_matrix_refuses_without_changing_state(
    client: TestClient,
    headers: dict[str, str | None],
    content: bytes | None,
    status: int,
    code: str,
) -> None:
    sent: dict[str, str] = {"X-Agent-Harness": "1", "Content-Type": "application/json"}
    for name, value in headers.items():
        if value is None:
            sent.pop(name, None)
        else:
            sent[name] = value
    body = content if content is not None else b'{"name":"x"}'

    response = client.post(f"{API}/projects", content=body, headers=sent)

    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code
    assert client.get(f"{API}/projects").json()["projects"] == []


def test_same_origin_and_charset_variants_are_accepted(client: TestClient) -> None:
    same_origin = client.post(
        f"{API}/projects",
        content=b'{"name":"one"}',
        headers={**WRITE, "Content-Type": "application/json", "Origin": BASE},
    )
    charset = client.post(
        f"{API}/projects",
        content=b'{"name":"two"}',
        headers={**WRITE, "Content-Type": "application/json; charset=utf-8"},
    )

    assert same_origin.status_code == 201
    assert charset.status_code == 201


def test_write_routes_with_a_foreign_origin_are_refused_on_every_write_route(
    client: TestClient,
) -> None:
    project_id = create_project(client)["project_id"]
    foreign = {**WRITE, "Origin": "http://evil.example"}
    targets = [
        f"{API}/projects",
        f"{API}/projects/{project_id}/revisions",
        f"{API}/projects/{project_id}/tasks",
        f"{API}/projects/{project_id}/tasks/submission.x/cancel",
        f"{API}/runtime/start",
        f"{API}/runtime/stop",
    ]

    for target in targets:
        response = client.post(target, json={}, headers=foreign)
        assert response.status_code == 403, target
    assert client.get(f"{API}/runtime").json()["state"] == "NOT_STARTED"


def test_non_get_methods_other_than_post_are_not_routes(client: TestClient) -> None:
    for method in ("PUT", "PATCH", "DELETE"):
        response = client.request(method, f"{API}/projects", headers=WRITE, json={"name": "x"})
        assert response.status_code == 405
    options = client.options(
        f"{API}/projects",
        headers={
            "Origin": "http://evil.example",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert options.status_code in (403, 405)


def test_no_cors_header_is_ever_emitted(client: TestClient) -> None:
    responses = [
        client.get(f"{API}/status", headers={"Origin": "http://evil.example"}),
        client.get(f"{API}/status"),
        client.post(f"{API}/projects", json={"name": "x"}, headers=WRITE),
        client.post(
            f"{API}/projects",
            json={"name": "x"},
            headers={**WRITE, "Origin": "http://evil.example"},
        ),
        client.get("/health", headers={"Origin": "http://evil.example"}),
    ]

    for response in responses:
        assert not [name for name in response.headers if name.lower().startswith("access-control")]


def test_oversized_bodies_are_refused_before_validation(client: TestClient) -> None:
    declared = client.post(
        f"{API}/projects",
        content=b"{" + b" " * (MAX_BODY_BYTES + 10) + b"}",
        headers={**WRITE, "Content-Type": "application/json"},
    )

    def chunks() -> Iterator[bytes]:
        for _ in range(4):
            yield b" " * (MAX_BODY_BYTES // 2)

    chunked = client.post(
        f"{API}/projects",
        content=chunks(),
        headers={**WRITE, "Content-Type": "application/json"},
    )

    assert declared.status_code == 413
    assert chunked.status_code == 413
    assert client.get(f"{API}/projects").json()["projects"] == []


def test_malformed_json_and_errors_never_echo_input_or_paths(
    client: TestClient, tmp_path: Path
) -> None:
    broken = client.post(
        f"{API}/projects",
        content=b'{"name": "secret-value"',
        headers={**WRITE, "Content-Type": "application/json"},
    )
    wrong = client.post(
        f"{API}/projects", json={"name": "ok", "secret": "secret-value"}, headers=WRITE
    )

    for response in (broken, wrong):
        assert response.status_code == 422
        assert "secret-value" not in response.text
        assert str(tmp_path) not in response.text
        assert "Traceback" not in response.text
    assert set(wrong.json()["error"]) == {"code", "message", "fields"}


def test_unexpected_failures_return_a_fixed_error_without_details(tmp_path: Path) -> None:
    with make_client(tmp_path / "root") as client:
        service: FixtureApplicationService = client.app.state.fixture_service  # type: ignore[attr-defined]

        def explode(*args: Any, **keywords: Any) -> None:
            raise RuntimeError(f"secret path {tmp_path}")

        setattr(service, "list_projects", explode)
        response = client.get(f"{API}/projects")

    assert response.status_code == 500
    assert response.json() == {
        "error": {"code": "internal_error", "message": "the request could not be completed"}
    }


# ------------------------------------------------------------------------- helpers


def test_ascii_rendering_escapes_control_and_non_ascii_bytes_and_truncates() -> None:
    text, truncated = render_ascii_text(b"ok\nline\x00\x1b\xc3\xa9\x7f")

    assert text == "ok\nline\\x00\\x1b\\xc3\\xa9\\x7f"
    assert truncated is False
    long_text, long_truncated = render_ascii_text(b"a" * 5000, limit=4096)
    assert len(long_text) == 4096 and long_truncated is True


def test_client_request_ids_derive_stable_distinct_identifiers() -> None:
    first = derive_ids("request.a")
    again = derive_ids("request.a")
    other = derive_ids("request.b")

    assert first == again
    assert set(first).isdisjoint(other)
    assert first[0].startswith("submission.") and first[1].startswith("task.")
    assert first[2].startswith("run.")
