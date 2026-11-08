"""Tests for typed owner-mediated process-use request values."""

from __future__ import annotations

import asyncio
from dataclasses import FrozenInstanceError, fields
from typing import cast

import pytest

from agent_harness.contracts.execution import RunScope
from agent_harness.contracts.runtime import RuntimeOwnerIdentity
from agent_harness.providers.codex.client import AppServerReader, AppServerStdin, AppServerStreams
from agent_harness.runtime.product_process_use_requests import (
    HeldProfileLockIdentity,
    ProcessUseLaunchPlacement,
    ProcessUseResolutionRequest,
    ProcessUseTerminalReply,
    QuotaProcessUseLaunchRequest,
    TaskProcessUseLaunchRequest,
)
from agent_harness.state.invocations import ProviderInvocationKey


class FakeWriter:
    def write(self, data: bytes) -> None:
        del data

    async def drain(self) -> None:
        return None


def _profile_lock() -> HeldProfileLockIdentity:
    return HeldProfileLockIdentity(
        profile_id="profile.main",
        device=1,
        inode=2,
        uid=1000,
        file_type=32768,
        mode=384,
        link_count=1,
    )


def _task_request(**overrides: object) -> TaskProcessUseLaunchRequest:
    values: dict[str, object] = {
        "request_id": "request.one",
        "runtime_id": "runtime.main",
        "generation_id": "1",
        "capsule_digest": "a" * 64,
        "provider_id": "provider.codex",
        "profile_id": "profile.main",
        "settings_digest": "b" * 64,
        "argv": ["/usr/bin/codex", "app-server"],
        "environment": {"PATH": "/usr/bin", "MODE": "offline"},
        "cwd": "/tmp/project",
        "profile_lock": _profile_lock(),
        "invocation_key": ProviderInvocationKey(
            scope=RunScope(project_id="project.one", task_id="task.one", run_id="run.one"),
            attempt_id="attempt.one",
            request_id="provider-request.one",
        ),
        "attempt_id": "attempt.one",
        "plan_digest": "c" * 64,
    }
    values.update(overrides)
    return TaskProcessUseLaunchRequest(**values)  # type: ignore[arg-type]


def _quota_request(**overrides: object) -> QuotaProcessUseLaunchRequest:
    values: dict[str, object] = {
        "request_id": "request.quota",
        "runtime_id": "runtime.main",
        "generation_id": "1",
        "capsule_digest": "a" * 64,
        "provider_id": "provider.codex",
        "profile_id": "profile.main",
        "settings_digest": "b" * 64,
        "argv": ("/usr/bin/codex", "app-server"),
        "environment": {"PATH": "/usr/bin"},
        "cwd": "/tmp/project",
        "profile_lock": _profile_lock(),
        "observation_id": "observation.one",
    }
    values.update(overrides)
    return QuotaProcessUseLaunchRequest(**values)  # type: ignore[arg-type]


def test_task_request_validates_exact_attempt_and_plan_identity() -> None:
    request = _task_request()
    assert request.invocation_key.attempt_id == request.attempt_id
    assert request.plan_digest == "c" * 64

    with pytest.raises(ValueError, match="Attempt ID does not match"):
        _task_request(attempt_id="attempt.other")
    with pytest.raises(ValueError, match="plan digest"):
        _task_request(plan_digest="not-a-digest")
    with pytest.raises(TypeError, match="ProviderInvocationKey"):
        _task_request(invocation_key={})
    with pytest.raises(TypeError):
        _task_request(observation_id="observation.one")


def test_quota_request_is_disjoint_from_task_identity() -> None:
    assert _quota_request().observation_id == "observation.one"
    with pytest.raises(TypeError):
        _quota_request(
            invocation_key=ProviderInvocationKey(
                scope=RunScope(project_id="project.one", task_id="task.one", run_id="run.one"),
                attempt_id="attempt.one",
                request_id="provider-request.one",
            )
        )
    with pytest.raises(ValueError, match="opaque identity"):
        _quota_request(observation_id="")


def test_request_snapshots_mutable_launch_inputs() -> None:
    argv = ["/usr/bin/codex", "app-server"]
    environment = {"PATH": "/usr/bin"}
    request = _task_request(argv=argv, environment=environment)
    argv.append("changed")
    environment["PATH"] = "/changed"

    assert request.argv == ("/usr/bin/codex", "app-server")
    assert request.environment == (("PATH", "/usr/bin"),)
    with pytest.raises((FrozenInstanceError, AttributeError)):
        request.request_id = "request.changed"  # type: ignore[misc]


def test_environment_snapshot_copies_mutable_pairs() -> None:
    pair = ["PATH", "/usr/bin"]
    request = _task_request(environment=(pair,))
    pair[1] = "/changed"

    assert request.environment == (("PATH", "/usr/bin"),)
    assert type(request.environment[0]) is tuple


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("request_id", "Bad ID"),
        ("runtime_id", ""),
        ("generation_id", "../generation"),
        ("generation_id", "generation.one"),
        ("generation_id", "01"),
        ("generation_id", "0"),
        ("generation_id", "9223372036854775808"),
        ("capsule_digest", "z" * 64),
        ("settings_digest", "f" * 63),
        ("argv", ()),
        ("argv", ("/bin/codex", "bad\x00arg")),
        ("environment", {"BAD=KEY": "value"}),
        ("environment", (("A", "1"), ("A", "2"))),
        ("environment", ("XY",)),
        ("environment", (("A",),)),
        ("cwd", "relative/path"),
        ("cwd", "/tmp/../project"),
    ],
)
def test_request_rejects_malformed_pins_and_launch_values(field: str, value: object) -> None:
    with pytest.raises((TypeError, ValueError)):
        _task_request(**{field: value})


def test_profile_lock_value_is_metadata_only_and_validated() -> None:
    identity = _profile_lock()
    assert identity.inode == 2
    with pytest.raises(ValueError, match="link count"):
        HeldProfileLockIdentity("profile.main", 1, 2, 1000, 32768, 384, 2)
    with pytest.raises(TypeError):
        _task_request(profile_lock=object())


def test_generation_pin_matches_product_owner_string_representation() -> None:
    owner_identity = RuntimeOwnerIdentity(
        runtime_id="runtime.main",
        generation=1,
        owner_token="d" * 64,
    )
    request = _task_request(generation_id=str(owner_identity.generation))
    assert request.generation_id == "1"


def test_placement_and_terminal_resolution_expose_restricted_values_only() -> None:
    loop = asyncio.new_event_loop()
    streams = AppServerStreams.from_asyncio_streams(
        cast(asyncio.StreamWriter, FakeWriter()),
        asyncio.StreamReader(loop=loop),
        asyncio.StreamReader(loop=loop),
    )
    loop.close()
    placement = ProcessUseLaunchPlacement("request.one", "result.one", streams)
    child_request = ProcessUseResolutionRequest("request.one", "result.one", "FINISH")
    terminal = ProcessUseTerminalReply("request.one", "result.one", "RESOLVED")

    assert [item.name for item in fields(placement)] == ["request_id", "result_id", "streams"]
    assert placement.streams is streams
    assert [item.name for item in fields(child_request)] == [
        "request_id",
        "result_id",
        "resolution",
    ]
    assert [item.name for item in fields(terminal)] == [
        "request_id",
        "result_id",
        "resolution",
    ]
    assert not hasattr(terminal, "empty")
    assert not hasattr(terminal, "cleanup_completed")
    with pytest.raises(ValueError):
        ProcessUseResolutionRequest("request.one", "result.one", "SCOPE_EMPTY")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="terminal process-use resolution"):
        ProcessUseTerminalReply("request.one", "result.one", "UNRESOLVED")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        ProcessUseLaunchPlacement("request.one", "result.one", object())  # type: ignore[arg-type]


def test_placement_rejects_unsafe_endpoint_values_inside_exact_container() -> None:
    loop = asyncio.new_event_loop()
    raw_reader = asyncio.StreamReader(loop=loop)
    raw_streams = AppServerStreams(
        cast(AppServerStdin, FakeWriter()),
        cast(AppServerReader, raw_reader),
        AppServerReader(raw_reader),
    )
    with pytest.raises(TypeError, match="unrestricted stream endpoint"):
        ProcessUseLaunchPlacement("request.one", "result.one", raw_streams)

    class ExtendedStdin(AppServerStdin):
        def terminate(self) -> None:
            return None

    extended_streams = AppServerStreams(
        ExtendedStdin(cast(asyncio.StreamWriter, FakeWriter())),
        AppServerReader(raw_reader),
        AppServerReader(raw_reader),
    )
    with pytest.raises(TypeError, match="unrestricted stream endpoint"):
        ProcessUseLaunchPlacement("request.one", "result.one", extended_streams)
    loop.close()
