"""Shared real-store fixtures for the PRODUCT runner tests (M2-03d3a).

Real disposable stores (configuration, execution, invocation v2, artifacts, Tasks, product
catalog), a real git repository and workspace manager, the fake provider adapter or a scripted
journaling adapter, and a scripted quota observer. No live provider, process or network.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from agent_harness.contracts import (
    AccountProfile,
    ActionIntent,
    ActionRecord,
    AgentDefinition,
    AttemptRecord,
    ConfigurationSnapshot,
    GlobalInstructionBundle,
    ProviderEventBatch,
    ProviderExecutionRequest,
    ProviderExecutionResult,
    RoleDefinition,
)
from agent_harness.contracts.providers import (
    CapabilitySet,
    ProviderError,
    ProviderEvent,
    ProviderObservationEvidence,
    ProviderProgressPayload,
    ProviderTerminalPayload,
    QuotaObservation,
)
from agent_harness.core.product_runner import ProductRunner
from agent_harness.core.product_runner_types import (
    AdapterContext,
    BoundaryProof,
    ProcessBoundary,
    ProductRunnerSettings,
    QuotaReading,
)
from agent_harness.core.product_snapshot import build_product_snapshot
from agent_harness.core.workspaces import (
    ProjectRepositorySettings,
    WorkspaceManager,
    WorkspaceSettings,
)
from agent_harness.providers import FakeProviderAdapter, ProviderAdapterResult
from agent_harness.providers.base import ActionAuthorizer, ActionJournal, LiveActionDecision
from agent_harness.state import (
    SQLiteArtifactContentStore,
    SQLiteConfigurationStore,
    SQLiteExecutionStore,
    SQLiteProviderInvocationStore,
    SQLiteTaskStore,
    StoredTaskRecord,
    TaskKey,
)
from agent_harness.state.product_catalog import CatalogAgent, CatalogProfile, CatalogRole
from agent_harness.state.sqlite_product_catalog import SQLiteProductCatalog

PATH = os.environ["PATH"]
PROJECT = "project.runner"
ROLE = "role.dev"
FAKE_CAPABILITY = "execution.fake_fixture"
GLOBAL = GlobalInstructionBundle(bundle_id="global.runner", revision=1, text="Global rules.")
NOW = datetime(2026, 11, 4, 12, tzinfo=UTC)


def raw_git(cwd: Path, *args: str) -> str:
    environment = {
        "PATH": PATH,
        "HOME": str(cwd),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
    }
    done = subprocess.run(
        ["git", "-c", "user.name=Tester", "-c", "user.email=tester@example.invalid", *args],
        cwd=cwd,
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def make_repository(base: Path) -> Path:
    repo = base / "repo"
    repo.mkdir()
    raw_git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("hello\n")
    raw_git(repo, "add", "README.md")
    raw_git(repo, "commit", "-q", "-m", "initial")
    return repo


# ---- quota readings ---------------------------------------------------------------------


def _evidence(when: datetime) -> ProviderObservationEvidence:
    return ProviderObservationEvidence(
        source="TEST_FIXTURE", reference="runner test observation", observed_at=when, test_only=True
    )


def reading(
    availability: str = "AVAILABLE",
    *,
    billing: str = "SUBSCRIPTION_INCLUDED",
    percent: int | None = 10,
    reset_at: datetime | None = None,
    account: str | None = None,
) -> QuotaReading:
    when = datetime.now(UTC)
    observation = QuotaObservation(
        availability=availability,  # type: ignore[arg-type]
        observed_at=when,
        reset_at=reset_at,
        billing=billing,  # type: ignore[arg-type]
        quota_evidence=_evidence(when),
        billing_evidence=_evidence(when) if billing != "UNKNOWN" else None,
    )
    return QuotaReading(
        observation=observation, max_used_percent=percent, account_id_sha256=account
    )


@dataclass
class ScriptedObserver:
    """A quota observer whose answer per profile can change between calls."""

    answers: dict[str, QuotaReading | Exception] = field(default_factory=dict)
    queued: dict[str, list[QuotaReading | Exception]] = field(default_factory=dict)
    default: QuotaReading | None = None
    calls: list[str] = field(default_factory=list)

    async def __call__(self, profile_id: str) -> QuotaReading:
        self.calls.append(profile_id)
        queue = self.queued.get(profile_id)
        answer = queue.pop(0) if queue else self.answers.get(profile_id, self.default)
        if answer is None:
            raise RuntimeError("no scripted observation")
        if isinstance(answer, Exception):
            raise answer
        return answer


@dataclass
class ScriptedBoundary:
    """A process-boundary port: `proven` answers per call (the last one repeats), or raises."""

    proven: list[bool | Exception] = field(default_factory=lambda: [True])
    calls: list[str] = field(default_factory=list)

    async def __call__(self, profile_id: str) -> BoundaryProof:
        self.calls.append(profile_id)
        answer = self.proven.pop(0) if len(self.proven) > 1 else self.proven[0]
        if isinstance(answer, Exception):
            raise answer
        return BoundaryProof(empty=answer, detail="" if answer else "scripted: not empty")


# ---- adapters ---------------------------------------------------------------------------


class NotStartedError(Exception):
    """Test stand-in for a typed non-provider failure (Codex: CodexNonProviderError)."""

    code = "PROFILE_BUSY"

    def __init__(self, *, contained: bool = True) -> None:
        super().__init__("boundary failure")
        self.contained = contained


class ScriptedAdapter:
    """A journaling adapter that is not the Fake adapter: writes files, requests approvals.

    `outcome` SUCCEEDED / FAILED (error_kind) / QUOTA. Approvals are (name, allow) pairs that go
    through the journal and then the authorizer (the journal row is committed before the answer).
    """

    def __init__(
        self,
        resolver: Callable[[str], Path],
        *,
        outcome: str = "SUCCEEDED",
        write: dict[str, str] | None = None,
        approvals: tuple[str, ...] = (),
        message: str = "Done.",
        error_kind: str = "PROVIDER_FAILURE",
        process_terminated: bool = True,
        raise_error: BaseException | None = None,
        crash_after_approvals: bool = False,
        crash_with: BaseException | None = None,
        gate: asyncio.Event | None = None,
    ) -> None:
        self._resolver = resolver
        self._outcome = outcome
        self._write = write or {}
        self._approvals = approvals
        self._message = message
        self._error_kind = error_kind
        self._process_terminated = process_terminated
        self._raise = raise_error
        self._crash_after_approvals = crash_after_approvals
        self._crash_with = crash_with
        self._gate = gate
        self.executed = False
        identity = FakeProviderAdapter.identity
        self._capabilities = FakeProviderAdapter(fixture_test_only=True).capabilities
        self._identity = identity

    @property
    def capabilities(self) -> CapabilitySet:
        return self._capabilities

    async def execute(
        self,
        request: ProviderExecutionRequest,
        snapshot: ConfigurationSnapshot,
        attempt: AttemptRecord,
        *,
        cancellation: asyncio.Event | None = None,
        authorizer: ActionAuthorizer | None = None,
        actions: tuple[ActionIntent, ...] = (),
        action_journal: ActionJournal | None = None,
    ) -> ProviderAdapterResult:
        self.executed = True
        if self._raise is not None:
            raise self._raise
        started = datetime.now(UTC)
        if self._gate is not None:
            await self._gate.wait()
        records: list[ActionRecord] = []
        for index, name in enumerate(self._approvals, 1):
            intent = ActionIntent(
                action_id=f"action.{attempt.attempt_id.split('.', 1)[1].replace('.', '-')}-{index}",
                scope=request.scope,
                step_id=request.step_id,
                attempt_id=request.attempt_id,
                agent_id=request.agent_id,
                snapshot_id=request.snapshot_id,
                operation="codex.command_execution.approve",
                target=name,
                arguments_json='{"itemId":"cmd"}',
            )
            created = datetime.now(UTC)
            assert action_journal is not None
            await action_journal.record_intent(intent)
            allowed = False  # no authorizer: the request is declined (POLICY_ABSENT)
            if authorizer is not None:
                allowed = (await authorizer(intent)).allowed
            decision = LiveActionDecision(
                source="AUTHORIZER" if allowed else "ADAPTER_DECLINED",
                allowed=allowed,
                reason="confined to the workspace" if allowed else "declined",
                answer_json='{"decision":"accept"}' if allowed else '{"decision":"decline"}',
            )
            await action_journal.record_decision(intent, decision)
            done = datetime.now(UTC)
            records.append(
                ActionRecord(
                    intent=intent,
                    outcome="SUCCEEDED" if allowed else "FAILED",
                    created_at=created,
                    updated_at=done,
                    dispatched_at=done if allowed else None,
                    finished_at=done,
                )
            )
        if self._crash_after_approvals:
            raise self._crash_with or RuntimeError("adapter crashed after its approvals journaled")
        workspace = self._resolver(request.workspace_ref)
        for relative, text in self._write.items():
            (workspace / relative).write_text(text)
        finished = datetime.now(UTC)
        quota = None
        error = None
        if self._outcome == "SUCCEEDED":
            outcome = "SUCCEEDED"
        else:
            outcome = "FAILED"
            if self._outcome == "QUOTA":
                quota = QuotaObservation(
                    availability="EXHAUSTED",
                    observed_at=finished,
                    quota_evidence=_evidence(finished),
                )
                error = ProviderError(
                    kind="VERIFIED_QUOTA", message="exhausted", observed_at=finished
                )
            else:
                error = ProviderError(
                    kind=self._error_kind,  # type: ignore[arg-type]
                    message="provider failed",
                    observed_at=finished,
                )
        observed = datetime.now(UTC)
        result = ProviderExecutionResult(
            request_id=request.request_id,
            scope=request.scope,
            attempt_id=request.attempt_id,
            outcome=outcome,  # type: ignore[arg-type]
            started_at=started,
            finished_at=finished,
            observed_at=observed,
            process_terminated=self._process_terminated,
            effects="COMPLETE" if records and outcome == "SUCCEEDED" else "NONE",
            error=error,
            quota=quota,
        )
        events = (
            ProviderEvent(
                request_id=request.request_id,
                scope=request.scope,
                attempt_id=request.attempt_id,
                sequence=0,
                occurred_at=started,
                payload=ProviderProgressPayload(message=self._message),
            ),
            ProviderEvent(
                request_id=request.request_id,
                scope=request.scope,
                attempt_id=request.attempt_id,
                sequence=1,
                occurred_at=observed,
                payload=ProviderTerminalPayload(outcome=outcome),  # type: ignore[arg-type]
            ),
        )
        return ProviderAdapterResult(
            exchange=ProviderEventBatch(request=request, events=events, result=result),
            actions=tuple(records),
        )


# ---- the environment --------------------------------------------------------------------


@dataclass
class RunnerEnv:
    root: Path
    repository: Path
    catalog: SQLiteProductCatalog
    configuration_store: SQLiteConfigurationStore
    execution_store: SQLiteExecutionStore
    invocation_store: SQLiteProviderInvocationStore
    content_store: SQLiteArtifactContentStore
    task_store: SQLiteTaskStore
    workspaces: WorkspaceManager
    observer: ScriptedObserver
    snapshot: ConfigurationSnapshot
    runner: ProductRunner
    contexts: list[AdapterContext]
    factory_queue: list[Callable[[AdapterContext], Any]]
    state_root: Path
    new_runner: Callable[..., ProductRunner]

    def key(self, task_id: str = "task.one") -> TaskKey:
        return TaskKey(project_id=PROJECT, task_id=task_id)

    def head(self, task_id: str = "task.one") -> StoredTaskRecord:
        stored = self.task_store.get_task(self.key(task_id))
        assert stored is not None
        return stored

    def bundle(self, task_id: str = "task.one") -> Any:
        from agent_harness.contracts import RunScope

        stored = self.execution_store.get_run_bundle(
            RunScope(project_id=PROJECT, task_id=task_id, run_id="run.1")
        )
        assert stored is not None
        return stored.bundle

    def fake(self, scenario: str = "SUCCESS") -> Callable[[AdapterContext], Any]:
        return lambda context: FakeProviderAdapter(
            fixture_test_only=True,
            scenario=scenario,  # type: ignore[arg-type]
        )

    def scripted(self, **options: Any) -> Callable[[AdapterContext], Any]:
        return lambda context: ScriptedAdapter(context.workspace_resolver, **options)


def make_env(
    tmp_path: Path,
    *,
    profiles: tuple[str, ...] = ("alpha", "beta"),
    default_reading: QuotaReading | None = None,
    settings: ProductRunnerSettings | None = None,
    authorizer: ActionAuthorizer | None = None,
    limits: tuple[int, int, int] | None = None,
    status: str = "PRODUCT",
    opt_in: bool = True,
    shared_account: dict[str, str] | None = None,
    process_boundary: ProcessBoundary | None = None,
    reviewer: bool = False,
) -> RunnerEnv:
    base = tmp_path / "scratch"
    base.mkdir(parents=True)
    base = base.resolve()
    repository = make_repository(base)
    state_root = base / "state"
    state_root.mkdir()
    catalog = SQLiteProductCatalog(base / "catalog.sqlite", test_only_opt_in=opt_in)
    catalog.put_role(
        CatalogRole(
            role=RoleDefinition(
                role_id=ROLE, revision=1, name="Developer fixture", base_instructions="Role rules."
            ),
            status=status,  # type: ignore[arg-type]
        ),
        None,
    )
    if status == "PRODUCT":
        catalog.approve_role(ROLE, 1, actor="user.owner", at=NOW, expected_events=0)
    agent_ids = []
    for index, name in enumerate(profiles):
        catalog.put_profile(
            CatalogProfile(
                settings_revision=1,
                profile=AccountProfile(
                    profile_id=f"profile.{name}",
                    revision=1,
                    name=f"Profile {name}",
                    provider_id=FakeProviderAdapter.identity.provider_id,
                ),
                profiles_root_ref="/var/lib/harness-test/profiles",
                enabled=True,
                account_id_sha256=(shared_account or {}).get(name),
            ),
            None,
        )
        catalog.put_agent(
            CatalogAgent(
                agent=AgentDefinition(
                    agent_id=f"agent.{name}",
                    revision=1,
                    name=f"Agent {name}",
                    role_id=ROLE,
                    role_revision=1,
                    provider_id=FakeProviderAdapter.identity.provider_id,
                    profile_id=f"profile.{name}",
                    priority=index,
                ),
                status=status,  # type: ignore[arg-type]
            ),
            None,
        )
        agent_ids.append(f"agent.{name}")
    if reviewer:
        # A Reviewer/Tester Role of a disposable test catalog; it activates nothing real.
        from agent_harness.roles.reviewer_tester import reviewer_tester_role

        reviewer_role = reviewer_tester_role()
        catalog.put_role(CatalogRole(role=reviewer_role, status=status), None)  # type: ignore[arg-type]
        if status == "PRODUCT":
            catalog.approve_role(
                reviewer_role.role_id, 1, actor="user.owner", at=NOW, expected_events=0
            )
        catalog.put_profile(
            CatalogProfile(
                settings_revision=1,
                profile=AccountProfile(
                    profile_id="profile.rev",
                    revision=1,
                    name="Profile rev",
                    provider_id=FakeProviderAdapter.identity.provider_id,
                ),
                profiles_root_ref="/var/lib/harness-test/profiles",
                enabled=True,
            ),
            None,
        )
        catalog.put_agent(
            CatalogAgent(
                agent=AgentDefinition(
                    agent_id="agent.rev",
                    revision=1,
                    name="Agent rev",
                    role_id=reviewer_role.role_id,
                    role_revision=1,
                    provider_id=FakeProviderAdapter.identity.provider_id,
                    profile_id="profile.rev",
                    priority=0,
                ),
                status=status,  # type: ignore[arg-type]
            ),
            None,
        )
        agent_ids.append("agent.rev")
    if limits is not None:
        from agent_harness.state.product_catalog import ProjectRunnerLimits

        catalog.put_limits(
            ProjectRunnerLimits(
                project_id=PROJECT,
                settings_revision=1,
                max_attempts_per_step=limits[0],
                max_steps_per_run=limits[1],
                max_model_turns_per_task=limits[2],
            ),
            None,
        )
    configuration_store = SQLiteConfigurationStore(base / "configuration.sqlite")
    build = build_product_snapshot(
        catalog,
        configuration_store,
        project_id=PROJECT,
        agent_ids=agent_ids,
        global_instructions=GLOBAL,
        snapshot_id="snapshot.runner",
        created_at=NOW,
        project_name="Runner fixture",
        project_type="software",
    )
    execution_store = SQLiteExecutionStore(base / "execution.sqlite", configuration_store)
    invocation_store = SQLiteProviderInvocationStore(
        base / "invocations.sqlite", execution_store, format_version=3
    )
    content_store = SQLiteArtifactContentStore(base / "artifacts.sqlite")
    task_store = SQLiteTaskStore(
        base / "tasks.sqlite",
        configuration_store,
        execution_store,
        invocation_history=invocation_store,
        content_store=content_store,
    )
    workspaces = WorkspaceManager(
        state_root,
        ProjectRepositorySettings(PROJECT, repository, "main"),
        WorkspaceSettings(path=PATH),
    )
    observer = ScriptedObserver(default=default_reading or reading())
    contexts: list[AdapterContext] = []
    queue: list[Callable[[AdapterContext], Any]] = []

    def factory(context: AdapterContext) -> Any:
        contexts.append(context)
        if not queue:
            raise AssertionError("no adapter was queued for this Attempt")
        return queue.pop(0)(context)

    def build_runner(**overrides: Any) -> ProductRunner:
        """A fresh runner over the same stores (a restart); keyword overrides replace ports."""
        arguments: dict[str, Any] = {
            "state_root": state_root,
            "project_id": PROJECT,
            "role_id": ROLE,
            "configuration_store": configuration_store,
            "execution_store": execution_store,
            "invocation_store": invocation_store,
            "content_store": content_store,
            "task_store": task_store,
            "catalog": catalog,
            "workspaces": workspaces,
            "adapter_factory": factory,
            "quota_observer": observer,
            "settings": settings
            or ProductRunnerSettings(
                required_capability_ids=(FAKE_CAPABILITY,),
                non_provider_errors=(NotStartedError,),
            ),
            "authorizer": authorizer,
            "process_boundary": process_boundary,
        }
        arguments.update(overrides)
        return ProductRunner(**arguments)

    runner = build_runner()
    return RunnerEnv(
        root=base,
        repository=repository,
        catalog=catalog,
        configuration_store=configuration_store,
        execution_store=execution_store,
        invocation_store=invocation_store,
        content_store=content_store,
        task_store=task_store,
        workspaces=workspaces,
        observer=observer,
        snapshot=build.snapshot,
        runner=runner,
        contexts=contexts,
        factory_queue=queue,
        state_root=state_root,
        new_runner=build_runner,
    )


async def submit(env: RunnerEnv, task_id: str = "task.one", **overrides: Any) -> TaskKey:
    arguments: dict[str, Any] = {
        "task_id": task_id,
        "goal": "Add a greeting file.",
        "acceptance_criteria": ("greeting.txt exists on the Task branch.",),
        "snapshot_id": "snapshot.runner",
    }
    arguments.update(overrides)
    return await env.runner.submit(**arguments)


def fast_quota_settings() -> ProductRunnerSettings:
    """One-second quota back-off, so a test can let a quota exclusion lapse by sleeping."""
    return ProductRunnerSettings(
        required_capability_ids=("execution.fake_fixture",),
        non_provider_errors=(NotStartedError,),
        quota_check_delay_seconds=0,
        quota_backoff_seconds=1,
        quota_backoff_max_seconds=1,
    )


async def after_quota_backoff() -> None:
    await asyncio.sleep(1.2)


def later(seconds: int) -> datetime:
    return datetime.now(UTC) + timedelta(seconds=seconds)
