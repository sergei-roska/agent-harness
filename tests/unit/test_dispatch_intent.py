from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from agent_harness.contracts.execution import RunScope
from agent_harness.state.dispatch import FixtureDispatchIntent
from agent_harness.state.submissions import FixtureSubmissionReceipt


def _root(receipt: FixtureSubmissionReceipt) -> str:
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
    return f"fixture-tasks-v1/{hashlib.sha256(encoded).hexdigest()}"


def _data(**changes: Any) -> dict[str, Any]:
    receipt = FixtureSubmissionReceipt(
        runtime_id="runtime.intent",
        submission_id="submission.intent",
        scope=RunScope(project_id="project.intent", task_id="task.intent", run_id="run.intent"),
        sequence=1,
        request_sha256="1" * 64,
        recorded_at=datetime(2026, 10, 25, 9, tzinfo=UTC),
    )
    data: dict[str, Any] = {
        "test_only": True,
        "intent_id": "intent.example",
        "submission_receipt": receipt.model_dump(mode="python"),
        "owner_identity": {
            "runtime_id": "runtime.intent",
            "generation": 2,
            "owner_token": "a" * 64,
        },
        "control_revision": 3,
        "start_command_id": "command.start",
        "requested_at": "2026-10-25T10:00:00+03:00",
        "spec_sha256": "2" * 64,
        "history_sha256": "3" * 64,
        "prepared_project_revision": 1,
        "snapshot_id": "snapshot.intent",
        "relative_task_root": _root(receipt),
    }
    data.update(changes)
    return data


def _invalid(data: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        FixtureDispatchIntent.model_validate(data)


def test_supported_python_json_schema_and_normalized_hash() -> None:
    first = FixtureDispatchIntent.model_validate(_data())
    second = FixtureDispatchIntent.model_validate_json(
        json.dumps(first.model_dump(mode="json"), ensure_ascii=True)
    )
    assert first == second
    assert first.intent_sha256 == second.intent_sha256
    assert len(first.intent_sha256) == 64
    assert "intent_sha256" not in FixtureDispatchIntent.model_fields
    assert "intent_sha256" not in FixtureDispatchIntent.model_json_schema()["properties"]
    assert "intent_sha256" not in first.model_dump(mode="json")
    assert first.requested_at == datetime(2026, 10, 25, 7, tzinfo=UTC)
    schema = FixtureDispatchIntent.model_json_schema()
    assert schema["properties"]["schema_version"]["const"] == 1


def test_strict_fields_runtime_and_exact_mapping() -> None:
    for flag in (False, 1, 0, "true"):
        _invalid(_data(test_only=flag))
    for field, value in (
        ("schema_version", True),
        ("schema_version", 2),
        ("intent_id", "Uppercase"),
        ("start_command_id", 4),
        ("control_revision", True),
        ("control_revision", 0),
        ("control_revision", 2**63),
        ("prepared_project_revision", 1.0),
        ("prepared_project_revision", 65),
        ("spec_sha256", "A" * 64),
        ("history_sha256", "x" * 64),
        ("requested_at", 1798156800),
        ("requested_at", "2026-10-25T09:00:00"),
        ("unknown", "value"),
        ("relative_task_root", "/tmp/task"),
        ("relative_task_root", "fixture-tasks-v1/wrong"),
    ):
        _invalid(_data(**{field: value}))
    _invalid(
        _data(
            owner_identity={
                "runtime_id": "runtime.other",
                "generation": 2,
                "owner_token": "a" * 64,
            }
        )
    )


def test_frozen_nested_data_and_every_retained_field_changes_digest() -> None:
    original = FixtureDispatchIntent.model_validate(_data())
    with pytest.raises(ValidationError):
        original.owner_identity.generation = 3

    changes = (
        {"intent_id": "intent.changed"},
        {"submission_receipt": {**_data()["submission_receipt"], "sequence": 2}},
        {"owner_identity": {**_data()["owner_identity"], "generation": 3}},
        {"control_revision": 4},
        {"start_command_id": "command.other"},
        {"requested_at": "2026-10-25T08:00:00Z"},
        {"spec_sha256": "4" * 64},
        {"history_sha256": "5" * 64},
        {"prepared_project_revision": 2},
        {"snapshot_id": "snapshot.other"},
    )
    for change in changes:
        assert FixtureDispatchIntent.model_validate({**_data(), **change}).intent_sha256 != (
            original.intent_sha256
        )

    injected = original.model_dump(mode="python")
    injected["intent_sha256"] = original.intent_sha256
    _invalid(injected)


def test_mapping_varies_independently_with_runtime_project_and_task() -> None:
    base = FixtureDispatchIntent.model_validate(_data())
    for field, value in (
        ("runtime_id", "runtime.other"),
        ("project_id", "project.other"),
        ("task_id", "task.other"),
    ):
        receipt = base.submission_receipt.model_dump(mode="python")
        if field == "runtime_id":
            receipt[field] = value
        else:
            receipt["scope"][field] = value
        if field == "runtime_id":
            owner = base.owner_identity.model_copy(update={"runtime_id": value})
            overrides = {"owner_identity": owner.model_dump(mode="python")}
        else:
            overrides = {}
        updated_receipt = FixtureSubmissionReceipt.model_validate(receipt)
        expected = _root(updated_receipt)
        model = FixtureDispatchIntent.model_validate(
            {
                **base.model_dump(mode="python"),
                **overrides,
                "submission_receipt": receipt,
                "relative_task_root": expected,
            }
        )
        assert model.relative_task_root == expected
        assert expected != base.relative_task_root


def test_genuine_preparation_result_interoperates_without_running_graph(tmp_path: Path) -> None:
    from test_fixture_preparation import _seed_source, _spec, _submit

    from agent_harness.control_plane.fixture_preparation import FixtureTaskPreparer

    spec = _spec()
    source = _seed_source(tmp_path / "source.sqlite", spec)
    state_root = tmp_path / "state"
    state_root.mkdir(mode=0o700)
    _submit(state_root, source, spec, "submission.prepare-intent")
    with FixtureTaskPreparer(state_root, "runtime.prepare", source).prepare(
        "submission.prepare-intent"
    ) as prepared:
        intent = FixtureDispatchIntent.model_validate(
            {
                **_data(),
                "submission_receipt": prepared.result.receipt.model_dump(mode="python"),
                "owner_identity": {
                    "runtime_id": prepared.result.receipt.runtime_id,
                    "generation": 1,
                    "owner_token": "b" * 64,
                },
                "spec_sha256": prepared.result.spec_sha256,
                "history_sha256": prepared.result.history_sha256,
                "prepared_project_revision": prepared.result.prepared_project_revision,
                "snapshot_id": prepared.result.snapshot_id,
                "relative_task_root": prepared.result.relative_task_root,
            }
        )
        assert intent.relative_task_root == prepared.result.relative_task_root
        assert intent.spec_sha256 == prepared.result.spec_sha256


def test_import_and_construction_load_no_runtime_or_provider_and_do_no_io() -> None:
    script = """
import builtins
import sys
import time
from agent_harness.state.dispatch import FixtureDispatchIntent

def denied(*args, **kwargs):
    raise AssertionError('unexpected IO or clock read')

builtins.open = denied
time.time = denied
import os
os.open = denied
data = {
    'test_only': True, 'intent_id': 'intent.example',
    'submission_receipt': {
        'runtime_id': 'runtime.intent', 'submission_id': 'submission.intent',
        'scope': {'project_id': 'project.intent', 'task_id': 'task.intent', 'run_id': 'run.intent'},
        'sequence': 1, 'request_sha256': '1' * 64, 'recorded_at': '2026-10-25T07:00:00Z',
    },
    'owner_identity': {'runtime_id': 'runtime.intent', 'generation': 1, 'owner_token': 'a' * 64},
    'control_revision': 1, 'start_command_id': 'command.start',
    'requested_at': '2026-10-25T07:00:00Z', 'spec_sha256': '2' * 64,
    'history_sha256': '3' * 64, 'prepared_project_revision': 1,
    'snapshot_id': 'snapshot.intent',
}
import hashlib
import json
mapping = {
    'mapping_version': 1,
    'runtime_id': 'runtime.intent',
    'project_id': 'project.intent',
    'task_id': 'task.intent',
}
encoded = json.dumps(
    mapping,
    ensure_ascii=True,
    allow_nan=False,
    separators=(',', ':'),
    sort_keys=True,
).encode('ascii')
key = hashlib.sha256(encoded).hexdigest()
data['relative_task_root'] = 'fixture-tasks-v1/' + key
FixtureDispatchIntent.model_validate(data)
forbidden_modules = (
    'agent_harness.core',
    'agent_harness.providers',
    'agent_harness.control_plane',
    'agent_harness.runtime',
    'agent_harness.state.sqlite_runtime_control',
    'agent_harness.state.sqlite_submissions',
    'agent_harness.control_plane.fixture_preparation',
)
for forbidden in forbidden_modules:
    loaded = any(
        name == forbidden or name.startswith(forbidden + '.')
        for name in sys.modules
    )
    assert not loaded, forbidden
"""
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=root,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
