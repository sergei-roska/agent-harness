"""Crash-injection helpers for the PRODUCT runner recovery tests (M2-03d3b).

`ProcessDied` is a BaseException: it models the whole process dying (nothing in the runner may
catch it). `Crash` is raised by store wrappers right after a call committed, so the caller sees a
failure for a write that is durable: the nastiest window of every write. A crash right before
call n leaves the same durable state as a crash right after call n-1, so "after call n" for every
n covers every prefix.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pytest
from product_runner_support import PROJECT, RunnerEnv

from agent_harness.contracts import ActionIntent, RunScope
from agent_harness.core.product_runner_bundle import with_live_actions, write_request
from agent_harness.core.product_runner_types import AdapterContext
from agent_harness.providers import FakeProviderAdapter


class Crash(Exception):
    """A store call that committed and then 'lost' its caller."""


class ProcessDied(BaseException):  # noqa: N818 - models a kill, not an error
    """The process was killed inside the adapter: no handler of the runner may catch it."""


@dataclass
class CallCounter:
    count: int = 0
    crash_after: int | None = None
    names: list[str] = field(default_factory=list)


def arm(monkeypatch: pytest.MonkeyPatch, env: RunnerEnv, crash_after: int | None) -> CallCounter:
    """Wrap every durable write the runner makes; crash right after call number `crash_after`."""
    counter = CallCounter(crash_after=crash_after)
    targets = (
        (env.execution_store, "write_run_bundle"),
        (env.task_store, "write_task"),
        (env.invocation_store, "register_invocation"),
        (env.invocation_store, "mark_dispatched"),
        (env.invocation_store, "record_response"),
        (env.workspaces, "checkpoint"),
    )
    for target, name in targets:
        monkeypatch.setattr(target, name, _wrap(getattr(target, name), name, counter))
    return counter


def _wrap(real: Callable[..., Any], name: str, counter: CallCounter) -> Callable[..., Any]:
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        counter.count += 1
        counter.names.append(name)
        result = real(*args, **kwargs)
        if counter.crash_after == counter.count:
            raise Crash(f"{name} #{counter.count}")
        return result

    return wrapper


def crash_on(
    monkeypatch: pytest.MonkeyPatch,
    target: object,
    name: str,
    *,
    after: bool = False,
    when: Callable[..., bool] | None = None,
) -> None:
    """Crash once on the first matching call of `target.name` (before it, or after it)."""
    real = getattr(target, name)
    fired = {"done": False}

    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if fired["done"] or (when is not None and not when(*args, **kwargs)):
            return real(*args, **kwargs)
        fired["done"] = True
        if not after:
            raise Crash(name)
        real(*args, **kwargs)
        raise Crash(name)

    monkeypatch.setattr(target, name, wrapper)


class RecordingAdapter:
    """A fake-provider wrapper that logs every execution and can 'die' on chosen Attempts."""

    def __init__(self, log: list[str], dies_on: frozenset[str]) -> None:
        self._inner = FakeProviderAdapter(fixture_test_only=True)
        self._log = log
        self._dies_on = dies_on

    @property
    def capabilities(self) -> Any:
        return self._inner.capabilities

    async def execute(
        self,
        request: Any,
        snapshot: Any,
        attempt: Any,
        *,
        cancellation: Any = None,
        authorizer: Any = None,
        actions: Any = (),
    ) -> Any:
        self._log.append(request.attempt_id)
        if request.attempt_id in self._dies_on:
            raise ProcessDied()
        return await self._inner.execute(
            request,
            snapshot,
            attempt,
            cancellation=cancellation,
            authorizer=authorizer,
            actions=actions,
        )


def recording_factory(
    log: list[str], dies_on: tuple[str, ...] = ()
) -> Callable[[AdapterContext], Any]:
    return lambda context: RecordingAdapter(log, frozenset(dies_on))


def scope_of(task_id: str = "task.one") -> RunScope:
    return RunScope(project_id=PROJECT, task_id=task_id, run_id="run.1")


def invocation_of(env: RunnerEnv, attempt_id: str, task_id: str = "task.one") -> Any:
    return env.invocation_store.get_invocation_for_attempt(scope_of(task_id), attempt_id)


def add_orphan_action(env: RunnerEnv, attempt_id: str = "attempt.1.1") -> None:
    """Write a Run Action that no journal row and no plan backs (a D3 conflict)."""
    stored = env.execution_store.get_run_bundle(scope_of())
    assert stored is not None
    attempt = next(a for a in stored.bundle.attempts if a.attempt_id == attempt_id)
    intent = ActionIntent(
        action_id="action.orphan",
        scope=scope_of(),
        step_id=attempt.step_id,
        attempt_id=attempt_id,
        agent_id=attempt.agent_id,
        snapshot_id=stored.bundle.run.snapshot_id,
        operation="codex.command_execution.approve",
        target="rm -rf",
        arguments_json='{"itemId":"orphan"}',
    )
    target = with_live_actions(stored.bundle, attempt_id, ((intent, datetime.now(UTC)),))
    env.execution_store.write_run_bundle(write_request(scope_of(), stored.storage_revision, target))
