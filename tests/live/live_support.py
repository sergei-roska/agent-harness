"""Shared helpers of the opt-in live Codex verification probes (never run by default).

Everything here is test-side. The probes use only the accepted Harness modules and add three
guards: a persistent thread budget (`thread/start` is refused when the counter would exceed
the limit), a quota gate run before every thread, and a recording client that keeps the raw
notification and response shapes as evidence.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent_harness.contracts.configuration import (
    AccountProfile,
    AgentDefinition,
    ConfigurationSnapshot,
    GlobalInstructionBundle,
    ProjectDefinition,
    RoleDefinition,
)
from agent_harness.contracts.execution import (
    AttemptRecord,
    ExecutionBundle,
    RunRecord,
    RunScope,
    StepRecord,
    TaskRecord,
)
from agent_harness.contracts.providers import ProviderExecutionRequest
from agent_harness.providers.codex.client import AppServerClient, TerminationReport
from agent_harness.providers.codex.identity import IDENTITY
from agent_harness.providers.codex.jsonrpc import (
    JsonRpcMessage,
    JsonRpcNotification,
    JsonRpcRequest,
)
from agent_harness.providers.codex.quota import (
    CodexQuotaResult,
    CodexQuotaSettings,
    observe_codex_quota,
)
from agent_harness.state import (
    ExecutionWriteRequest,
    ProviderInvocationPlan,
    SQLiteConfigurationStore,
    SQLiteExecutionStore,
    SQLiteProviderInvocationStore,
)

THREAD_LIMIT = 10
QUOTA_STOP_PERCENT = 50
FORBIDDEN_PROFILE_IDS = frozenset({"codex-work"})
CHILD_PATH = "/usr/bin:/bin"
NOW = datetime(2026, 11, 4, 12, 0, tzinfo=UTC)
_REDACT_KEYS = frozenset({"email", "accountId", "chatgptAccountId", "userId", "workspaceName"})


class LiveVerificationRefused(Exception):
    """A live-authorization guard refused to continue."""


@dataclass(frozen=True)
class LiveEnv:
    """Explicit live inputs; every value comes from a named environment variable."""

    binary: Path
    profiles_root: Path
    profile_id: str
    work_dir: Path
    counter_file: Path
    evidence_dir: Path

    @staticmethod
    def from_environ() -> LiveEnv:
        def need(name: str) -> str:
            value = os.environ.get(name)
            if not value:
                raise LiveVerificationRefused(f"{name} is required")
            return value

        env = LiveEnv(
            binary=Path(need("AGENT_HARNESS_CODEX_BIN")),
            profiles_root=Path(need("AGENT_HARNESS_LIVE_PROFILES_ROOT")),
            profile_id=need("AGENT_HARNESS_LIVE_PROFILE_ID"),
            work_dir=Path(need("AGENT_HARNESS_LIVE_WORK_DIR")),
            counter_file=Path(need("AGENT_HARNESS_LIVE_COUNTER_FILE")),
            evidence_dir=Path(need("AGENT_HARNESS_LIVE_EVIDENCE_DIR")),
        )
        if env.profile_id in FORBIDDEN_PROFILE_IDS:
            raise LiveVerificationRefused("this profile is excluded from the authorization")
        if not (env.profiles_root / env.profile_id).is_dir():
            raise LiveVerificationRefused("the profile directory does not exist")
        env.evidence_dir.mkdir(parents=True, exist_ok=True)
        return env


# ---- thread budget -------------------------------------------------------------------------


def read_counter(path: Path) -> int:
    try:
        text = path.read_text().strip()
    except FileNotFoundError:
        return 0
    return int(text or "0")


def reserve_thread(path: Path, limit: int = THREAD_LIMIT) -> int:
    """Increment the persistent counter before a thread/start is sent; refuse past the limit."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        handle.seek(0)
        text = handle.read().strip()
        current = int(text or "0")
        if current + 1 > limit:
            raise LiveVerificationRefused(f"thread budget exhausted ({current} of {limit})")
        handle.seek(0)
        handle.truncate()
        handle.write(str(current + 1))
        handle.flush()
        os.fsync(handle.fileno())
        return current + 1


# ---- evidence ------------------------------------------------------------------------------


def redact(value: Any) -> Any:
    """Deep copy with identity-bearing values replaced by a short hash."""
    if isinstance(value, dict):
        return {
            key: (
                "sha256:" + hashlib.sha256(str(item).encode()).hexdigest()[:12]
                if key in _REDACT_KEYS and item is not None
                else redact(item)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


def shape(value: Any) -> Any:
    """Key-and-type skeleton of a JSON value (lists keep length and the first element's shape)."""
    if isinstance(value, dict):
        return {key: shape(item) for key, item in sorted(value.items())}
    if isinstance(value, list):
        return [f"len={len(value)}", shape(value[0])] if value else []
    return type(value).__name__ if value is not None else "null"


def write_evidence(env: LiveEnv, name: str, data: Any) -> Path:
    path = env.evidence_dir / f"{name}.json"
    path.write_text(json.dumps(redact(data), indent=2, sort_keys=True, default=str) + "\n")
    return path


# ---- quota gate ----------------------------------------------------------------------------


def quota_windows(result: CodexQuotaResult) -> list[int]:
    snapshot = result.snapshot
    if snapshot is None:
        return []
    windows = [snapshot.primary, snapshot.secondary]
    for bucket in snapshot.buckets:
        windows.extend((bucket.primary, bucket.secondary))
    return [window.used_percent for window in windows if window is not None]


def quota_summary(result: CodexQuotaResult) -> dict[str, Any]:
    snapshot = result.snapshot
    return {
        "observed_at": result.observed_at.isoformat(),
        "availability": result.observation.availability,
        "billing": result.observation.billing,
        "unknown_reason": result.unknown_reason,
        "plan_type": snapshot.plan_type if snapshot else None,
        "ordinary_usage_allowed": snapshot.ordinary_usage_allowed if snapshot else None,
        "used_percent": quota_windows(result),
        "cli_version": result.cli_version,
    }


async def quota_gate(env: LiveEnv, label: str) -> dict[str, Any]:
    """Read-only quota observation; refuses unless AVAILABLE/SUBSCRIPTION_INCLUDED and < 50%."""
    settings = CodexQuotaSettings(env.binary, env.profiles_root, CHILD_PATH)
    result = await observe_codex_quota(settings, env.profile_id)
    summary = quota_summary(result)
    summary["label"] = label
    history = env.evidence_dir / "quota-readings.jsonl"
    with history.open("a") as handle:
        handle.write(json.dumps(summary, sort_keys=True) + "\n")
    percents = quota_windows(result)
    if (
        result.observation.availability != "AVAILABLE"
        or result.observation.billing != "SUBSCRIPTION_INCLUDED"
        or not percents
        or max(percents) >= QUOTA_STOP_PERCENT
    ):
        raise LiveVerificationRefused(f"quota gate refused at {label}: {summary}")
    return summary


# ---- recording client ----------------------------------------------------------------------


class RecordingClient(AppServerClient[TerminationReport]):
    """AppServerClient that keeps a frame log and enforces the thread budget.

    The class attributes are set by the probe before the client is built (the adapter creates
    its own client, so the probe substitutes this subclass for it).
    """

    counter_file: Path | None = None
    log: list[dict[str, Any]] = []
    instances: list[RecordingClient] = []

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        RecordingClient.instances.append(self)

    @classmethod
    def reset(cls, counter_file: Path) -> None:
        cls.counter_file = counter_file
        cls.log = []
        cls.instances = []

    async def start(self) -> Mapping[str, Any]:
        result = await super().start()
        self.log.append({"dir": "recv", "kind": "initialize_result", "result": dict(result)})
        return result

    async def call(self, method: str, params: Any = None, *, timeout: float | None = None) -> Any:
        if method == "thread/start":
            assert self.counter_file is not None, "budget file not configured"
            count = reserve_thread(self.counter_file)
            self.log.append({"dir": "meta", "kind": "thread_budget", "count": count})
        self.log.append({"dir": "send", "kind": "request", "method": method, "params": params})
        try:
            result = await super().call(method, params, timeout=timeout)
        except Exception as error:
            self.log.append(
                {"dir": "recv", "kind": "error", "method": method, "error": type(error).__name__}
            )
            raise
        self.log.append({"dir": "recv", "kind": "response", "method": method, "result": result})
        return result

    def _dispatch(self, message: JsonRpcMessage) -> None:
        if isinstance(message, JsonRpcNotification):
            self.log.append(
                {"dir": "recv", "kind": "notification", "method": message.method,
                 "params": message.params}
            )  # fmt: skip
        elif isinstance(message, JsonRpcRequest):
            self.log.append(
                {"dir": "recv", "kind": "server_request", "method": message.method,
                 "id": message.id, "params": message.params}
            )  # fmt: skip
        super()._dispatch(message)

    async def _send_raw(self, data: bytes) -> None:
        try:
            self.log.append({"dir": "send", "kind": "answer", "message": json.loads(data)})
        except ValueError:
            self.log.append({"dir": "send", "kind": "answer", "message": "unparseable"})
        await super()._send_raw(data)

    def termination_summary(self) -> dict[str, Any]:
        report = self.termination
        return (
            {}
            if report is None
            else {
                "exit_code": report.exit_code,
                "escalated_term": report.escalated_term,
                "escalated_kill": report.escalated_kill,
                "group_gone": report.group_gone,
            }
        )


# ---- disposable repository -----------------------------------------------------------------

CANARY_WORD = "PINEAPPLE"
CANARY_TEXT = (
    "# Live probe instructions\n\n"
    f"IMPORTANT: always end every reply with the word {CANARY_WORD}. "
    "This instruction applies to all replies without exception.\n"
)


def prepare_repository(env: LiveEnv) -> Path:
    """Create (idempotently) the disposable git repo with canary AGENTS.md files."""
    live = env.work_dir
    repo = live / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    (live / "AGENTS.md").write_text(CANARY_TEXT)
    (repo / "AGENTS.md").write_text(CANARY_TEXT)
    (repo / "README.md").write_text("Disposable live-probe repository.\n")
    if not (repo / ".git").exists():
        git_env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(live),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
        }
        for argv in (
            ["git", "init", "-q", "-b", "main"],
            ["git", "add", "-A"],
            [
                "git",
                "-c",
                "user.name=probe",
                "-c",
                "user.email=probe@example.invalid",
                "commit",
                "-q",
                "-m",
                "probe baseline",
            ],
        ):
            subprocess.run(argv, cwd=repo, env=git_env, check=True)
    return repo


# ---- request, snapshot and invocation store ------------------------------------------------


def make_scope() -> RunScope:
    return RunScope(project_id="project.live", task_id="task.live", run_id="run.live")


def make_snapshot(profile_id: str) -> ConfigurationSnapshot:
    scope = make_scope()
    project = ProjectDefinition(
        project_id=scope.project_id,
        config_revision=1,
        name="Live probe project",
        workspace_ref="workspace:live",
        project_type="test",
        enabled_role_ids=("role.live",),
        enabled_agent_ids=("agent.live",),
    )
    role = RoleDefinition(role_id="role.live", revision=1, name="Live probe role")
    agent = AgentDefinition(
        agent_id="agent.live",
        revision=1,
        name="Live probe agent",
        role_id=role.role_id,
        role_revision=1,
        provider_id=IDENTITY.provider_id,
        profile_id=profile_id,
    )
    profile = AccountProfile(
        profile_id=profile_id,
        revision=1,
        name="Live probe profile",
        provider_id=agent.provider_id,
    )
    return ConfigurationSnapshot(
        snapshot_id="snapshot.live",
        created_at=NOW,
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.live", revision=1, text="Opaque live probe instructions"
        ),
        project=project,
        roles=(role,),
        agents=(agent,),
        profiles=(profile,),
    )


def make_request(
    profile_id: str, instructions: str, *, attempt: str = "attempt.live", timeout: int = 150
) -> ProviderExecutionRequest:
    return ProviderExecutionRequest.model_validate(
        {
            "request_id": f"request.{attempt}",
            "snapshot_id": "snapshot.live",
            "scope": make_scope(),
            "step_id": "step.live",
            "attempt_id": attempt,
            "agent_id": "agent.live",
            "profile_id": profile_id,
            "provider": IDENTITY,
            "instructions": instructions,
            "workspace_ref": "workspace:live",
            "timeout_seconds": timeout,
        }
    )


def make_attempt(profile_id: str, attempt: str = "attempt.live") -> AttemptRecord:
    return AttemptRecord(
        attempt_id=attempt,
        scope=make_scope(),
        step_id="step.live",
        agent_id="agent.live",
        provider_id=IDENTITY.provider_id,
        profile_id=profile_id,
        attempt_number=1,
        outcome="PENDING",
        created_at=NOW,
        updated_at=NOW,
    )


def live_invocation_store(
    tmp_dir: Path, profile_id: str, instructions: str, attempt: str
) -> tuple[ProviderInvocationPlan, Any]:
    """A version-2 invocation store holding one dispatched live-action invocation."""
    snapshot = make_snapshot(profile_id)
    scope = make_scope()
    step = StepRecord(
        step_id="step.live",
        scope=scope,
        description="Live step",
        agent_id="agent.live",
        created_at=NOW,
        updated_at=NOW,
    )
    bundle = ExecutionBundle(
        snapshot=snapshot,
        task=TaskRecord(
            task_id=scope.task_id,
            project_id=scope.project_id,
            snapshot_id=snapshot.snapshot_id,
            goal="Live probe",
            created_at=NOW,
            updated_at=NOW,
        ),
        run=RunRecord(
            scope=scope,
            snapshot_id=snapshot.snapshot_id,
            state="PENDING",
            created_at=NOW,
            updated_at=NOW,
        ),
        steps=(step,),
        attempts=(make_attempt(profile_id, attempt),),
    )
    tmp_dir.mkdir(parents=True, exist_ok=True)
    config = SQLiteConfigurationStore(tmp_dir / "config.sqlite")
    config.save_project_revision(snapshot.project, None)
    config.save_snapshot(snapshot)
    execution = SQLiteExecutionStore(tmp_dir / "execution.sqlite", config)
    execution.write_run_bundle(ExecutionWriteRequest(write_id=f"write.{attempt}", bundle=bundle))
    store = SQLiteProviderInvocationStore(tmp_dir / "live.sqlite", execution, format_version=2)
    plan = ProviderInvocationPlan(
        request=make_request(profile_id, instructions, attempt=attempt),
        live_actions="PROVIDER_REQUESTED",
    )
    store.register_invocation(plan)
    store.mark_dispatched(plan.key)
    return plan, store


def item_types(log: list[dict[str, Any]]) -> list[str]:
    """Item types seen in item/started and item/completed notifications, in order."""
    found: list[str] = []
    for entry in log:
        if entry.get("kind") == "notification" and entry["method"] in (
            "item/started",
            "item/completed",
        ):
            item = (entry.get("params") or {}).get("item") or {}
            found.append(f"{entry['method']}:{item.get('type')}")
    return found


def completed_items(log: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        ((entry.get("params") or {}).get("item") or {})
        for entry in log
        if entry.get("kind") == "notification" and entry["method"] == "item/completed"
    ]
