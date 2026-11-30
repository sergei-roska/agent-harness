"""Offline exact-unit stop request validation and ordering tests."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

import pytest
from test_codex_process_use import _parent_v2, _typed_intent_v2
from test_codex_recovery_capsule import _make_v2_capsule
from test_codex_unit_observer import _anchor, _fake_busctl, _updated_intent

import agent_harness.providers.codex.manager_context as manager_context
import agent_harness.providers.codex.unit_stopper as stopper
from agent_harness.providers.codex.manager_context import (
    MAX_SYSTEMCTL_OUTPUT_BYTES,
    ExactUnitStopUncertainError,
    ManagerContextUnavailableError,
    _ExactUnitStopCapability,
    _run_systemctl_stop,
)
from agent_harness.providers.codex.process_use import (
    UnitAbsentObservation,
    UnitPresentActiveObservation,
    UnitPresentStoppedObservation,
    UnitPresentStoppedPrunedObservation,
)
from agent_harness.providers.codex.unit_observer import ExactUnitObservationError


class _FakeStopGuard:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    @asynccontextmanager
    async def _held(self) -> AsyncIterator[None]:
        yield None

    def hold_stop(
        self,
        *,
        runtime_id: str,
        owner_generation: int,
        capsule_digest: str,
        process_use_id: str,
    ) -> Any:
        self.calls.append(
            {
                "runtime_id": runtime_id,
                "owner_generation": owner_generation,
                "capsule_digest": capsule_digest,
                "process_use_id": process_use_id,
            }
        )
        return self._held()


def _context(tmp_path: Any) -> tuple[Any, ...]:
    capsule = _make_v2_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    capsule = _fake_busctl(capsule, intent)
    intent = _updated_intent(intent, capsule)
    parent = _parent_v2(intent)

    async def revalidate() -> Any:
        return None

    anchor = _anchor(intent, capsule, revalidate)
    object.__setattr__(
        anchor,
        "_stop_capability",
        _ExactUnitStopCapability(
            unit_name=intent.unit_name,
            systemctl_fd=-1,
            environment={
                "PATH": capsule.scope.launcher_path,
                "XDG_RUNTIME_DIR": capsule.runtime_dir.path,
            },
            timeout=capsule.scope.stop_timeout,
        ),
    )
    return capsule, intent, parent, anchor


@pytest.mark.asyncio
async def test_absent_unit_returns_without_guard_or_command(
    tmp_path: Any, monkeypatch: Any
) -> None:
    capsule, intent, parent, anchor = _context(tmp_path)
    guard = _FakeStopGuard()
    calls = 0

    async def observe(*_args: Any) -> Any:
        nonlocal calls
        calls += 1
        return UnitAbsentObservation(
            status="ABSENT",
            unit_name=intent.unit_name,
            load_state="not-found",
            observed_at=datetime.now(UTC),
        )

    async def stop(_unit_name: str) -> None:
        pytest.fail("absent unit must not invoke stop")

    monkeypatch.setattr(stopper, "observe_exact_unit", observe)
    object.__setattr__(anchor, "_stop_exact_unit", stop)
    result = await stopper.request_stop_exact_unit(intent, parent, capsule, anchor, guard)
    assert result.status == "NO_STOP"
    assert calls == 1
    assert not guard.calls


@pytest.mark.asyncio
async def test_active_unit_reobserves_then_requests_one_exact_stop(
    tmp_path: Any, monkeypatch: Any
) -> None:
    capsule, intent, parent, anchor = _context(tmp_path)
    guard = _FakeStopGuard()
    observations = iter(
        [
            UnitPresentActiveObservation(
                status="PRESENT_ACTIVE",
                unit_id=intent.unit_name,
                unit_name=intent.unit_name,
                description=(
                    f"agent-harness-process-use={intent.process_use_id};token={intent.launch_token};"
                    f"capsule={intent.capsule_digest}"
                ),
                slice="codex.slice",
                invocation_id="1234567890abcdef1234567890abcdef",
                load_state="loaded",
                active_state="active",
                sub_state="running",
                job_id=0,
                job_path="/",
                control_group=intent.expected_control_group,
                observed_at=datetime.now(UTC),
            )
        ]
        * 2
    )
    seen: list[str] = []

    async def observe(*_args: Any) -> Any:
        return next(observations)

    async def stop(_unit_name: str) -> None:
        seen.append(intent.unit_name)

    monkeypatch.setattr(stopper, "observe_exact_unit", observe)
    object.__setattr__(anchor, "_stop_exact_unit", stop)
    result = await stopper.request_stop_exact_unit(intent, parent, capsule, anchor, guard)
    assert result.status == "COMMAND_COMPLETED"
    assert result.invocation_id == "1234567890abcdef1234567890abcdef"
    assert seen == [intent.unit_name]
    assert guard.calls == [
        {
            "runtime_id": intent.runtime_id,
            "owner_generation": intent.owner_generation,
            "capsule_digest": intent.capsule_digest,
            "process_use_id": intent.process_use_id,
        }
    ]


@pytest.mark.asyncio
async def test_final_invocation_change_refuses_before_stop(tmp_path: Any, monkeypatch: Any) -> None:
    capsule, intent, parent, anchor = _context(tmp_path)
    guard = _FakeStopGuard()

    def active(invocation_id: str) -> Any:
        return UnitPresentActiveObservation(
            status="PRESENT_ACTIVE",
            unit_id=intent.unit_name,
            unit_name=intent.unit_name,
            description=(
                f"agent-harness-process-use={intent.process_use_id};token={intent.launch_token};"
                f"capsule={intent.capsule_digest}"
            ),
            slice="codex.slice",
            invocation_id=invocation_id,
            load_state="loaded",
            active_state="active",
            sub_state="running",
            job_id=0,
            job_path="/",
            control_group=intent.expected_control_group,
            observed_at=datetime.now(UTC),
        )

    observations = iter(
        [active("1234567890abcdef1234567890abcdef"), active("abcdefabcdefabcdefabcdefabcdefab")]
    )

    async def observe(*_args: Any) -> Any:
        return next(observations)

    async def stop(_unit_name: str) -> None:
        pytest.fail("replacement unit must not be stopped")

    monkeypatch.setattr(stopper, "observe_exact_unit", observe)
    object.__setattr__(anchor, "_stop_exact_unit", stop)
    with pytest.raises(ExactUnitObservationError):
        await stopper.request_stop_exact_unit(intent, parent, capsule, anchor, guard)
    assert len(guard.calls) == 1


@pytest.mark.asyncio
async def test_stopped_unit_returns_no_stop(tmp_path: Any, monkeypatch: Any) -> None:
    capsule, intent, parent, anchor = _context(tmp_path)
    guard = _FakeStopGuard()
    calls = 0

    async def observe(*_args: Any) -> Any:
        nonlocal calls
        calls += 1
        return UnitPresentStoppedPrunedObservation(
            status="PRESENT_STOPPED_PRUNED",
            unit_id=intent.unit_name,
            unit_name=intent.unit_name,
            description=(
                f"agent-harness-process-use={intent.process_use_id};token={intent.launch_token};"
                f"capsule={intent.capsule_digest}"
            ),
            slice="codex.slice",
            invocation_id="1234567890abcdef1234567890abcdef",
            load_state="loaded",
            active_state="inactive",
            sub_state="dead",
            job_id=0,
            job_path="/",
            control_group="",
            observed_at=datetime.now(UTC),
        )

    monkeypatch.setattr(stopper, "observe_exact_unit", observe)
    result = await stopper.request_stop_exact_unit(intent, parent, capsule, anchor, guard)
    assert result.status == "NO_STOP"
    assert calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", ["invocation", "control_group"])
async def test_active_to_terminal_identity_change_refuses_before_stop(
    tmp_path: Any, monkeypatch: Any, changed: str
) -> None:
    capsule, intent, parent, anchor = _context(tmp_path)
    guard = _FakeStopGuard()
    invocation_id = "1234567890abcdef1234567890abcdef"
    control_group = intent.expected_control_group
    active = UnitPresentActiveObservation(
        status="PRESENT_ACTIVE",
        unit_id=intent.unit_name,
        unit_name=intent.unit_name,
        description=(
            f"agent-harness-process-use={intent.process_use_id};token={intent.launch_token};"
            f"capsule={intent.capsule_digest}"
        ),
        slice="codex.slice",
        invocation_id=invocation_id,
        load_state="loaded",
        active_state="active",
        sub_state="running",
        job_id=0,
        job_path="/",
        control_group=control_group,
        observed_at=datetime.now(UTC),
    )
    stopped = UnitPresentStoppedObservation(
        status="PRESENT_STOPPED",
        unit_id=intent.unit_name,
        unit_name=intent.unit_name,
        description=active.description,
        slice="codex.slice",
        invocation_id=(
            "abcdefabcdefabcdefabcdefabcdefab" if changed == "invocation" else invocation_id
        ),
        load_state="loaded",
        active_state="inactive",
        sub_state="dead",
        job_id=0,
        job_path="/",
        control_group=(f"{control_group}/changed" if changed == "control_group" else control_group),
        observed_at=datetime.now(UTC),
    )
    observations = iter((active, stopped))

    async def observe(*_args: Any) -> Any:
        return next(observations)

    async def stop(_unit_name: str) -> None:
        pytest.fail("changed terminal identity must not issue stop")

    monkeypatch.setattr(stopper, "observe_exact_unit", observe)
    object.__setattr__(anchor, "_stop_exact_unit", stop)
    with pytest.raises(ExactUnitObservationError, match="retained OBSERVED identity"):
        await stopper.request_stop_exact_unit(intent, parent, capsule, anchor, guard)


@pytest.mark.asyncio
async def test_same_capsule_other_intent_is_rejected_before_observation(
    tmp_path: Any, monkeypatch: Any
) -> None:
    capsule, bound_intent, _bound_parent, anchor = _context(tmp_path)
    other_intent = _typed_intent_v2(capsule)
    other_parent = _parent_v2(other_intent)
    guard = _FakeStopGuard()

    async def observe(*_args: Any) -> Any:
        pytest.fail("anchor/intent mismatch must be rejected before observation")

    async def stop(_expected_unit_name: str) -> None:
        pytest.fail("anchor/intent mismatch must not invoke stop")

    monkeypatch.setattr(stopper, "observe_exact_unit", observe)
    object.__setattr__(anchor, "_stop_exact_unit", stop)
    assert other_intent.unit_name != bound_intent.unit_name
    with pytest.raises(ManagerContextUnavailableError):
        await stopper.request_stop_exact_unit(other_intent, other_parent, capsule, anchor, guard)
    assert not guard.calls


@pytest.mark.asyncio
async def test_active_stop_refuses_recovery_only_guard_before_observation(
    tmp_path: Any, monkeypatch: Any
) -> None:
    _capsule, _intent, _parent, anchor = _context(tmp_path)
    guard = _FakeStopGuard()

    async def observe(*_args: Any) -> Any:
        pytest.fail("recovery authority cannot enter the active stop path")

    monkeypatch.setattr(stopper, "observe_exact_unit", observe)
    with pytest.raises(TypeError, match="Product owner-issued authority"):
        await stopper._request_stop_active_exact_unit(guard, anchor)
    assert not guard.calls


@pytest.mark.asyncio
async def test_anchor_stop_uses_only_bound_unit_and_pinned_descriptor(
    tmp_path: Any, monkeypatch: Any
) -> None:
    capsule, intent, _parent, anchor = _context(tmp_path)
    fd = os.open(os.devnull, os.O_RDONLY)
    object.__setattr__(
        anchor,
        "_stop_capability",
        _ExactUnitStopCapability(
            unit_name=intent.unit_name,
            systemctl_fd=fd,
            environment={
                "PATH": capsule.scope.launcher_path,
                "XDG_RUNTIME_DIR": capsule.runtime_dir.path,
            },
            timeout=capsule.scope.stop_timeout,
        ),
    )
    calls: list[tuple[Any, ...]] = []

    class _Process:
        returncode: int | None = None
        stdout = asyncio.StreamReader()
        stderr = asyncio.StreamReader()

        async def wait(self) -> int:
            self.returncode = 0
            return 0

        def kill(self) -> None:
            self.returncode = -9

    process = _Process()
    process.stdout.feed_eof()
    process.stderr.feed_eof()

    async def execute(*argv: str, **kwargs: Any) -> _Process:
        os.fstat(kwargs["pass_fds"][0])
        calls.append((argv, kwargs))
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", execute)
    try:
        await anchor._stop_exact_unit(intent.unit_name)
        with pytest.raises(ManagerContextUnavailableError):
            await anchor._stop_exact_unit("codex-proc-pother.scope")
    finally:
        os.close(fd)
    assert len(calls) == 1
    argv, kwargs = calls[0]
    assert argv == (
        f"/proc/self/fd/{fd}",
        "--user",
        "--no-pager",
        "--no-ask-password",
        "stop",
        intent.unit_name,
    )
    assert kwargs["pass_fds"] == (fd,)
    assert kwargs["stdin"] == asyncio.subprocess.DEVNULL
    assert kwargs["env"] == {
        "PATH": capsule.scope.launcher_path,
        "XDG_RUNTIME_DIR": capsule.runtime_dir.path,
    }


def test_stop_capability_environment_is_an_immutable_defensive_copy() -> None:
    environment = {"PATH": "/usr/bin", "XDG_RUNTIME_DIR": "/run/user/1000"}
    capability = _ExactUnitStopCapability(
        unit_name="codex-ptest.scope",
        systemctl_fd=5,
        environment=environment,
        timeout=3.0,
    )
    environment["PATH"] = "/tmp/changed"
    assert capability.environment["PATH"] == "/usr/bin"
    with pytest.raises(TypeError):
        capability.environment["PATH"] = "/tmp/changed"  # type: ignore[index]


class _FakeChild:
    def __init__(self, *, stdout: bytes = b"", stderr: bytes = b"", code: int = 0) -> None:
        self.returncode: int | None = None
        self.code = code
        self.killed = False
        self.reaped = False
        self.stdout = asyncio.StreamReader()
        self.stderr = asyncio.StreamReader()
        if stdout:
            self.stdout.feed_data(stdout)
        if stderr:
            self.stderr.feed_data(stderr)
        self.stdout.feed_eof()
        self.stderr.feed_eof()

    async def wait(self) -> int:
        self.reaped = True
        self.returncode = self.code
        return self.code

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9
        self.stdout.feed_eof()
        self.stderr.feed_eof()


@pytest.mark.asyncio
async def test_stop_nonzero_and_output_overflow_fail_closed_and_reap(
    monkeypatch: Any,
) -> None:
    for child in (
        _FakeChild(code=1),
        _FakeChild(stdout=b"x" * (MAX_SYSTEMCTL_OUTPUT_BYTES + 1)),
    ):

        async def execute(*_argv: str, **_kwargs: Any) -> _FakeChild:
            return child

        monkeypatch.setattr(asyncio, "create_subprocess_exec", execute)
        with pytest.raises(ManagerContextUnavailableError):
            await _run_systemctl_stop(("systemctl", "stop", "unit.scope"), {}, 1, pass_fds=())
        assert child.reaped
        if child.code == 0:
            assert child.killed


@pytest.mark.asyncio
async def test_stop_timeout_and_cancellation_kill_and_reap(monkeypatch: Any) -> None:
    for cancelled in (False, True):
        child = _FakeChild()

        async def execute(*_argv: str, **_kwargs: Any) -> _FakeChild:
            child.stdout = asyncio.StreamReader()
            child.stderr = asyncio.StreamReader()
            return child

        monkeypatch.setattr(asyncio, "create_subprocess_exec", execute)
        if cancelled:
            task = asyncio.create_task(
                _run_systemctl_stop(("systemctl", "stop", "unit.scope"), {}, 1, pass_fds=())
            )
            await asyncio.sleep(0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            with pytest.raises(ExactUnitStopUncertainError):
                await _run_systemctl_stop(
                    ("systemctl", "stop", "unit.scope"), {}, 0.01, pass_fds=()
                )
        assert child.killed
        assert child.reaped


@pytest.mark.asyncio
async def test_caller_cancellation_during_stop_timeout_drain_wins_after_join(
    monkeypatch: Any,
) -> None:
    child = _FakeChild()
    cleanup_started = asyncio.Event()
    allow_cleanup = asyncio.Event()
    real_cleanup = manager_context._cleanup_systemctl_stop_child

    async def execute(*_argv: str, **_kwargs: Any) -> _FakeChild:
        child.stdout = asyncio.StreamReader()
        child.stderr = asyncio.StreamReader()
        return child

    async def delayed_cleanup(process: Any, output_tasks: Any) -> None:
        cleanup_started.set()
        await allow_cleanup.wait()
        await real_cleanup(process, output_tasks)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", execute)
    monkeypatch.setattr(manager_context, "_cleanup_systemctl_stop_child", delayed_cleanup)
    task = asyncio.create_task(
        _run_systemctl_stop(("systemctl", "stop", "unit.scope"), {}, 0.01, pass_fds=())
    )
    await cleanup_started.wait()
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    allow_cleanup.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert child.killed and child.reaped
