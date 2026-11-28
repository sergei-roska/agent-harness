from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from agent_harness.contracts.execution import RunScope
from agent_harness.core.product_runner_types import ProcessBoundaryContext, ProcessBoundaryRequest
from agent_harness.runtime import product_process_use_generations as generations
from agent_harness.runtime import product_recovery as recovery
from agent_harness.state.invocations import ProviderInvocationKey, ProviderProcessUsePage

OLD_BOOT = "e" * 8 + "-0000-4000-8000-" + "0" * 12
NEW_BOOT = "f" * 8 + "-0000-4000-8000-" + "0" * 12


def test_profile_without_process_uses_is_valid_journal_scope() -> None:
    """A generation that never launched a provider process has nothing to recover."""
    journal = SimpleNamespace(
        list_process_uses=lambda *_args, **_kwargs: ProviderProcessUsePage(records=())
    )

    scope = recovery._validate_process_bound_journal_scope(
        journal, "runtime.one", 11, "a" * 64, frozenset({"profile.one"})
    )

    assert scope == {}


@pytest.mark.parametrize("scenario", ["boot_changed", "same_boot_empty", "same_boot_active"])
def test_abandoned_recovery_proves_an_older_generation_attempt(
    monkeypatch: pytest.MonkeyPatch, scenario: str
) -> None:
    from contextlib import asynccontextmanager

    key = ProviderInvocationKey(
        scope=RunScope(project_id="project.one", task_id="task.one", run_id="run.one"),
        attempt_id="attempt.one",
        request_id="request.one",
    )

    class FakeCapsule:
        profiles = (SimpleNamespace(profile_id="profile.one"),)

    class FakeIntent:
        invocation_key = key
        process_use_id = "codex.process-use." + "d" * 32
        unit_name = "harness-profile-one.scope"
        profile_id = "profile.one"

    record = SimpleNamespace(
        intent=SimpleNamespace(
            runtime_id="runtime.one",
            owner_generation=3,
            capsule_digest="a" * 64,
            intent_payload=b"fixture",
            process_use_id=FakeIntent.process_use_id,
        ),
        events=(SimpleNamespace(event_kind="PROVEN_EMPTY", sequence=2, event_digest="c" * 64),),
    )
    resources: Any = SimpleNamespace(
        invocations=SimpleNamespace(
            list_process_uses=lambda _rt, generation, **_kw: SimpleNamespace(
                records=(record,) if generation == 3 else (), next_cursor=None
            )
        ),
        control=SimpleNamespace(
            get_owner_revision=lambda generation, _revision: SimpleNamespace(
                identity=SimpleNamespace(runtime_id="runtime.one", generation=generation),
                process=SimpleNamespace(boot_id=OLD_BOOT),
            )
        ),
    )
    observed: list[tuple[int, Any]] = []

    class FakeLock:
        def revalidate(self) -> None:
            return None

    @asynccontextmanager
    async def fake_session(_runtime: str, generation: int, *_args: Any, **kwargs: Any) -> Any:
        observed.append((generation, kwargs["target_invocation_key"]))
        if scenario == "same_boot_active":
            raise RuntimeError(
                "exact Task recovery requires prior owner cleanup of the active unit"
            )
        await kwargs["_locked_result_consumer"](
            SimpleNamespace(recovered_process_use_ids=(), already_proven_empty_ids=("x",)),
            FakeLock(),
        )
        yield SimpleNamespace(journal_records=(record,), profile_lock=FakeLock())

    @asynccontextmanager
    async def fence() -> Any:
        yield None

    authority: Any = SimpleNamespace(_validate=lambda: None, recovery_fence=fence)
    current = NEW_BOOT if scenario == "boot_changed" else OLD_BOOT
    monkeypatch.setattr(recovery, "RecoveryCapsuleV2", FakeCapsule)
    monkeypatch.setattr(recovery, "load_recovery_capsule", lambda *_a, **_k: FakeCapsule())
    monkeypatch.setattr(recovery, "read_current_boot_id", lambda: current)
    monkeypatch.setattr(recovery, "validate_process_use_record", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(recovery, "recover_profile_process_use_session", fake_session)
    monkeypatch.setattr(generations, "capsule_sha256", lambda _capsule: "a" * 64)
    monkeypatch.setattr(generations, "TaskAttemptProcessUseIntentV2", FakeIntent)
    monkeypatch.setattr(generations, "decode_process_use_intent_v2", lambda *_a: FakeIntent())
    context = ProcessBoundaryContext("runtime.one", 11, "a" * 64)
    request = ProcessBoundaryRequest(
        context=context, provider_id="provider.codex", profile_id="profile.one", invocation_key=key
    )

    def prove() -> Any:
        return asyncio.run(
            recovery._older_generation_boundary_proof(resources, context, request, authority, None)
        )

    if scenario == "boot_changed":
        assert prove().detail == f"BOOT_CHANGED:{OLD_BOOT}:{NEW_BOOT}"
        assert observed == []
    elif scenario == "same_boot_empty":
        assert prove().detail == f"PROVEN_EMPTY:2:{'c' * 64}"
        assert observed == [(3, key)]
    else:
        with pytest.raises(RuntimeError, match="active unit"):
            prove()
        assert observed == [(3, key)]
