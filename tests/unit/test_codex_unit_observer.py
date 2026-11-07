"""Offline validation of exact-unit busctl JSON and snapshot handling."""

from __future__ import annotations

import fcntl
import json
import os
import socket
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from test_codex_process_use import _parent_v2, _typed_intent_v2
from test_codex_recovery_capsule import _make_v2_capsule, _recapture_v2

from agent_harness.providers.codex.manager_context import PinnedManagerAnchor
from agent_harness.providers.codex.process_use import (
    UnitAbsentObservation,
    UnitPresentStoppedObservation,
    expected_unit_description,
)
from agent_harness.providers.codex.recovery_capsule import capsule_sha256
from agent_harness.providers.codex.unit_observer import (
    MAX_NOTIFY_BYTES,
    ExactUnitObservationError,
    _notification_socket,
    _open_busctl,
    _property,
    _read_notification,
    _typed,
    _unit_object_path,
    observe_exact_unit,
)


def test_busctl_json_decodes_signatures_and_cardinality() -> None:
    assert _typed(b'{"type":"o","data":["/org/freedesktop/systemd1/unit/x"]}', "o", 1) == [
        "/org/freedesktop/systemd1/unit/x"
    ]
    assert _property(b'{"type":"(uo)","data":[0,"/"]}', "(uo)") == [0, "/"]
    assert _property(b'{"type":"ay","data":[1,2]}', "ay") == [1, 2]
    with pytest.raises(ExactUnitObservationError):
        _typed(b'{"type":"s","data":["x"]}', "o", 1)
    with pytest.raises(ExactUnitObservationError):
        _typed(b'{"type":"o","data":[]}', "o", 1)


def test_busctl_snapshot_is_sealed_and_digest_verified(tmp_path: Path) -> None:
    capsule = _make_v2_capsule(tmp_path)
    busctl = Path(capsule.busctl_path)
    busctl.write_bytes(b"#!/bin/sh\nprintf '{}'")
    busctl.chmod(0o700)
    capsule = _recapture_v2(capsule)
    fd = _open_busctl(capsule)
    try:
        assert fcntl.fcntl(fd, 1034) & 0xF == 0xF
        assert os.pread(fd, 100, 0) == b"#!/bin/sh\nprintf '{}'"
        busctl.write_bytes(b"replacement")
        assert os.pread(fd, 100, 0) == b"#!/bin/sh\nprintf '{}'"
    finally:
        os.close(fd)


def test_busctl_replacement_fails_before_execution(tmp_path: Path) -> None:
    capsule = _make_v2_capsule(tmp_path)
    Path(capsule.busctl_path).write_bytes(b"replacement")
    with pytest.raises(ExactUnitObservationError):
        _open_busctl(capsule)


def _fake_busctl(capsule: Any, intent: Any, *, absent: bool = False) -> Any:
    path = Path(capsule.busctl_path)
    if absent:
        body = """import os, socket, sys
sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
address = os.environ['NOTIFY_SOCKET'].replace('@', '\\0', 1)
sock.sendto(b'BUSERROR=org.freedesktop.systemd1.NoSuchUnit', address)
sys.exit(1)
"""
    else:
        job = {"type": "(uo)", "data": [0, "/"]}
        values = {
            "Id": {"type": "s", "data": intent.unit_name},
            "Description": {
                "type": "s",
                "data": (
                    f"agent-harness-process-use={intent.process_use_id};"
                    f"token={intent.launch_token};capsule={intent.capsule_digest}"
                ),
            },
            "Slice": {"type": "s", "data": "codex.slice"},
            "InvocationID": {
                "type": "ay",
                "data": list(bytes.fromhex("1234567890abcdef1234567890abcdef")),
            },
            "LoadState": {"type": "s", "data": "loaded"},
            "ActiveState": {"type": "s", "data": "inactive"},
            "SubState": {"type": "s", "data": "dead"},
            "Job": job,
            "ControlGroup": {"type": "s", "data": intent.expected_control_group},
        }
        body = """import json, os, sys
args = sys.argv[1:]
log_path = os.path.join(os.environ['XDG_RUNTIME_DIR'], 'query-log.jsonl')
with open(log_path, 'a', encoding='ascii') as log:
    record = {'argv': args, 'environment': dict(os.environ)}
    log.write(json.dumps(record, separators=(',', ':')) + '\\n')
if 'call' in args:
    result = {'type': 'o', 'data': [__UNIT_PATH__]}
else:
    response_path = os.path.join(os.environ['XDG_RUNTIME_DIR'], 'fake-response.json')
    with open(response_path, encoding='ascii') as stream:
        result = json.load(stream)[args[-1]]
print(json.dumps(result, separators=(',', ':')))
"""
    body = body.replace("__UNIT_PATH__", repr(_unit_object_path(intent.unit_name)))
    path.write_text(f"#!{sys.executable}\n{body}", encoding="ascii")
    path.chmod(0o700)
    refreshed = _recapture_v2(capsule)
    if not absent:
        values["Description"]["data"] = expected_unit_description(
            intent.process_use_id, intent.launch_token, capsule_sha256(refreshed)
        )
        runtime = Path(refreshed.runtime_dir.path)
        (runtime / "fake-response.json").write_text(json.dumps(values), encoding="ascii")
    return refreshed


def _updated_intent(intent: Any, capsule: Any) -> Any:
    data = intent.model_dump(mode="python")
    data["capsule_digest"] = capsule_sha256(capsule)
    data["expected_executables"] = capsule.executables
    return type(intent).model_validate(data)


def _anchor(intent: Any, capsule: Any, revalidate: Any) -> PinnedManagerAnchor:
    before = SimpleNamespace(
        manager_control_group=intent.manager_control_group_root,
        manager_control_group_root_identity=intent.manager_control_group_root_identity,
        user_service_unit_name=f"user@{capsule.runtime_uid}.service",
    )
    anchor = PinnedManagerAnchor(cast(Any, before), revalidate, ())
    object.__setattr__(anchor, "revalidate", revalidate)
    return anchor


@pytest.mark.asyncio
async def test_observer_queries_only_exact_user_unit_and_returns_stopped(tmp_path: Path) -> None:
    capsule = _make_v2_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    capsule = _fake_busctl(capsule, intent)
    intent = _updated_intent(intent, capsule)
    parent = _parent_v2(intent)
    calls = 0

    async def revalidate() -> Any:
        nonlocal calls
        calls += 1
        return None

    anchor = _anchor(intent, capsule, revalidate)
    result = await observe_exact_unit(intent, parent, capsule, anchor)
    assert isinstance(result, UnitPresentStoppedObservation)
    assert result.unit_name == intent.unit_name
    assert result.control_group == intent.expected_control_group
    assert result.invocation_id == "1234567890abcdef1234567890abcdef"
    assert calls == 2
    log = [
        json.loads(line)
        for line in (Path(capsule.runtime_dir.path) / "query-log.jsonl").read_text().splitlines()
    ]
    assert len(log) == 10
    assert log[0]["argv"][-3:] == ["GetUnit", "s", intent.unit_name]
    assert all(
        ("call" in item["argv"] and item["argv"][-3:] == ["GetUnit", "s", intent.unit_name])
        or (
            "get-property" in item["argv"]
            and item["argv"][-1]
            in {
                "Id",
                "Description",
                "Slice",
                "InvocationID",
                "LoadState",
                "ActiveState",
                "SubState",
                "Job",
                "ControlGroup",
            }
        )
        for item in log
    )
    assert all("--user" in item["argv"] and "--system" not in item["argv"] for item in log)
    assert all("org.freedesktop.systemd1" in item["argv"] for item in log)
    assert all(
        set(item["environment"]) == {"XDG_RUNTIME_DIR", "LC_ALL", "NOTIFY_SOCKET"} for item in log
    )


@pytest.mark.asyncio
async def test_absent_requires_authenticated_exact_no_such_unit(tmp_path: Path) -> None:
    capsule = _make_v2_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    capsule = _fake_busctl(capsule, intent, absent=True)
    intent = _updated_intent(intent, capsule)
    parent = _parent_v2(intent)

    async def revalidate() -> Any:
        return None

    anchor = _anchor(intent, capsule, revalidate)
    result = await observe_exact_unit(intent, parent, capsule, anchor)
    assert isinstance(result, UnitAbsentObservation)
    assert result.unit_name == intent.unit_name


@pytest.mark.asyncio
async def test_empty_control_group_returns_pruned_variant(tmp_path: Path) -> None:
    capsule = _make_v2_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    capsule = _fake_busctl(capsule, intent)
    intent = _updated_intent(intent, capsule)
    response_path = Path(capsule.runtime_dir.path) / "fake-response.json"
    properties = json.loads(response_path.read_text())
    properties["ControlGroup"]["data"] = ""
    response_path.write_text(json.dumps(properties))
    parent = _parent_v2(intent)

    async def revalidate() -> Any:
        return None

    result = await observe_exact_unit(intent, parent, capsule, _anchor(intent, capsule, revalidate))
    assert result.status == "PRESENT_STOPPED_PRUNED"


@pytest.mark.parametrize(
    ("property_name", "replacement"),
    [
        ("Id", {"type": "s", "data": "other.scope"}),
        ("Description", {"type": "s", "data": "wrong"}),
        ("Slice", {"type": "s", "data": "other.slice"}),
        ("InvocationID", {"type": "ay", "data": [0] * 16}),
        ("LoadState", {"type": "s", "data": "not-found"}),
        ("ActiveState", {"type": "s", "data": "active"}),
        ("Job", {"type": "(uo)", "data": [1, "/job/1"]}),
        ("ControlGroup", {"type": "s", "data": "/other/cgroup"}),
    ],
)
@pytest.mark.asyncio
async def test_active_or_jobbed_unit_fails_closed(
    tmp_path: Path, property_name: str, replacement: dict[str, Any]
) -> None:
    capsule = _make_v2_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    capsule = _fake_busctl(capsule, intent)
    intent = _updated_intent(intent, capsule)
    response_path = Path(capsule.runtime_dir.path) / "fake-response.json"
    properties = json.loads(response_path.read_text())
    properties[property_name] = replacement
    response_path.write_text(json.dumps(properties))
    parent = _parent_v2(intent)

    async def revalidate() -> Any:
        return None

    with pytest.raises(ExactUnitObservationError):
        await observe_exact_unit(intent, parent, capsule, _anchor(intent, capsule, revalidate))


def test_notifications_authenticate_sender_and_reject_duplicate_or_truncated() -> None:
    endpoint, address = _notification_socket()
    sender = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    target = address.replace("@", "\0", 1)
    try:
        sender.sendto(b"BUSERROR=org.freedesktop.systemd1.NoSuchUnit", target)
        with pytest.raises(ExactUnitObservationError, match="exact child"):
            _read_notification(endpoint, os.getpid() + 1)
        sender.sendto(b"BUSERROR=one", target)
        sender.sendto(b"BUSERROR=two", target)
        with pytest.raises(ExactUnitObservationError, match="duplicate"):
            _read_notification(endpoint, os.getpid())
        sender.sendto(b"x" * (MAX_NOTIFY_BYTES + 1), target)
        with pytest.raises(ExactUnitObservationError, match="truncated"):
            _read_notification(endpoint, os.getpid())
    finally:
        sender.close()
        endpoint.close()
