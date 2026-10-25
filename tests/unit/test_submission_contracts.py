from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from datetime import UTC, datetime
from typing import Any

import pytest
from fixture_task_specs import make_spec
from pydantic import ValidationError

from agent_harness.contracts import FixtureSubmissionRequest, RunScope


def request_data(**changes: Any) -> dict[str, Any]:
    spec_json = changes.pop("spec_json", "{}")
    try:
        spec_sha256 = hashlib.sha256(_canonical(spec_json).encode("ascii")).hexdigest()
    except (TypeError, ValueError, json.JSONDecodeError):
        spec_sha256 = "0" * 64
    data: dict[str, Any] = {
        "test_only": True,
        "submission_id": "submission.example",
        "runtime_id": "runtime.example",
        "actor_ref": "actor.example",
        "requested_at": "2026-10-25T09:00:00+02:00",
        "scope": {
            "project_id": "project.example",
            "task_id": "task.example",
            "run_id": "run.example",
        },
        "spec_json": spec_json,
        "spec_sha256": spec_sha256,
    }
    data.update(changes)
    return data


def _canonical(value: str) -> str:
    decoded = json.loads(value)
    return json.dumps(
        decoded,
        ensure_ascii=True,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def _assert_invalid(data: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        FixtureSubmissionRequest.model_validate(data)


def test_opaque_empty_payload_is_valid_and_digest_is_deterministic() -> None:
    model = FixtureSubmissionRequest.model_validate(request_data())
    assert model.spec_json == "{}"
    assert model.spec_sha256 == hashlib.sha256(b"{}").hexdigest()
    assert len(model.request_sha256) == 64
    assert "request_sha256" not in FixtureSubmissionRequest.model_fields
    assert "request_sha256" not in FixtureSubmissionRequest.model_json_schema()["properties"]
    assert "request_sha256" not in model.model_dump(mode="json")


def test_supported_python_json_paths_and_normalized_identity() -> None:
    first = FixtureSubmissionRequest.model_validate(
        request_data(spec_json=' { "z" : 2, "a" : [true, "value"] } ')
    )
    second = FixtureSubmissionRequest.model_validate(
        request_data(spec_json='{"a":[true,"value"],"z":2}')
    )
    assert first.spec_json == '{"a":[true,"value"],"z":2}'
    assert first == second
    assert first.request_sha256 == second.request_sha256
    assert (
        FixtureSubmissionRequest.model_validate(
            request_data(requested_at="2026-10-25T07:00:00Z", spec_json=first.spec_json)
        ).request_sha256
        == first.request_sha256
    )

    restored = FixtureSubmissionRequest.model_validate_json(first.model_dump_json())
    assert restored == first
    assert restored.request_sha256 == first.request_sha256
    assert restored.scope == RunScope(
        project_id="project.example", task_id="task.example", run_id="run.example"
    )


def test_payload_digest_and_complete_request_identity() -> None:
    original = FixtureSubmissionRequest.model_validate(request_data())
    variants: list[dict[str, Any]] = []
    for field, value in (
        ("submission_id", "submission.other"),
        ("runtime_id", "runtime.other"),
        ("actor_ref", "actor.other"),
        ("requested_at", "2026-10-25T08:00:00Z"),
        (
            "scope",
            {"project_id": "project.other", "task_id": "task.example", "run_id": "run.example"},
        ),
    ):
        changed = original.model_dump(mode="python")
        changed[field] = value
        variants.append(changed)

    changed_payload = request_data(spec_json='{"opaque":true}')
    variants.append(changed_payload)
    for variant in variants:
        assert (
            FixtureSubmissionRequest.model_validate(variant).request_sha256
            != original.request_sha256
        )

    _assert_invalid(request_data(spec_sha256="0" * 64))
    _assert_invalid(request_data(spec_json="{}", spec_sha256="A" * 64))
    raw_spaced = " { } "
    raw_digest = hashlib.sha256(raw_spaced.encode("ascii")).hexdigest()
    _assert_invalid(request_data(spec_json=raw_spaced, spec_sha256=raw_digest))


def test_fixture_flag_ids_timestamps_and_nested_data_are_strict_and_frozen() -> None:
    for flag in (False, 1, 0, "true", "1"):
        _assert_invalid(request_data(test_only=flag))
    for field, value in (
        ("submission_id", "Uppercase"),
        ("runtime_id", ""),
        ("actor_ref", 3),
        (
            "scope",
            {"project_id": "Project.invalid", "task_id": "task.example", "run_id": "run.example"},
        ),
        (
            "scope",
            {"project_id": "project.example", "task_id": "task.example", "run_id": True},
        ),
        ("schema_version", True),
        ("schema_version", 2),
        ("requested_at", 1798156800),
        ("requested_at", "2026-10-25T09:00:00"),
    ):
        _assert_invalid(request_data(**{field: value}))

    future = request_data(requested_at="2100-01-01T00:00:00Z")
    historical = request_data(requested_at="1900-01-01T00:00:00Z")
    assert FixtureSubmissionRequest.model_validate(future).requested_at.year == 2100
    assert FixtureSubmissionRequest.model_validate(historical).requested_at.year == 1900

    model = FixtureSubmissionRequest.model_validate(request_data())
    assert model.requested_at == datetime(2026, 10, 25, 7, tzinfo=UTC)
    with pytest.raises(ValidationError):
        model.scope.project_id = "project.changed"


def test_spec_json_rejects_noncanonical_json_failures() -> None:
    invalid = (
        '{"x":1,"x":2}',
        "NaN",
        '{"x":Infinity}',
        "[]",
        '{"x":1.0000000000000001}',
        '{"x":9007199254740993.0}',
        '{"x":1e-999}',
        '{"x":"\\ud800"}',
        '{"x":"\\udfff"}',
    )
    for value in invalid:
        _assert_invalid(request_data(spec_json=value))
    nested = '{"x":' + "[" * 257 + "0" + "]" * 257 + "}"
    _assert_invalid(request_data(spec_json=nested))

    with pytest.raises(ValidationError):
        FixtureSubmissionRequest.model_validate(request_data(spec_json="\ud800"))
    with pytest.raises(ValidationError):
        FixtureSubmissionRequest.model_validate({**request_data(), "spec_json": 12})


def test_raw_and_normalized_byte_limits_include_exact_boundaries() -> None:
    limit = 1_048_576
    exact_raw = "{}" + " " * (limit - 2)
    assert len(exact_raw.encode("utf-8")) == limit
    assert (
        FixtureSubmissionRequest.model_validate(request_data(spec_json=exact_raw)).spec_json == "{}"
    )
    _assert_invalid(request_data(spec_json=exact_raw + " "))

    prefix = '{"x":"'
    suffix = '"}'
    exact_normalized = prefix + "a" * (limit - len(prefix) - len(suffix)) + suffix
    assert len(exact_normalized.encode("ascii")) == limit
    assert (
        FixtureSubmissionRequest.model_validate(request_data(spec_json=exact_normalized)).spec_json
        == exact_normalized
    )
    _assert_invalid(request_data(spec_json=exact_normalized + " "))

    expanded_exact = prefix + "\u00e9" * 174_761 + "aa" + suffix
    assert len(expanded_exact.encode("utf-8")) < limit
    assert len(_canonical(expanded_exact).encode("ascii")) == limit
    assert FixtureSubmissionRequest.model_validate(
        request_data(spec_json=expanded_exact)
    ).spec_json == _canonical(expanded_exact)
    expanded_over = prefix + "\u00e9" * 174_761 + "aaa" + suffix
    assert len(expanded_over.encode("utf-8")) < limit
    assert len(_canonical(expanded_over).encode("ascii")) == limit + 1
    _assert_invalid(request_data(spec_json=expanded_over))

    expanded = '{"x":"' + "\u00e9" * 180_000 + '"}'
    assert len(expanded.encode("utf-8")) < limit
    assert len(_canonical(expanded).encode("ascii")) > limit
    _assert_invalid(request_data(spec_json=expanded))


def test_fixture_task_spec_digest_matches_without_running_it() -> None:
    fixture_spec = make_spec()
    canonical = json.dumps(
        fixture_spec.model_dump(mode="json"),
        ensure_ascii=True,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    digest = hashlib.sha256(canonical.encode("ascii")).hexdigest()
    request = FixtureSubmissionRequest.model_validate(
        request_data(spec_json=canonical, spec_sha256=digest, scope=fixture_spec.scope.model_dump())
    )
    assert request.spec_sha256 == fixture_spec.digest == digest
    assert request.scope == fixture_spec.scope


def test_pure_contract_import_does_not_load_execution_or_storage_modules() -> None:
    script = """
import sys
from agent_harness.contracts.submission import FixtureSubmissionRequest
assert FixtureSubmissionRequest.__name__ == 'FixtureSubmissionRequest'
assert 'agent_harness.core' not in sys.modules
assert 'agent_harness.providers.fake' not in sys.modules
assert not any(name.startswith('agent_harness.state') for name in sys.modules)
assert 'sqlite3' not in sys.modules
"""
    result = subprocess.run(
        [sys.executable, "-I", "-c", script],
        capture_output=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr.decode("ascii", errors="replace")
    assert result.stdout == b"" and result.stderr == b""
