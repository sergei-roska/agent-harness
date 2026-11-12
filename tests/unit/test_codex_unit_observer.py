"""Offline validation of exact-unit busctl JSON and snapshot handling."""

from __future__ import annotations

import asyncio
import fcntl
import json
import os
import socket
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from test_codex_manager_context import _context, _identity
from test_codex_manager_context import _setup as _manager_setup
from test_codex_process_use import _parent_v2, _typed_intent_v2
from test_codex_recovery_capsule import _make_v2_capsule, _recapture_v2

import agent_harness.providers.codex.unit_observer as observer_module
from agent_harness.providers.codex.manager_context import PinnedManagerAnchor
from agent_harness.providers.codex.process_use import (
    UnitAbsentObservation,
    UnitPresentActiveObservation,
    UnitPresentStoppedObservation,
    expected_unit_description,
)
from agent_harness.providers.codex.recovery_capsule import RecoveryCapsuleV2, capsule_sha256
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
    assert _property(b'{"type":"v","data":[{"type":"(uo)","data":[0,"/"]}]}', "(uo)") == [0, "/"]
    assert _property(b'{"type":"v","data":[{"type":"ay","data":[1,2]}]}', "ay") == [1, 2]
    with pytest.raises(ExactUnitObservationError):
        _typed(b'{"type":"s","data":["x"]}', "o", 1)
    with pytest.raises(ExactUnitObservationError):
        _typed(b'{"type":"o","data":[]}', "o", 1)
    with pytest.raises(ExactUnitObservationError):
        _property(b'{"type":"s","data":"value"}', "s")
    with pytest.raises(ExactUnitObservationError):
        _property(b'{"type":"v","data":[]}', "s")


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
mode_path = os.path.join(os.environ['XDG_RUNTIME_DIR'], 'fake-mode.json')
if os.path.exists(mode_path):
    with open(mode_path, encoding='ascii') as stream:
        mode_config = json.load(stream)
else:
    mode_config = {'mode': 'normal'}
mode = mode_config['mode']
pid_path = os.path.join(os.environ['XDG_RUNTIME_DIR'], 'fake-child.pid')
with open(pid_path, 'w', encoding='ascii') as stream:
    stream.write(str(os.getpid()))
def notify(payloads):
    endpoint = os.environ['NOTIFY_SOCKET'].replace('@', '\\0', 1)
    socket_module = __import__('socket')
    client = socket_module.socket(socket_module.AF_UNIX, socket_module.SOCK_DGRAM)
    for payload in payloads:
        client.sendto(payload.encode('ascii'), endpoint)
    client.close()
if mode == 'sleep':
    __import__('time').sleep(30)
if mode == 'stdout-overflow':
    sys.stdout.write('x' * mode_config.get('bytes', 70000))
    sys.exit(0)
if mode == 'stderr-overflow':
    sys.stderr.write('x' * mode_config.get('bytes', 70000))
    sys.exit(0)
if mode != 'normal' and mode != 'success-buserror':
    if 'notifications' in mode_config:
        notify(mode_config['notifications'])
    elif mode == 'access-denied':
        notify(['BUSERROR=org.freedesktop.DBus.Error.AccessDenied'])
    elif mode == 'unknown-method':
        notify(['BUSERROR=org.freedesktop.DBus.Error.UnknownMethod'])
    elif mode == 'missing-buserror':
        pass
    elif mode == 'nonzero-without-notification':
        pass
    sys.exit(1)
if mode == 'success-buserror':
    notify(['BUSERROR=org.freedesktop.DBus.Error.AccessDenied'])
if 'GetUnit' in args:
    result = {'type': 'o', 'data': [__UNIT_PATH__]}
else:
    response_path = os.path.join(os.environ['XDG_RUNTIME_DIR'], 'fake-response.json')
    with open(response_path, encoding='ascii') as stream:
        result = {'type': 'v', 'data': [json.load(stream)[args[-1]]]}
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
    anchor = PinnedManagerAnchor(
        before=cast(Any, before),
        _capsule_digest=capsule_sha256(capsule),
        _revalidator=revalidate,
        _held_fds=(),
    )
    object.__setattr__(anchor, "revalidate", revalidate)
    return anchor


def _prepare_observer(tmp_path: Path, mode_config: dict[str, Any]) -> tuple[Any, ...]:
    capsule = _make_v2_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    capsule = _fake_busctl(capsule, intent)
    intent = _updated_intent(intent, capsule)
    parent = _parent_v2(intent)
    (Path(capsule.runtime_dir.path) / "fake-mode.json").write_text(
        json.dumps(mode_config), encoding="ascii"
    )

    async def revalidate() -> Any:
        return None

    return capsule, intent, parent, _anchor(intent, capsule, revalidate)


def _assert_child_reaped(capsule: Any) -> None:
    pid_path = Path(capsule.runtime_dir.path) / "fake-child.pid"
    pid = int(pid_path.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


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
    assert all("call" in item["argv"] and "get-property" not in item["argv"] for item in log)
    for item in log:
        argv = item["argv"]
        assert "--auto-start=no" in argv
        assert "--allow-interactive-authorization=no" in argv
        assert "--expect-reply=yes" in argv
        if "GetUnit" in argv:
            assert argv[-3:] == ["GetUnit", "s", intent.unit_name]
        else:
            assert argv[-7] == "org.freedesktop.systemd1"
            assert argv[-5:] == [
                "org.freedesktop.DBus.Properties",
                "Get",
                "ss",
                "org.freedesktop.systemd1.Scope"
                if argv[-1] in {"Slice", "ControlGroup"}
                else "org.freedesktop.systemd1.Unit",
                argv[-1],
            ]
            assert argv[-1] in {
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
    assert all("--user" in item["argv"] and "--system" not in item["argv"] for item in log)
    assert all(
        any(arg.startswith("org.freedesktop.systemd1") for arg in item["argv"]) for item in log
    )
    assert all(
        set(item["environment"]) == {"XDG_RUNTIME_DIR", "LC_ALL", "NOTIFY_SOCKET"} for item in log
    )


@pytest.mark.asyncio
async def test_observer_returns_exact_active_running_identity(tmp_path: Path) -> None:
    capsule, intent, parent, anchor = _prepare_observer(tmp_path, {"mode": "normal"})
    response_path = Path(capsule.runtime_dir.path) / "fake-response.json"
    properties = json.loads(response_path.read_text())
    properties["ActiveState"]["data"] = "active"
    properties["SubState"]["data"] = "running"
    response_path.write_text(json.dumps(properties))

    result = await observe_exact_unit(intent, parent, capsule, anchor)

    assert isinstance(result, UnitPresentActiveObservation)
    assert result.status == "PRESENT_ACTIVE"
    assert result.unit_id == result.unit_name == intent.unit_name
    assert result.description == expected_unit_description(
        intent.process_use_id, intent.launch_token, intent.capsule_digest
    )
    assert result.control_group == intent.expected_control_group
    assert result.invocation_id == "1234567890abcdef1234567890abcdef"


@pytest.mark.parametrize(
    ("property_name", "replacement"),
    [
        ("ActiveState", {"type": "s", "data": "inactive"}),
        ("SubState", {"type": "s", "data": "start"}),
        ("ControlGroup", {"type": "s", "data": ""}),
        ("ControlGroup", {"type": "s", "data": "/other/cgroup"}),
        ("Job", {"type": "(uo)", "data": [1, "/job/1"]}),
    ],
)
@pytest.mark.asyncio
async def test_invalid_active_unit_properties_fail_closed(
    tmp_path: Path, property_name: str, replacement: dict[str, Any]
) -> None:
    capsule, intent, parent, anchor = _prepare_observer(tmp_path, {"mode": "normal"})
    response_path = Path(capsule.runtime_dir.path) / "fake-response.json"
    properties = json.loads(response_path.read_text())
    properties["ActiveState"]["data"] = "active"
    properties["SubState"]["data"] = "running"
    properties[property_name] = replacement
    response_path.write_text(json.dumps(properties))

    with pytest.raises(ExactUnitObservationError):
        await observe_exact_unit(intent, parent, capsule, anchor)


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
async def test_actual_anchor_rejects_same_locator_capsule_with_other_runtime_dir(
    tmp_path: Path,
) -> None:
    capsule_a = _make_v2_capsule(tmp_path)
    setup = _manager_setup(tmp_path, capsule=capsule_a)
    capsule_a = cast(RecoveryCapsuleV2, setup[0])
    intent_a = setup[1]
    manager_path = setup[3]
    source = setup[5]
    options = setup[7]
    intent_data = intent_a.model_dump(mode="python")
    intent_data["manager_control_group_root_identity"] = _identity(manager_path)
    intent_a = type(intent_a).model_validate(intent_data)
    parent_a = _parent_v2(intent_a)
    source.capsule = capsule_a

    runtime_b = tmp_path / "runtime-b"
    runtime_b.mkdir(mode=0o700)
    capsule_data = capsule_a.model_dump(mode="python")
    capsule_data["runtime_dir"] = _identity(runtime_b)
    capsule_data["scope"]["runtime_dir"] = str(runtime_b)
    capsule_b = RecoveryCapsuleV2.model_validate(capsule_data)
    intent_b = _typed_intent_v2(capsule_b)
    intent_data = intent_b.model_dump(mode="python")
    intent_data["manager_control_group_root_identity"] = _identity(manager_path)
    intent_b = type(intent_b).model_validate(intent_data)
    parent_b = _parent_v2(intent_b)
    source.capsule = capsule_a

    anchor = None
    async with _context(
        (capsule_a, intent_a, parent_a, manager_path, setup[4], source, setup[6], options)
    ) as pinned:
        anchor = pinned
        before_calls = len(source.calls)
        with pytest.raises(ExactUnitObservationError, match="anchor"):
            await observe_exact_unit(intent_b, parent_b, capsule_b, pinned)
        assert len(source.calls) == before_calls
    assert anchor is not None and anchor.after is not None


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
        (
            "InvocationID",
            {"type": "ay", "data": "1234567890abcdef1234567890abcdef"},
        ),
        ("InvocationID", {"type": "ay", "data": [1, 2]}),
        ("InvocationID", {"type": "ay", "data": [True] + [1] * 15}),
        ("InvocationID", {"type": "ay", "data": [256] + [1] * 15}),
        ("InvocationID", {"type": "ay", "data": [0] * 16}),
        ("LoadState", {"type": "s", "data": "not-found"}),
        ("ActiveState", {"type": "s", "data": "active"}),
        ("Job", {"type": "(uo)", "data": [1, "/job/1"]}),
        ("ControlGroup", {"type": "s", "data": "/other/cgroup"}),
    ],
)
@pytest.mark.asyncio
async def test_invalid_present_unit_properties_fail_closed(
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


@pytest.mark.parametrize(
    "mode_config",
    [
        {"mode": "access-denied"},
        {"mode": "unknown-method"},
        {"mode": "missing-buserror"},
        {"mode": "nonzero-without-notification"},
        {"mode": "error", "notifications": ["READY=1"]},
        {"mode": "error", "notifications": ["BUSERROR="]},
        {"mode": "error", "notifications": ["BUSERROR=bad name"]},
        {"mode": "error", "notifications": ["BUSERROR=one\nREADY=1"]},
        {
            "mode": "error",
            "notifications": ["BUSERROR=org.example.One", "BUSERROR=org.example.Two"],
        },
        {"mode": "success-buserror"},
        {"mode": "stdout-overflow"},
        {"mode": "stderr-overflow"},
    ],
)
@pytest.mark.asyncio
async def test_busctl_error_and_overflow_paths_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode_config: dict[str, Any]
) -> None:
    capsule, intent, parent, anchor = _prepare_observer(tmp_path, mode_config)
    endpoints: list[socket.socket] = []
    descriptors: list[int] = []
    real_socket_factory = observer_module._notification_socket
    real_open = observer_module._open_busctl

    def track_socket() -> tuple[socket.socket, str]:
        endpoint, path = real_socket_factory()
        endpoints.append(endpoint)
        return endpoint, path

    def track_fd(pinned_capsule: Any) -> int:
        fd = real_open(pinned_capsule)
        descriptors.append(fd)
        return fd

    monkeypatch.setattr(observer_module, "_notification_socket", track_socket)
    monkeypatch.setattr(observer_module, "_open_busctl", track_fd)
    with pytest.raises(ExactUnitObservationError):
        await observe_exact_unit(intent, parent, capsule, anchor)
    assert len(endpoints) == 1 and endpoints[0].fileno() == -1
    assert len(descriptors) == 1
    with pytest.raises(OSError):
        os.fstat(descriptors[0])
    _assert_child_reaped(capsule)
    logged = (Path(capsule.runtime_dir.path) / "query-log.jsonl").read_text().splitlines()
    assert len(logged) == 1
    args = json.loads(logged[0])["argv"]
    assert "call" in args and "start" not in args and "stop" not in args
    assert "list" not in args and "introspect" not in args and "get-property" not in args


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["stdout-overflow", "stderr-overflow"])
async def test_large_output_overflow_drains_pipes_and_closes_resources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    capsule, intent, parent, anchor = _prepare_observer(
        tmp_path, {"mode": mode, "bytes": 10 * 1024 * 1024}
    )
    endpoints: list[socket.socket] = []
    descriptors: list[int] = []
    original_socket = observer_module._notification_socket
    original_open = observer_module._open_busctl

    def track_socket() -> tuple[socket.socket, str]:
        endpoint, path = original_socket()
        endpoints.append(endpoint)
        return endpoint, path

    def track_fd(pinned_capsule: Any) -> int:
        fd = original_open(pinned_capsule)
        descriptors.append(fd)
        return fd

    monkeypatch.setattr(observer_module, "_notification_socket", track_socket)
    monkeypatch.setattr(observer_module, "_open_busctl", track_fd)
    async with asyncio.timeout(5):
        with pytest.raises(ExactUnitObservationError):
            await observe_exact_unit(intent, parent, capsule, anchor)
    assert endpoints and all(endpoint.fileno() == -1 for endpoint in endpoints)
    assert descriptors
    for fd in descriptors:
        with pytest.raises(OSError):
            os.fstat(fd)
    _assert_child_reaped(capsule)
    await asyncio.sleep(0)
    current = asyncio.current_task()
    assert not [task for task in asyncio.all_tasks() if task is not current and not task.done()]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mode", "cancel"),
    [("sleep", True), ("sleep", False), ("stdout-overflow", False), ("stderr-overflow", False)],
)
async def test_timeout_and_caller_cancellation_reap_child_and_close_resources(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    cancel: bool,
) -> None:
    capsule, intent, parent, anchor = _prepare_observer(tmp_path, {"mode": mode})
    monkeypatch.setattr(observer_module, "QUERY_TIMEOUT_SECONDS", 0.05)
    endpoints: list[socket.socket] = []
    descriptors: list[int] = []
    original_socket = observer_module._notification_socket
    original_open = observer_module._open_busctl

    def track_socket() -> tuple[socket.socket, str]:
        endpoint, path = original_socket()
        endpoints.append(endpoint)
        return endpoint, path

    def track_fd(pinned_capsule: Any) -> int:
        fd = original_open(pinned_capsule)
        descriptors.append(fd)
        return fd

    monkeypatch.setattr(observer_module, "_notification_socket", track_socket)
    monkeypatch.setattr(observer_module, "_open_busctl", track_fd)
    if cancel:
        task = asyncio.create_task(observe_exact_unit(intent, parent, capsule, anchor))
        pid_path = Path(capsule.runtime_dir.path) / "fake-child.pid"
        deadline = asyncio.get_running_loop().time() + 2
        while not pid_path.exists() and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.01)
        assert pid_path.exists()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        with pytest.raises(ExactUnitObservationError):
            await observe_exact_unit(intent, parent, capsule, anchor)
    assert endpoints and all(endpoint.fileno() == -1 for endpoint in endpoints)
    assert descriptors
    for fd in descriptors:
        with pytest.raises(OSError):
            os.fstat(fd)
    _assert_child_reaped(capsule)
    await asyncio.sleep(0)
    current = asyncio.current_task()
    assert not [task for task in asyncio.all_tasks() if task is not current and not task.done()]


@pytest.mark.asyncio
async def test_repeated_cancellation_waits_for_retained_child_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    capsule, intent, parent, anchor = _prepare_observer(tmp_path, {"mode": "sleep"})
    endpoints: list[socket.socket] = []
    descriptors: list[int] = []
    wait_entered = asyncio.Event()
    release_wait = asyncio.Event()
    created_process: asyncio.subprocess.Process | None = None
    real_create = asyncio.create_subprocess_exec
    original_socket = observer_module._notification_socket
    original_open = observer_module._open_busctl

    async def gated_create(*args: Any, **kwargs: Any) -> asyncio.subprocess.Process:
        nonlocal created_process
        process = await real_create(*args, **kwargs)
        original_wait = process.wait

        async def gated_wait() -> int:
            wait_entered.set()
            await release_wait.wait()
            return await original_wait()

        setattr(process, "wait", gated_wait)
        created_process = process
        return process

    def track_socket() -> tuple[socket.socket, str]:
        endpoint, path = original_socket()
        endpoints.append(endpoint)
        return endpoint, path

    def track_fd(pinned_capsule: Any) -> int:
        fd = original_open(pinned_capsule)
        descriptors.append(fd)
        return fd

    monkeypatch.setattr(asyncio, "create_subprocess_exec", gated_create)
    monkeypatch.setattr(observer_module, "_notification_socket", track_socket)
    monkeypatch.setattr(observer_module, "_open_busctl", track_fd)
    task = asyncio.create_task(observe_exact_unit(intent, parent, capsule, anchor))
    pid_path = Path(capsule.runtime_dir.path) / "fake-child.pid"
    deadline = asyncio.get_running_loop().time() + 3
    while not pid_path.exists() and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.01)
    assert pid_path.exists()
    task.cancel()
    async with asyncio.timeout(3):
        await wait_entered.wait()
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        release_wait.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert created_process is not None and created_process.returncode is not None
    assert endpoints and all(endpoint.fileno() == -1 for endpoint in endpoints)
    assert descriptors
    for fd in descriptors:
        with pytest.raises(OSError):
            os.fstat(fd)
    _assert_child_reaped(capsule)
    current = asyncio.current_task()
    assert not [
        pending for pending in asyncio.all_tasks() if pending is not current and not pending.done()
    ]


def test_notifications_authenticate_sender_and_reject_duplicate_or_truncated() -> None:
    endpoint, address = _notification_socket()
    sender = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    target = address.replace("@", "\0", 1)
    try:
        sender.sendto(b"BUSERROR=org.freedesktop.systemd1.NoSuchUnit", target)
        with pytest.raises(ExactUnitObservationError, match="exact child"):
            _read_notification(endpoint, os.getpid() + 1)
        sender.sendto(b"BUSERROR=org.example.One", target)
        sender.sendto(b"BUSERROR=org.example.Two", target)
        with pytest.raises(ExactUnitObservationError, match="duplicate"):
            _read_notification(endpoint, os.getpid())
        sender.sendto(b"x" * (MAX_NOTIFY_BYTES + 1), target)
        with pytest.raises(ExactUnitObservationError, match="truncated"):
            _read_notification(endpoint, os.getpid())
    finally:
        sender.close()
        endpoint.close()


def _read_datagrams(*datagrams: bytes, exit_status: int | None = None) -> str | None:
    endpoint, address = _notification_socket()
    sender = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    target = address.replace("@", "\0", 1)
    try:
        for datagram in datagrams:
            sender.sendto(datagram, target)
        return _read_notification(endpoint, os.getpid(), exit_status)
    finally:
        sender.close()
        endpoint.close()


def test_systemd_259_exit_notifications_are_accepted_only_in_exact_form() -> None:
    error = b"BUSERROR=org.freedesktop.systemd1.NoSuchUnit"
    assert _read_datagrams(error, b"ERRNO=2", b"EXIT_STATUS=1", exit_status=1) == (
        "org.freedesktop.systemd1.NoSuchUnit"
    )
    assert _read_datagrams(b"EXIT_STATUS=0", exit_status=0) is None
    assert _read_datagrams(error + b"\nERRNO=2", exit_status=1) == (
        "org.freedesktop.systemd1.NoSuchUnit"
    )
    for refused in (
        (error, b"ERRNO=2", b"ERRNO=3"),
        (error, b"EXIT_STATUS=1", b"EXIT_STATUS=1"),
        (error, b"ERRNO=x"),
        (error, b"ERRNO="),
        (error, b"EXIT_STATUS=-1"),
        (error, b"EXIT_STATUS=00001"),
        (error, b"READY=1"),
        (error, b"STATUS=ok"),
        (error + b"\nREADY=1",),
    ):
        with pytest.raises(ExactUnitObservationError):
            _read_datagrams(*refused, exit_status=1)
    with pytest.raises(ExactUnitObservationError, match="differs from the process exit status"):
        _read_datagrams(error, b"EXIT_STATUS=2", exit_status=1)
