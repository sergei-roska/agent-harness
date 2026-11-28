"""Codex app-server provider adapter (M2-01c).

Drives one Codex thread and one turn per Attempt through a private `codex app-server`
process and maps the outcome onto the provider-neutral exchange contracts. Built on the
profile home / method policy (M2-01a) and the stdio client (M2-01b). It reads no
environment, resolves no path itself (the workspace comes from an injected resolver) and
never launches a model turn unless every pre-turn check passed. It runs only inside the
M2-03b boundary: the profile lock, then a systemd user scope (docs/CODEX_SCOPE_LAUNCH.md).
Verified only against the scriptable fake app-server; see docs/CODEX_ADAPTER.md for the
mapping and its limits.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import stat
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, Literal, Protocol, cast

from pydantic import ValidationError

from agent_harness.contracts.configuration import ConfigurationSnapshot
from agent_harness.contracts.execution import ActionIntent, ActionRecord, AttemptRecord
from agent_harness.contracts.providers import (
    CapabilityDeclaration,
    CapabilityEvidence,
    CapabilitySet,
    ProviderError,
    ProviderErrorKind,
    ProviderEvent,
    ProviderEventBatch,
    ProviderExecutionRequest,
    ProviderExecutionResult,
    ProviderObservationEvidence,
    ProviderProgressPayload,
    ProviderTerminalPayload,
    QuotaObservation,
    validate_request_capabilities,
    validate_request_lineage,
)
from agent_harness.core.command_sandbox import CommandSandbox
from agent_harness.core.developer_tools import (
    DeveloperToolPolicy,
    DeveloperTools,
)
from agent_harness.providers.base import (
    ActionAuthorizer,
    ActionJournal,
    ActionPolicyDecision,
    DispatchAmbiguous,
    DispatchNotStarted,
    DispatchSubmit,
    LiveActionDecision,
    LiveDecisionSource,
    PolicyDenialKind,
    ProviderAdapterResult,
)
from agent_harness.providers.codex import method_policy
from agent_harness.providers.codex.client import (
    DECLINE_RESULTS,
    AppServerClient,
    AppServerError,
    CallTimeoutError,
    ClientLimits,
    ExternalAppServerJoinReceipt,
    LaunchSpec,
    PolicyDeniedError,
    TerminationReport,
    external_session_join_receipt_matches,
)
from agent_harness.providers.codex.credential_eligibility import (
    CredentialNotEligibleError,
    confirm_launch_identity,
    reconcile_own_refresh,
    require_eligible_credential,
)
from agent_harness.providers.codex.developer import (
    DeveloperControlSettings,
    selected_developer_policy,
    selected_reviewer_policy,
)
from agent_harness.providers.codex.developer_tools_protocol import (
    DeveloperToolProtocolError,
    developer_tool_definitions,
    validate_developer_tool_arguments,
)
from agent_harness.providers.codex.identity import IDENTITY
from agent_harness.providers.codex.jsonrpc import (
    JsonRpcError,
    JsonRpcNotification,
    JsonRpcRequest,
)
from agent_harness.providers.codex.launch import (
    LaunchBoundaryUnavailableError,
    LeftoverUnitError,
    ProfileBusy,
    ProfileHolder,
    ProfileLock,
    ScopeLaunch,
    ScopeSettings,
    acquire_profile,
    acquire_profile_lock_only,
)
from agent_harness.providers.codex.process_use_launch import (
    new_task_launch_context,
)
from agent_harness.providers.codex.profile_home import (
    CodexConfigLayerError,
    CodexLaunchSpec,
    CodexProfileHomeError,
    CodexProfileHomeInvalidInput,
    prepare_launch,
    validate_config_read_layers,
    verify_auth_file_identity,
)
from agent_harness.providers.codex.quota import observed_cli_version, subscription_guard_safe
from agent_harness.providers.codex.recovery_capsule import (
    RecoveryCapsuleV2,
    capsule_sha256,
    verify_capsule_physical_identities,
)
from agent_harness.roles.developer import DEVELOPER_REVISION, DEVELOPER_ROLE_ID
from agent_harness.roles.reviewer_tester import REVIEWER_TESTER_REVISION, REVIEWER_TESTER_ROLE_ID
from agent_harness.runtime.product_process_use_pump import (
    ProductProcessUseRequestCancelled,
    ProductProcessUseRequestRejected,
)
from agent_harness.runtime.product_process_use_requests import (
    HeldProfileLockIdentity,
    OwnerProcessUsePort,
    ProcessUseLaunchPlacement,
    ProcessUseResolutionRequest,
    ProcessUseTerminalReply,
    TaskProcessUseLaunchRequest,
)
from agent_harness.state.invocations import (
    ProcessUseJournalStore,
    ProviderInvocationKey,
    ProviderInvocationPlan,
    invocation_plan_digest,
)

# Kick-off user text. The task itself travels as thread developerInstructions; the request
# contract has no separate prompt field, so this fixed text only starts the turn.
TURN_PROMPT = (
    "Follow the developer instructions for this thread and complete the task they describe."
)

_APPROVAL_OPERATIONS: Mapping[str, str] = {
    "item/commandExecution/requestApproval": "codex.command_execution.approve",
    "item/fileChange/requestApproval": "codex.file_change.approve",
    "item/permissions/requestApproval": "codex.permissions.approve",
}

# Thread item types that cannot change the workspace or the outside world.
_BENIGN_ITEM_TYPES = frozenset(
    {
        "userMessage",
        "hookPrompt",
        "agentMessage",
        "reasoning",
        "plan",
        "functionCallOutput",
        "contextCompaction",
        "enteredReviewMode",
        "exitedReviewMode",
        "sleep",
        "imageView",
    }
)
_TERMINAL_ITEM_STATUSES = frozenset({"completed", "failed", "declined"})
_MAX_ERROR_CODE_CHARS = 64
_MAX_CHANGE_SUMMARY = 20
# The approval request can overtake the item notification that carries the change set
# (separate tasks); wait this long for it before reporting the set as not observed.
_CHANGE_SET_WAIT_SECONDS = 1.0
# No process was started, so no process remains.
_NOTHING_STARTED = TerminationReport(None, False, False, True)


class CodexNonProviderError(Exception):
    """Base of the failures that are about the Harness-owned boundary, not about the provider.

    Raised by `execute()` instead of a `ProviderExecutionResult`: no provider exchange took
    place, so nothing is recorded as a provider failure or as quota exhaustion. The caller
    treats the profile as not eligible now. Messages are fixed text.
    """

    code = "NON_PROVIDER_FAILURE"

    def __init__(self, message: str, profile_id: str) -> None:
        super().__init__(message)
        self.profile_id = profile_id


class CodexRoleEnforcementUnavailableError(CodexNonProviderError):
    """A reserved product Role cannot execute until its action policy is enforced."""

    code = "ROLE_ENFORCEMENT_UNAVAILABLE"

    def __init__(self, role_id: str, role_revision: int, profile_id: str) -> None:
        super().__init__("role execution is unavailable", profile_id)
        self.role_id = role_id
        self.role_revision = role_revision
        self.contained = True
        self.process_started = False


class CodexProfileBusyError(CodexNonProviderError):
    """Another execution holds the profile lock; no process was started, no config written."""

    code = "PROFILE_BUSY"

    def __init__(self, profile_id: str, holder: ProfileHolder) -> None:
        super().__init__("profile is busy", profile_id)
        self.holder = holder


class CodexLaunchBoundaryError(CodexNonProviderError):
    """The owned process boundary (systemd user scope) could not be created or queried.

    `contained` is False when a started launcher could not be proven gone; the next
    acquisition of the profile then has to clear it.
    """

    code = "LAUNCH_BOUNDARY_UNAVAILABLE"

    def __init__(self, profile_id: str, *, contained: bool = True) -> None:
        super().__init__("the process boundary is unavailable", profile_id)
        self.contained = contained


class CodexCredentialNotEligibleError(CodexNonProviderError):
    """The profile's credential is not ELIGIBLE with its pinned auth-file identity.

    Raised before any process start, so nothing is a provider or quota failure. `reason` is a
    fixed code; no path, identity, account data or credential bytes are ever included.
    """

    code = "CREDENTIAL_NOT_ELIGIBLE"

    def __init__(self, profile_id: str, reason: str) -> None:
        super().__init__("Codex credential is not eligible", profile_id)
        self.reason = reason
        self.contained = True
        self.process_started = False


class CodexLeftoverUnitError(CodexNonProviderError):
    """A leftover scope unit of the profile could not be proven empty; the lock was released."""

    code = "LEFTOVER_UNIT_NOT_EMPTY"

    def __init__(self, profile_id: str, units: tuple[str, ...]) -> None:
        super().__init__("a leftover scope unit could not be proven empty", profile_id)
        self.units = units


class CodexSubscriptionGuardError(CodexNonProviderError):
    """A fresh quota snapshot did not prove safe subscription-only admission."""

    code = "SUBSCRIPTION_GUARD_BLOCKED"

    def __init__(self, profile_id: str) -> None:
        super().__init__("Codex profile is not eligible under the subscription guard", profile_id)
        self.contained = False


@dataclass(frozen=True)
class CodexAdapterSettings:
    """Immutable adapter inputs. Nothing is read from the environment."""

    codex_binary: Path
    profiles_root: Path
    path: str
    workspace_resolver: Callable[[str], Path]
    # Required: the adapter never runs unscoped. Every execution takes the profile lock and
    # runs the app-server in a systemd user scope (docs/CODEX_SCOPE_LAUNCH.md).
    scope: ScopeSettings
    client_limits: ClientLimits = field(default_factory=ClientLimits)
    interrupt_grace_seconds: float = 10.0
    approval_timeout_seconds: float = 60.0
    max_progress_events: int = 64
    max_progress_text_bytes: int = 4096
    max_action_argument_bytes: int = 32768
    developer_control: DeveloperControlSettings | None = None
    process_use_capsule: RecoveryCapsuleV2 | None = None
    process_use_journal: ProcessUseJournalStore | None = None
    owner_process_use_port: OwnerProcessUsePort | None = None
    # Catalog account hash of the profile; None means no hash is recorded (no check).
    expected_account_id_sha256: str | None = None
    max_final_message_bytes: int = 65536

    def __post_init__(self) -> None:
        if not isinstance(self.codex_binary, Path) or not isinstance(self.profiles_root, Path):
            raise ValueError("codex_binary and profiles_root must be Path values")
        if not isinstance(self.path, str) or not self.path:
            raise ValueError("path must be a non-empty string")
        if not callable(self.workspace_resolver):
            raise ValueError("workspace_resolver must be callable")
        if not isinstance(self.scope, ScopeSettings):
            raise ValueError("scope must be ScopeSettings: the adapter refuses to run unscoped")
        if self.developer_control is not None and not isinstance(
            self.developer_control, DeveloperControlSettings
        ):
            raise ValueError("developer_control must be DeveloperControlSettings")
        if (self.process_use_capsule is None) != (self.process_use_journal is None):
            raise ValueError("process-use capsule and journal must be configured together")
        if self.owner_process_use_port is not None:
            capsule = self.process_use_capsule
            if (
                capsule is None
                or self.process_use_journal is None
                or type(capsule) is not RecoveryCapsuleV2
                or capsule.provider_runtime_digest is None
            ):
                raise ValueError("owner-mediated Codex launch requires complete pinned settings")
        if self.interrupt_grace_seconds <= 0 or self.approval_timeout_seconds <= 0:
            raise ValueError("grace and approval timeouts must be positive")
        if self.max_progress_events < 2 or self.max_progress_text_bytes < 16:
            raise ValueError("progress bounds are too small")
        if (
            type(self.max_final_message_bytes) is not int
            or not self.max_progress_text_bytes <= self.max_final_message_bytes <= 1048576
        ):
            raise ValueError("max_final_message_bytes is outside the allowed bounds")
        if self.max_action_argument_bytes < 256:
            raise ValueError("max_action_argument_bytes is too small")


@dataclass
class _Outcome:
    """Draft terminal state before process termination is known."""

    outcome: Literal["SUCCEEDED", "FAILED", "CANCELLED", "UNKNOWN"]
    kind: ProviderErrorKind | None = None
    message: str | None = None
    native_code: str | None = None
    effects: Literal["NONE", "COMPLETE", "PARTIAL", "UNKNOWN"] = "NONE"
    quota_signal: bool = False
    # True when the turn was left unresolved and ended only by tearing the process down.
    forced: bool = False

    def __post_init__(self) -> None:
        # An unknown outcome can never claim known effects (the contract rejects it).
        if self.outcome == "UNKNOWN":
            self.effects = "UNKNOWN"


class _Stopped(Exception):
    """The stop event (timeout or cancellation) fired while waiting."""


class _Refused(Exception):
    """A deterministic pre-turn refusal."""

    def __init__(self, outcome: _Outcome) -> None:
        super().__init__(outcome.message)
        self.outcome = outcome


class ProviderSessionJournal(Protocol):
    async def bind_provider_session(self, provider_session_ref: str) -> str: ...


@dataclass
class _ActionEntry:
    intent: ActionIntent
    method: str
    created_at: datetime
    state: Literal["approved", "denied", "cancelled"]
    denial: PolicyDenialKind | None = None
    item_id: str | None = None
    approved_at: datetime | None = None


class _Session:
    """Mutable state of one execute() call."""

    def __init__(
        self,
        request: ProviderExecutionRequest,
        *,
        developer_policy: DeveloperToolPolicy | None = None,
        read_only: bool = False,
        session_binding_journal: ProviderSessionJournal | None = None,
    ) -> None:
        self.request = request
        self.developer_policy = developer_policy
        self.read_only = read_only
        self.session_binding_journal = session_binding_journal
        self.developer_tools: DeveloperTools | None = None
        self.developer_bindings: Any = None
        self.developer_actions: list[ActionRecord] = []
        self.developer_ambiguous = False
        self.action_order: list[str] = []
        self.mediated_request_lock = asyncio.Lock()
        self.stop = asyncio.Event()
        self.stop_reason: Literal["TIMEOUT", "CANCELLATION"] | None = None
        self.client: AppServerClient[Any] | None = None
        self.lock: ProfileLock | None = None
        self.unit_full: str | None = None
        self.thread_id: str | None = None
        self.turn_id: str | None = None
        self.turn_start_sent = False
        self.interrupt_sent = False
        self.started_at: datetime | None = None
        self.turn: Mapping[str, Any] | None = None
        self.cli_version: str | None = None
        self.messages: list[tuple[datetime, str]] = []
        self.latest_dropped_message: tuple[datetime, str] | None = None
        # Keep the latest agent message pending until another progress message arrives.
        self.final_agent_message: tuple[datetime, str] | None = None
        self.items: dict[str, str] = {}
        self.file_changes: dict[str, tuple[int, list[dict[str, str]]]] = {}
        self.changes_seen = asyncio.Event()
        self.item_times: dict[str, datetime] = {}
        self.actions: list[_ActionEntry] = []
        self.seen_server_ids: set[str] = set()
        self.error_info: Any = None
        self.rate_limit_reached = False
        self.bucket_rate_limit_reached = False
        self.account: Mapping[str, Any] | None = None
        self.guard_stop = False
        self.guard_confirmation_done = False
        self.guard_confirmation: Literal["SAFE", "UNSAFE", "UNAVAILABLE"] | None = None
        self.journal: ActionJournal | None = None
        self.dispatch_handoff: DispatchSubmit | None = None
        self.last_time = datetime.now(UTC)
        self.owner_port: OwnerProcessUsePort | None = None
        self.owner_task: asyncio.Task[Any] | None = None
        self.owner_launch_entered = False
        self.owner_launch_refused = False
        self.owner_launch_call_active = False
        self.owner_stop_cancel_issued = False
        self.owner_placement: ProcessUseLaunchPlacement | None = None
        self.owner_resolved = False
        # Set once the credential gate passed; consumed by the own-refresh check at cleanup.
        self.credential_gated = False
        self.refresh_profiles_root = Path()
        self.refresh_expected_hash: str | None = None
        self.observed_account_hash: str | None = None

    def now(self) -> datetime:
        """Wall clock clamped to be nondecreasing within this session."""
        current = datetime.now(UTC)
        if current < self.last_time:
            current = self.last_time
        self.last_time = current
        return current


def _as_dict(value: object) -> dict[str, Any] | None:
    return value if isinstance(value, dict) else None


def _truncate(text: str, max_bytes: int) -> str:
    data = text.encode("utf-8")
    if len(data) <= max_bytes:
        return text
    return data[:max_bytes].decode("utf-8", errors="ignore")


def _tool_call_result(success: bool, text: str) -> dict[str, Any]:
    return {
        "contentItems": [{"type": "inputText", "text": _truncate(text, 65536)}],
        "success": success,
    }


def _safe_code(value: object) -> str | None:
    if isinstance(value, str) and value.isascii() and value.isalnum():
        return value[:_MAX_ERROR_CODE_CHARS]
    return None


class CodexAppServerAdapter:
    """ProviderAdapter for `codex app-server` (one private process per execute call)."""

    identity = IDENTITY

    def __init__(self, settings: CodexAdapterSettings) -> None:
        self._settings = settings
        observed = datetime.now(UTC)
        evidence = CapabilityEvidence(
            source="DOCUMENTATION",
            reference=(
                "docs/CODEX_ADAPTER.md: offline verification uses the fake app-server; "
                "owner-authorized live Product Tasks and a direct turn are recorded in "
                "docs/MASTER_PLAN.md sections 371-377 and 389; recovery observations are in "
                "sections 393 and 396. These do not establish isolation, billing enforcement, "
                "or process containment"
            ),
            observed_at=observed,
        )
        self._capabilities = CapabilitySet(
            provider=IDENTITY,
            capabilities=(
                CapabilityDeclaration(
                    capability_id="execution.codex_app_server_turn",
                    status="SUPPORTED",
                    evidence=evidence,
                ),
                CapabilityDeclaration(
                    capability_id="actions.approval_routing",
                    status="SUPPORTED",
                    evidence=evidence,
                ),
                CapabilityDeclaration(
                    capability_id="execution.cancellation",
                    status="SUPPORTED",
                    evidence=evidence,
                ),
                CapabilityDeclaration(capability_id="session.resume", status="UNSUPPORTED"),
                CapabilityDeclaration(capability_id="isolation.native_config", status="UNKNOWN"),
                CapabilityDeclaration(
                    capability_id="execution.process_containment", status="UNKNOWN"
                ),
                CapabilityDeclaration(capability_id="billing.metered_controls", status="UNKNOWN"),
                CapabilityDeclaration(
                    capability_id="actions.external_write_control", status="UNKNOWN"
                ),
            ),
        )

    @property
    def capabilities(self) -> CapabilitySet:
        return self._capabilities

    # ---- public entry point -------------------------------------------------------------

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
        session_binding_journal: ProviderSessionJournal | None = None,
        dispatch_handoff: DispatchSubmit | None = None,
    ) -> ProviderAdapterResult:
        """Run one Codex turn. Caller task cancellation is propagated after teardown."""
        now = datetime.now(UTC)
        try:
            validate_request_lineage(request, snapshot, attempt)
        except (ValueError, TypeError) as error:
            return self._refusal(request, "INVALID_REQUEST", str(error), now)
        selected_profile = next(
            (item for item in snapshot.profiles if item.profile_id == request.profile_id), None
        )
        if selected_profile is None or selected_profile.credential_ref is not None:
            return self._refusal(
                request,
                "UNSUPPORTED_CAPABILITY",
                "Codex credential references are unsupported",
                now,
            )
        selected_agent = next(item for item in snapshot.agents if item.agent_id == request.agent_id)
        developer_policy: DeveloperToolPolicy | None = None
        read_only = selected_agent.role_id == REVIEWER_TESTER_ROLE_ID
        if read_only or selected_agent.role_id == DEVELOPER_ROLE_ID:
            control = self._settings.developer_control
            select_policy = selected_reviewer_policy if read_only else selected_developer_policy
            if control is not None:
                developer_policy = select_policy(
                    control, snapshot, selected_agent, selected_profile
                )
            if (
                developer_policy is None
                or action_journal is None
                or not callable(getattr(action_journal, "get_live_actions", None))
            ):
                raise CodexRoleEnforcementUnavailableError(
                    selected_agent.role_id,
                    selected_agent.role_revision,
                    request.profile_id,
                )
        elif self._settings.developer_control is not None:
            # A mediated (live) composition runs no Role on the generic workspace-write path.
            raise CodexRoleEnforcementUnavailableError(
                selected_agent.role_id,
                selected_agent.role_revision,
                request.profile_id,
            )
        if request.provider != IDENTITY:
            return self._refusal(
                request,
                "INVALID_REQUEST",
                "request does not identify provider.codex / adapter.codex-app-server",
                now,
            )
        try:
            validate_request_capabilities(request, self._capabilities)
        except ValueError as error:
            return self._refusal(request, "UNSUPPORTED_CAPABILITY", str(error), now)
        if actions:
            return self._refusal(
                request,
                "INVALID_REQUEST",
                "pre-planned actions are not supported; approvals are routed live",
                now,
            )
        if not request.instructions.strip():
            return self._refusal(request, "INVALID_REQUEST", "instructions must not be blank", now)
        if cancellation is not None and cancellation.is_set():
            return self._refusal(
                request, "CANCELLATION", "cancelled before execution start", now, cancelled=True
            )
        try:
            workspace = self._resolve_workspace(request.workspace_ref)
        except _Refused as refused:
            return self._finish(_Session(request), refused.outcome, _NOTHING_STARTED)
        return await self._run(
            request,
            workspace,
            cancellation,
            authorizer,
            action_journal,
            session_binding_journal,
            dispatch_handoff,
            snapshot=snapshot,
            developer_policy=developer_policy,
            read_only=read_only,
        )

    # ---- orchestration ------------------------------------------------------------------

    async def _run(
        self,
        request: ProviderExecutionRequest,
        workspace: Path,
        cancellation: asyncio.Event | None,
        authorizer: ActionAuthorizer | None,
        action_journal: ActionJournal | None,
        session_binding_journal: ProviderSessionJournal | None,
        dispatch_handoff: DispatchSubmit | None,
        *,
        snapshot: ConfigurationSnapshot,
        developer_policy: DeveloperToolPolicy | None,
        read_only: bool,
    ) -> ProviderAdapterResult:
        session = _Session(
            request,
            developer_policy=developer_policy,
            read_only=read_only,
            session_binding_journal=session_binding_journal,
        )
        session.owner_port = self._settings.owner_process_use_port
        session.owner_task = asyncio.current_task() if session.owner_port is not None else None
        session.journal = action_journal
        session.dispatch_handoff = dispatch_handoff
        if developer_policy is not None:
            self._prepare_developer_tools(
                session, snapshot, developer_policy, workspace, action_journal
            )
        loop = asyncio.get_running_loop()
        deadline = loop.time() + request.timeout_seconds
        watcher = asyncio.ensure_future(self._watch(session, cancellation, deadline))
        resolution: Literal["FINISH", "ABORT"] = "ABORT"
        try:
            try:
                outcome = await self._drive(session, workspace, authorizer)
                resolution = self._owner_resolution(session, outcome)
            finally:
                cleanup = self._cleanup(session, watcher, resolution)
                if session.owner_port is None:
                    await self._shielded(cleanup)
                else:
                    await cleanup
        except CodexSubscriptionGuardError as error:
            termination = (
                session.client.termination if session.client is not None else _NOTHING_STARTED
            )
            error.contained = self._scope_empty(session, termination)
            raise
        termination = session.client.termination if session.client is not None else _NOTHING_STARTED
        return self._finish(session, outcome, termination)

    @staticmethod
    def _owner_resolution(session: _Session, outcome: _Outcome) -> Literal["FINISH", "ABORT"]:
        if (
            session.stop_reason is not None
            or session.developer_ambiguous
            or outcome.outcome == "UNKNOWN"
            or outcome.forced
        ):
            return "ABORT"
        return "FINISH"

    @staticmethod
    async def _request_owner_launch(
        session: _Session,
        request: TaskProcessUseLaunchRequest,
        lock: ProfileLock,
    ) -> ProcessUseLaunchPlacement:
        port = session.owner_port
        if port is None:
            raise CodexLaunchBoundaryError(session.request.profile_id, contained=False)
        if session.stop.is_set():
            raise _Stopped
        session.owner_launch_entered = True
        session.owner_launch_call_active = True
        try:
            placement = await port.request_launch(request, lock_source=lock)
        except ProductProcessUseRequestRejected:
            session.owner_launch_refused = True
            raise
        except ProductProcessUseRequestCancelled:
            session.owner_launch_refused = True
            raise
        except asyncio.CancelledError:
            if not session.owner_stop_cancel_issued:
                raise
            session.owner_stop_cancel_issued = False
            current = asyncio.current_task()
            remaining_cancellations = current.uncancel() if current is not None else 0
            if remaining_cancellations:
                raise
            raise _Stopped from None
        finally:
            session.owner_launch_call_active = False
        if type(placement) is not ProcessUseLaunchPlacement:
            raise CodexLaunchBoundaryError(session.request.profile_id, contained=False)
        session.owner_placement = placement
        if session.stop.is_set():
            if session.owner_stop_cancel_issued:
                session.owner_stop_cancel_issued = False
                current = asyncio.current_task()
                remaining_cancellations = current.uncancel() if current is not None else 0
                if remaining_cancellations:
                    raise asyncio.CancelledError
            raise _Stopped
        return placement

    @staticmethod
    async def _cleanup(
        session: _Session,
        watcher: asyncio.Future[None],
        resolution: Literal["FINISH", "ABORT"],
    ) -> None:
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)
        child_gone = False
        try:
            if session.client is not None:
                close_result = await session.client.close()
                child_gone = getattr(close_result, "group_gone", False) is True
                placement = session.owner_placement
                port = session.owner_port
                if placement is not None and port is not None:
                    if type(close_result) is not ExternalAppServerJoinReceipt or (
                        not external_session_join_receipt_matches(placement.streams, close_result)
                    ):
                        raise CodexLaunchBoundaryError(session.request.profile_id, contained=False)
                    resolution_request = ProcessUseResolutionRequest(
                        request_id=placement.request_id,
                        result_id=placement.result_id,
                        resolution=resolution,
                    )
                    reply = await port.request_resolution(
                        resolution_request, session_join=close_result
                    )
                    if (
                        type(reply) is not ProcessUseTerminalReply
                        or reply.request_id != resolution_request.request_id
                        or reply.result_id != resolution_request.result_id
                        or reply.resolution != "RESOLVED"
                    ):
                        raise CodexLaunchBoundaryError(session.request.profile_id, contained=False)
                    session.owner_resolved = True
                    child_gone = True
        finally:
            try:
                if session.developer_tools is not None:
                    await session.developer_tools.close()
            finally:
                try:
                    if session.developer_bindings is not None:
                        session.developer_bindings.close()
                finally:
                    # An entered owner launch without a matching RESOLVED reply is ambiguous.
                    # Keep the profile lock held until parent cleanup resolves that placement.
                    if session.lock is not None and (
                        session.owner_port is None
                        or session.owner_launch_refused
                        or not session.owner_launch_entered
                        or session.owner_resolved
                    ):
                        if child_gone and session.credential_gated:
                            # The child has exited and the lock is still held: accept a token
                            # refresh it made (see CODEX_SECRET_PROVISIONING_PROTOCOL.md).
                            reconcile_own_refresh(
                                session.refresh_profiles_root,
                                session.request.profile_id,
                                session.lock,
                                observed_account_hash=session.observed_account_hash,
                                expected_account_hash=session.refresh_expected_hash,
                            )
                        session.lock.release()

    def _prepare_developer_tools(
        self,
        session: _Session,
        snapshot: ConfigurationSnapshot,
        policy: DeveloperToolPolicy,
        workspace: Path,
        action_journal: ActionJournal | None,
    ) -> None:
        control = self._settings.developer_control
        role_id, revision = (
            (REVIEWER_TESTER_ROLE_ID, REVIEWER_TESTER_REVISION)
            if session.read_only
            else (DEVELOPER_ROLE_ID, DEVELOPER_REVISION)
        )
        if control is None or action_journal is None:
            raise CodexRoleEnforcementUnavailableError(
                role_id, revision, session.request.profile_id
            )
        bindings = None
        try:
            bindings = control.open_bindings()
            command_runner = CommandSandbox(policy.commands) if policy.commands else None
            session.developer_tools = DeveloperTools(
                session.request,
                snapshot,
                workspace,
                policy,
                bindings,
                control.catalog,
                control.grant_reader,
                cast(Any, action_journal),
                session.now,
                session.stop,
                command_runner=cast(Any, command_runner),
                read_only=session.read_only,
            )
            session.developer_bindings = bindings
        except Exception:
            if bindings is not None:
                with contextlib.suppress(Exception):
                    bindings.close()
            raise CodexRoleEnforcementUnavailableError(
                role_id, revision, session.request.profile_id
            ) from None

    @staticmethod
    async def _shielded(cleanup: Awaitable[None]) -> None:
        """Run cleanup to completion even if the caller is cancelled again meanwhile."""
        task = asyncio.ensure_future(cleanup)
        cancelled = False
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                cancelled = True
            except Exception:
                break
        if cancelled:
            raise asyncio.CancelledError
        task.result()

    @staticmethod
    async def _watch(
        session: _Session, cancellation: asyncio.Event | None, deadline: float
    ) -> None:
        loop = asyncio.get_running_loop()
        remaining = max(0.0, deadline - loop.time())
        if cancellation is None:
            await asyncio.sleep(remaining)
            if not session.stop.is_set():
                session.stop_reason = "TIMEOUT"
        else:
            waiter = asyncio.ensure_future(cancellation.wait())
            try:
                await asyncio.wait({waiter}, timeout=remaining)
            finally:
                waiter.cancel()
                await asyncio.gather(waiter, return_exceptions=True)
            if not session.stop.is_set():
                session.stop_reason = "CANCELLATION" if cancellation.is_set() else "TIMEOUT"
        session.stop.set()
        if session.owner_launch_call_active and session.owner_task is not None:
            session.owner_stop_cancel_issued = True
            session.owner_task.cancel()

    async def _drive(
        self,
        session: _Session,
        workspace: Path,
        authorizer: ActionAuthorizer | None,
    ) -> _Outcome:
        try:
            return await self._drive_inner(session, workspace, authorizer)
        except _Refused as refused:
            return refused.outcome
        except _Stopped:
            return self._stop_outcome(session)
        except (DispatchAmbiguous, DispatchNotStarted):
            raise
        except CodexNonProviderError:
            raise
        except LaunchBoundaryUnavailableError as error:
            # Includes the client's LaunchBoundaryError, which is also an AppServerError and
            # must never reach the provider-failure mapping below.
            raise CodexLaunchBoundaryError(
                session.request.profile_id, contained=error.contained
            ) from None
        except LeftoverUnitError as error:
            raise CodexLeftoverUnitError(session.request.profile_id, error.units) from None
        except PolicyDeniedError as error:
            if error.method == "turn/start":
                session.turn_start_sent = False
            return self._fail(
                session,
                "the Harness method policy refused an adapter message",
                "codex.method_policy_denied",
            )
        except JsonRpcError as error:
            if session.turn_id is None:
                session.turn_start_sent = False
            return self._fail(
                session,
                "the provider answered a request with an error",
                f"jsonrpc{error.code}".replace("-", "n"),
            )
        except AppServerError as error:
            return self._fail(
                session,
                f"app-server exchange failed ({type(error).__name__})",
                "codex.app_server_failure",
            )
        except Exception as error:
            return self._fail(
                session,
                f"adapter exchange failed ({type(error).__name__})",
                "codex.adapter_failure",
            )

    def _fail(self, session: _Session, message: str, native_code: str) -> _Outcome:
        """Failure mapping: before turn/start FAILED/NONE, after it UNKNOWN."""
        if session.turn_start_sent:
            return _Outcome(
                "UNKNOWN",
                "UNKNOWN_OUTCOME",
                f"{message}; the turn state is unresolved",
                native_code,
                "UNKNOWN",
            )
        return _Outcome("FAILED", "PROVIDER_FAILURE", message, native_code, "NONE")

    def _stop_outcome(self, session: _Session) -> _Outcome:
        timeout = session.stop_reason != "CANCELLATION"
        kind: ProviderErrorKind = "TIMEOUT" if timeout else "CANCELLATION"
        text = "request timeout elapsed" if timeout else "cancellation was requested"
        if session.turn_start_sent:
            return _Outcome(
                "UNKNOWN",
                kind,
                f"{text} while the turn start was unresolved",
                None,
                "UNKNOWN",
                forced=True,
            )
        outcome: Literal["FAILED", "CANCELLED"] = "FAILED" if timeout else "CANCELLED"
        return _Outcome(outcome, kind, f"{text} before the turn started", None, "NONE")

    def _resolve_workspace(self, workspace_ref: str) -> Path:
        try:
            resolved = self._settings.workspace_resolver(workspace_ref)
        except Exception:
            resolved = None
        if (
            not isinstance(resolved, Path)
            or not resolved.is_absolute()
            or ".." in resolved.parts
            or "\x00" in str(resolved)
            or not resolved.is_dir()
        ):
            raise _Refused(
                _Outcome(
                    "FAILED",
                    "INVALID_REQUEST",
                    "workspace reference did not resolve to an absolute directory",
                    "codex.workspace_unresolved",
                )
            )
        return resolved

    # ---- the exchange -------------------------------------------------------------------

    async def _drive_inner(
        self,
        session: _Session,
        workspace: Path,
        authorizer: ActionAuthorizer | None,
    ) -> _Outcome:
        request = session.request
        settings = self._settings
        check_outgoing = (
            partial(method_policy.check_outgoing_developer_mediated, read_only=session.read_only)
            if session.developer_policy is not None
            else method_policy.check_outgoing
        )
        # The profile lock comes first; config regeneration and every launch run under it.
        lock = await self._acquire_profile(session)
        # Credential eligibility gate: ELIGIBLE with an unchanged auth file, before any launch
        # specification exists and therefore before any process can start.
        try:
            grant = require_eligible_credential(
                settings.profiles_root, request.profile_id, operation="TASK"
            )
        except CredentialNotEligibleError as refusal:
            raise CodexCredentialNotEligibleError(request.profile_id, refusal.code) from None
        except (CodexProfileHomeError, OSError) as error:
            raise self._profile_refusal(error) from None
        session.credential_gated = True
        session.refresh_profiles_root = settings.profiles_root
        session.refresh_expected_hash = settings.expected_account_id_sha256
        try:
            launch = prepare_launch(
                settings.profiles_root,
                request.profile_id,
                settings.codex_binary,
                path=settings.path,
                developer_mediated=session.developer_policy is not None,
            )
        except (CodexProfileHomeError, OSError) as error:
            raise self._profile_refusal(error) from None
        try:
            confirm_launch_identity(grant, launch.auth_file_identity)
        except CredentialNotEligibleError as refusal:
            raise CodexCredentialNotEligibleError(request.profile_id, refusal.code) from None
        if session.owner_port is not None:
            capsule = settings.process_use_capsule
            if capsule is None or capsule.provider_runtime_digest is None:
                raise CodexLaunchBoundaryError(request.profile_id, contained=False)
            profile_identity = next(
                (item for item in capsule.profiles if item.profile_id == request.profile_id), None
            )
            codex_identity = next(
                (item for item in capsule.executables if item.name == "codex"), None
            )
            if (
                profile_identity is None
                or codex_identity is None
                or (request.scope.project_id, request.profile_id) not in capsule.project_profiles
                or str(settings.codex_binary) != codex_identity.identity.physical.path
                or str(settings.profiles_root) != capsule.profiles_root.path
                or settings.scope.systemd_run != Path(capsule.scope.systemd_run)
                or settings.scope.systemctl != Path(capsule.scope.systemctl)
                or settings.scope.env_binary != Path(capsule.scope.env_binary)
                or settings.scope.launcher_path != capsule.scope.launcher_path
                or settings.scope.runtime_dir != Path(capsule.scope.runtime_dir)
                or settings.scope.cgroup_root != Path(capsule.scope.cgroup_root)
                or settings.scope.command_timeout != capsule.scope.command_timeout
                or settings.scope.stop_timeout != capsule.scope.stop_timeout
                or settings.scope.kill_wait != capsule.scope.kill_wait
                or settings.scope.join_timeout != capsule.scope.join_timeout
                or settings.scope.poll_interval != capsule.scope.poll_interval
                or settings.client_limits != ClientLimits(**capsule.client.model_dump())
            ):
                raise CodexLaunchBoundaryError(request.profile_id, contained=False)
            try:
                verify_capsule_physical_identities(capsule)
                lock_stat = os.fstat(lock.fd)
                identity = HeldProfileLockIdentity(
                    profile_id=lock.profile_id,
                    device=lock_stat.st_dev,
                    inode=lock_stat.st_ino,
                    uid=lock_stat.st_uid,
                    file_type=stat.S_IFMT(lock_stat.st_mode),
                    mode=stat.S_IMODE(lock_stat.st_mode),
                    link_count=lock_stat.st_nlink,
                )
                if (
                    identity.device != profile_identity.lock.device
                    or identity.inode != profile_identity.lock.inode
                    or identity.uid != profile_identity.lock.owner_uid
                    or identity.file_type != stat.S_IFREG
                    or identity.mode != profile_identity.lock.mode
                    or identity.link_count != 1
                ):
                    raise CodexLaunchBoundaryError(request.profile_id, contained=False)
                plan = ProviderInvocationPlan(
                    request=request,
                    actions=(),
                    live_actions="PROVIDER_REQUESTED",
                )
                launch_request = TaskProcessUseLaunchRequest(
                    request_id=f"owner.request.{uuid.uuid4().hex}",
                    runtime_id=capsule.runtime_id,
                    generation_id=str(capsule.candidate_generation),
                    capsule_digest=capsule_sha256(capsule),
                    provider_id=IDENTITY.provider_id,
                    profile_id=request.profile_id,
                    settings_digest=capsule.provider_runtime_digest,
                    argv=launch.argv,
                    environment=launch.env,
                    cwd=str(launch.layout.home),
                    profile_lock=identity,
                    invocation_key=ProviderInvocationKey(
                        scope=request.scope,
                        attempt_id=request.attempt_id,
                        request_id=request.request_id,
                    ),
                    attempt_id=session.request.attempt_id,
                    plan_digest=invocation_plan_digest(plan),
                )
                try:
                    verify_auth_file_identity(launch.layout, launch.auth_file_identity)
                except (CodexProfileHomeError, OSError) as error:
                    raise self._profile_refusal(error) from None
                placement = await self._request_owner_launch(session, launch_request, lock)
            except _Refused:
                raise
            except CodexLaunchBoundaryError:
                raise
            except _Stopped:
                raise
            except asyncio.CancelledError:
                raise
            except Exception:
                raise CodexLaunchBoundaryError(
                    request.profile_id, contained=session.owner_launch_refused
                ) from None
            client: AppServerClient[Any] = AppServerClient.from_streams(
                placement.streams,
                check_outgoing=check_outgoing,
                server_request_handler=self._make_handler(session, authorizer),
                limits=settings.client_limits,
                experimental_api=session.developer_policy is not None,
            )
            session.client = client
            if placement.request_id != launch_request.request_id:
                raise CodexLaunchBoundaryError(request.profile_id, contained=False)
        else:
            try:
                if (
                    settings.process_use_capsule is not None
                    and settings.process_use_journal is not None
                ):
                    process_use_context = new_task_launch_context(
                        settings.process_use_capsule,
                        settings.process_use_journal,
                        ProviderInvocationKey(
                            scope=request.scope,
                            attempt_id=request.attempt_id,
                            request_id=request.request_id,
                        ),
                        request.profile_id,
                    )
                    scope = ScopeLaunch(
                        settings.scope,
                        lock,
                        process_use_context.identity.launch_token,
                        process_use_context,
                    )
                else:
                    scope = ScopeLaunch(settings.scope, lock, request.attempt_id)
            except ValueError:
                raise _Refused(
                    _Outcome(
                        "FAILED",
                        "INVALID_REQUEST",
                        "profile or Attempt id cannot name a scope unit",
                        "codex.scope_unit_invalid",
                    )
                ) from None
            session.unit_full = scope.unit_full
            try:
                verify_auth_file_identity(launch.layout, launch.auth_file_identity)
            except (CodexProfileHomeError, OSError) as error:
                raise self._profile_refusal(error) from None
            client = AppServerClient(
                self._launch_spec(launch, scope),
                check_outgoing=check_outgoing,
                server_request_handler=self._make_handler(session, authorizer),
                limits=settings.client_limits,
                experimental_api=session.developer_policy is not None,
            )
            session.client = client
        initialized = await self._race(session, client.start())
        # Version token only, for audit. _finish copies it onto the result. Never a gate.
        session.cli_version = observed_cli_version(initialized)
        account = await self._check_account(session, client)
        session.account = account
        await self._check_config(session, client, launch, workspace)
        rate_limits = await self._call(
            session,
            client,
            "account/rateLimits/read",
            {"supportsLunaReserve": False, "excludeResetCreditDetails": True},
        )
        if not subscription_guard_safe(account, rate_limits):
            raise CodexSubscriptionGuardError(request.profile_id)
        self._check_account_hash(session, rate_limits)
        await self._start_thread(session, client, workspace)
        await self._start_turn(session, client)
        await self._turn_loop(session, client)
        return self._turn_outcome(session)

    @staticmethod
    def _profile_refusal(error: Exception) -> _Refused:
        if isinstance(error, CodexProfileHomeInvalidInput):
            return _Refused(
                _Outcome(
                    "FAILED",
                    "INVALID_REQUEST",
                    "profile or Codex binary input was refused",
                    "codex.profile_input_refused",
                )
            )
        return _Refused(
            _Outcome(
                "FAILED",
                "PROVIDER_FAILURE",
                f"profile home preparation failed ({type(error).__name__})",
                "codex.profile_home_failed",
            )
        )

    async def _acquire_profile(self, session: _Session) -> ProfileLock:
        """Take the profile lock; journaled launches inventory units without stopping them.

        The lock is recorded on the session the moment it exists, so cleanup releases it even
        if the stop event fires while legacy leftover cleanup is running.
        """
        settings = self._settings
        profile_id = session.request.profile_id

        async def acquire() -> ProfileLock | ProfileBusy:
            if (
                settings.process_use_capsule is not None
                and settings.process_use_journal is not None
            ):
                acquired = acquire_profile_lock_only(settings.profiles_root, profile_id)
            else:
                acquired = await acquire_profile(settings.scope, settings.profiles_root, profile_id)
            if isinstance(acquired, ProfileLock):
                session.lock = acquired  # no await between the lock and its record
            return acquired

        try:
            acquired: ProfileLock | ProfileBusy = await self._race(session, acquire())
        except (CodexProfileHomeError, OSError) as error:
            raise self._profile_refusal(error) from None
        if isinstance(acquired, ProfileBusy):
            raise CodexProfileBusyError(acquired.profile_id, acquired.holder)
        return acquired

    @staticmethod
    def _launch_spec(launch: CodexLaunchSpec, scope: ScopeLaunch) -> LaunchSpec:
        return LaunchSpec(
            argv=launch.argv, env=launch.env, cwd=str(launch.layout.home), scope=scope
        )

    async def _call(
        self,
        session: _Session,
        client: AppServerClient[TerminationReport],
        method: str,
        params: Any,
    ) -> Any:
        return await self._race(session, client.call(method, params))

    async def _race(self, session: _Session, awaitable: Awaitable[Any]) -> Any:
        """Await a coroutine unless the stop event fires first (then raise _Stopped)."""
        task = asyncio.ensure_future(awaitable)
        stop = asyncio.ensure_future(session.stop.wait())
        try:
            await asyncio.wait({task, stop}, return_when=asyncio.FIRST_COMPLETED)
            if task.done():
                return task.result()
            raise _Stopped
        finally:
            for pending in (task, stop):
                if not pending.done():
                    pending.cancel()
            await asyncio.gather(task, stop, return_exceptions=True)

    async def _check_account(
        self, session: _Session, client: AppServerClient[TerminationReport]
    ) -> Mapping[str, Any]:
        result = await self._call(session, client, "account/read", {"refreshToken": False})
        body = _as_dict(result)
        if body is None:
            raise _Refused(
                _Outcome(
                    "FAILED",
                    "PROVIDER_FAILURE",
                    "account/read returned a malformed result",
                    "codex.account_malformed",
                )
            )
        account = body.get("account")
        if account is None:
            raise _Refused(
                _Outcome(
                    "FAILED",
                    "AUTHENTICATION",
                    "no authenticated Codex account is available",
                    "codex.account_missing",
                )
            )
        account_data = _as_dict(account)
        kind = account_data.get("type") if account_data is not None else None
        if kind == "chatgpt":
            assert account_data is not None
            return account_data
        label = _safe_code(kind) or "unrecognized"
        raise _Refused(
            _Outcome(
                "FAILED",
                "INVALID_REQUEST",
                "the Codex account kind is not a subscription ChatGPT plan; "
                "metered or unknown billing is refused",
                f"codex.account_{label}",
            )
        )

    def _check_account_hash(self, session: _Session, rate_limits: Any) -> None:
        """Refuse when the reported account differs from the catalog hash (both present)."""
        expected = self._settings.expected_account_id_sha256
        body = _as_dict(rate_limits)
        reported = body.get("accountId") if body is not None else None
        if not isinstance(reported, str) or not reported:
            return
        digest = hashlib.sha256(reported.encode("utf-8")).hexdigest()
        session.observed_account_hash = digest
        if expected is None:
            return
        if digest != expected:
            raise _Refused(
                _Outcome(
                    "FAILED",
                    "AUTHENTICATION",
                    "the Codex account differs from the account recorded for this profile",
                    "codex.account_mismatch",
                )
            )

    async def _check_config(
        self,
        session: _Session,
        client: AppServerClient[TerminationReport],
        launch: CodexLaunchSpec,
        workspace: Path,
    ) -> None:
        result = await self._call(
            session,
            client,
            "config/read",
            {"includeLayers": True, "cwd": str(workspace)},
        )
        body = _as_dict(result)
        try:
            if body is None:
                raise CodexConfigLayerError("config/read result is not an object")
            validate_config_read_layers(
                body, launch.layout, developer_mediated=session.developer_policy is not None
            )
        except CodexConfigLayerError:
            raise _Refused(
                _Outcome(
                    "FAILED",
                    "PROVIDER_FAILURE",
                    "config/read reported a configuration layer the Harness did not generate",
                    "codex.config_layer_refused",
                )
            ) from None

    async def _start_thread(
        self, session: _Session, client: AppServerClient[TerminationReport], workspace: Path
    ) -> None:
        request = session.request
        params: dict[str, Any] = {
            "allowProviderModelFallback": False,
            "cwd": str(workspace),
            "sandbox": "read-only" if session.developer_policy is not None else "workspace-write",
            "approvalPolicy": "on-request",
            "approvalsReviewer": "user",
            "developerInstructions": request.instructions,
        }
        if request.model_selection is not None:
            params["model"] = request.model_selection
        if session.developer_policy is not None:
            params["dynamicTools"] = developer_tool_definitions(read_only=session.read_only)
        result = _as_dict(await self._call(session, client, "thread/start", params))
        thread = _as_dict(result.get("thread")) if result is not None else None
        thread_id = thread.get("id") if thread is not None else None
        if (
            result is None
            or not isinstance(thread_id, str)
            or not 1 <= len(thread_id) <= 512
            or not thread_id.isprintable()
        ):
            raise _Refused(
                _Outcome(
                    "FAILED",
                    "PROVIDER_FAILURE",
                    "thread/start returned a malformed result",
                    "codex.thread_malformed",
                )
            )
        session.thread_id = thread_id
        if not self._effective_settings_ok(
            result, workspace, developer_mediated=session.developer_policy is not None
        ):
            raise _Refused(
                _Outcome(
                    "FAILED",
                    "PROVIDER_FAILURE",
                    "the thread's effective sandbox, approval or workspace settings differ "
                    "from the requested ones",
                    "codex.effective_settings_mismatch",
                )
            )

        if session.session_binding_journal is not None:
            await session.session_binding_journal.bind_provider_session(thread_id)

    @staticmethod
    def _effective_settings_ok(
        result: Mapping[str, Any], workspace: Path, *, developer_mediated: bool = False
    ) -> bool:
        sandbox = _as_dict(result.get("sandbox"))
        cwd = result.get("cwd")
        if developer_mediated:
            if (
                result.get("approvalPolicy") != "on-request"
                or result.get("approvalsReviewer") != "user"
                or sandbox is None
                or sandbox.get("type") != "readOnly"
                or sandbox.get("networkAccess") is not False
                or not isinstance(cwd, str)
            ):
                return False
            try:
                return os.path.realpath(cwd) == os.path.realpath(workspace)
            except (OSError, ValueError):
                return False
        if (
            result.get("approvalPolicy") != "on-request"
            or result.get("approvalsReviewer") != "user"
            or sandbox is None
            or sandbox.get("type") != "workspaceWrite"
            or sandbox.get("networkAccess") is True
            # The generated config sets both exclusions; the schema default of an absent
            # field is false, so only an explicit true is accepted (/tmp and $TMPDIR are not
            # silently writable).
            or sandbox.get("excludeSlashTmp") is not True
            or sandbox.get("excludeTmpdirEnvVar") is not True
            or not isinstance(cwd, str)
        ):
            return False
        try:
            real_workspace = os.path.realpath(workspace)
            roots = sandbox.get("writableRoots", [])
            if not isinstance(roots, list) or any(
                not isinstance(root, str) or os.path.realpath(root) != real_workspace
                for root in roots
            ):
                return False
            return os.path.realpath(cwd) == real_workspace
        except (OSError, ValueError):
            return False

    async def _start_turn(
        self, session: _Session, client: AppServerClient[TerminationReport]
    ) -> None:
        assert session.thread_id is not None
        params = {
            "threadId": session.thread_id,
            "input": [{"type": "text", "text": TURN_PROMPT}],
        }
        if session.stop.is_set():
            raise _Stopped
        if session.dispatch_handoff is None:
            session.turn_start_sent = True
            call = asyncio.ensure_future(client.call("turn/start", params))
            stop = asyncio.ensure_future(session.stop.wait())
            try:
                await asyncio.wait({call, stop}, return_when=asyncio.FIRST_COMPLETED)
                if not call.done():
                    await asyncio.wait({call}, timeout=self._settings.interrupt_grace_seconds)
                if not call.done():
                    raise _Stopped
                result = _as_dict(call.result())
            finally:
                for pending in (call, stop):
                    if not pending.done():
                        pending.cancel()
                await asyncio.gather(call, stop, return_exceptions=True)
        else:
            send_entered = False

            async def submit() -> Any:
                nonlocal send_entered
                # This is the actual request boundary. After this point a lost acknowledgment
                # cannot be reported as a clean cancellation, even if the client call is canceled.
                send_entered = True
                session.turn_start_sent = True
                try:
                    return await client.call("turn/start", params)
                except PolicyDeniedError as error:
                    raise DispatchNotStarted(str(error)) from error

            handoff = asyncio.ensure_future(session.dispatch_handoff(submit))
            stop = asyncio.ensure_future(session.stop.wait())
            try:
                await asyncio.wait({handoff, stop}, return_when=asyncio.FIRST_COMPLETED)
                if not handoff.done():
                    handoff.cancel()
                    await asyncio.gather(handoff, return_exceptions=True)
                    if send_entered:
                        raise DispatchAmbiguous(
                            "turn/start was entered but its handoff acknowledgment was cancelled"
                        )
                    raise DispatchNotStarted(
                        "turn/start was cancelled before the request send began"
                    )
                receipt = handoff.result()
            finally:
                if not stop.done():
                    stop.cancel()
                await asyncio.gather(stop, return_exceptions=True)
            if receipt.status == "NOT_STARTED":
                raise DispatchNotStarted(receipt.detail)
            if receipt.status != "ACKNOWLEDGED":
                session.turn_start_sent = True
                raise DispatchAmbiguous(receipt.detail)
            session.turn_start_sent = True
            result = _as_dict(receipt.value)
        turn = _as_dict(result.get("turn")) if result is not None else None
        turn_id = turn.get("id") if turn is not None else None
        if not isinstance(turn_id, str) or not turn_id:
            raise _Refused(
                _Outcome(
                    "UNKNOWN",
                    "UNKNOWN_OUTCOME",
                    "turn/start returned a malformed result",
                    "codex.turn_malformed",
                    "UNKNOWN",
                )
            )
        session.turn_id = turn_id
        session.started_at = session.now()
        self._add_message(session, "codex turn started")

    # ---- the turn -----------------------------------------------------------------------

    async def _turn_loop(
        self, session: _Session, client: AppServerClient[TerminationReport]
    ) -> None:
        while session.turn is None:
            if session.stop.is_set():
                await self._interrupt(session, client)
                return
            try:
                note = await self._race(session, client.notifications.__anext__())
            except _Stopped:
                continue
            except StopAsyncIteration:
                raise _Refused(
                    _Outcome(
                        "UNKNOWN",
                        "UNKNOWN_OUTCOME",
                        "the notification stream ended before the turn completed",
                        "codex.stream_ended",
                    )
                ) from None
            self._on_notification(session, note)

    async def _interrupt(
        self, session: _Session, client: AppServerClient[TerminationReport]
    ) -> None:
        """Send turn/interrupt once and wait a bounded grace for turn/completed."""
        grace = self._settings.interrupt_grace_seconds
        deadline = asyncio.get_running_loop().time() + grace
        session.interrupt_sent = True
        try:
            if session.thread_id is not None and session.turn_id is not None:
                remaining = max(0.0, deadline - asyncio.get_running_loop().time())
                with contextlib.suppress(JsonRpcError, CallTimeoutError):
                    await client.call(
                        "turn/interrupt",
                        {"threadId": session.thread_id, "turnId": session.turn_id},
                        timeout=remaining,
                    )
            if session.guard_stop and not session.guard_confirmation_done:
                session.guard_confirmation_done = True
                remaining = max(0.0, deadline - asyncio.get_running_loop().time())
                if remaining <= 0:
                    session.guard_confirmation = "UNAVAILABLE"
                else:
                    try:
                        confirmation = await client.call(
                            "account/rateLimits/read",
                            {"supportsLunaReserve": False, "excludeResetCreditDetails": True},
                            timeout=remaining,
                        )
                    except (AppServerError, JsonRpcError, TimeoutError):
                        session.guard_confirmation = "UNAVAILABLE"
                    else:
                        session.guard_confirmation = (
                            "SAFE"
                            if session.account is not None
                            and subscription_guard_safe(session.account, confirmation)
                            else "UNSAFE"
                        )
            while session.turn is None:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise TimeoutError
                async with asyncio.timeout(remaining):
                    self._on_notification(session, await client.notifications.__anext__())
        except (TimeoutError, StopAsyncIteration, AppServerError):
            if session.turn is None:
                raise _Refused(self._forced_outcome(session)) from None

    def _forced_outcome(self, session: _Session) -> _Outcome:
        if session.guard_stop:
            message = self._guard_stop_text(session)
            return _Outcome(
                "FAILED",
                "VERIFIED_QUOTA" if session.rate_limit_reached else "PROVIDER_FAILURE",
                message,
                "codex.subscription_guard_stop",
                "UNKNOWN",
                quota_signal=session.rate_limit_reached,
                forced=True,
            )
        timeout = session.stop_reason != "CANCELLATION"
        kind: ProviderErrorKind = "TIMEOUT" if timeout else "CANCELLATION"
        text = "request timeout elapsed" if timeout else "cancellation was requested"
        outcome: Literal["FAILED", "CANCELLED"] = "FAILED" if timeout else "CANCELLED"
        return _Outcome(
            outcome,
            kind,
            f"{text}; the turn did not confirm completion and the process was torn down",
            None,
            "UNKNOWN",
            forced=True,
        )

    # ---- notifications ------------------------------------------------------------------

    @staticmethod
    def _guard_confirmation_text(session: _Session) -> str:
        if session.guard_confirmation == "SAFE":
            return "confirmation reported a safe subscription window"
        if session.guard_confirmation == "UNSAFE":
            return "confirmation reported unsafe quota or billing data"
        if session.guard_confirmation == "UNAVAILABLE":
            return "confirmation was unavailable"
        return "confirmation was not obtained"

    @classmethod
    def _guard_stop_text(cls, session: _Session) -> str:
        if session.rate_limit_reached and session.bucket_rate_limit_reached:
            evidence = "the primary quota and a secondary limit reported reached"
        elif session.rate_limit_reached:
            evidence = "the primary quota reported reached"
        elif session.bucket_rate_limit_reached:
            evidence = "a secondary limit reported reached"
        else:
            evidence = "quota or billing data became unsafe"
        return (
            f"subscription spending guard stopped the turn; {evidence}; "
            f"{cls._guard_confirmation_text(session)}"
        )

    def _on_notification(self, session: _Session, note: JsonRpcNotification) -> None:
        params = _as_dict(note.params)
        if note.method == "account/rateLimits/updated":
            safe = (
                params is not None
                and session.account is not None
                and subscription_guard_safe(session.account, params, require_ordinary_usage=False)
            )
            if not safe and not session.stop.is_set():
                session.guard_stop = True
                limits = _as_dict(params.get("rateLimits")) if params is not None else None
                buckets = (
                    _as_dict(params.get("rateLimitsByLimitId")) if params is not None else None
                )
                primary_reached = limits.get("rateLimitReachedType") if limits is not None else None
                bucket_reached = (
                    [
                        bucket.get("rateLimitReachedType")
                        for value in buckets.values()
                        if (bucket := _as_dict(value)) is not None
                    ]
                    if buckets is not None
                    else []
                )
                session.rate_limit_reached = isinstance(primary_reached, str) and bool(
                    primary_reached
                )
                session.bucket_rate_limit_reached = any(
                    isinstance(value, str) and bool(value) for value in bucket_reached
                )
                session.stop.set()
            return
        if params is None:
            return
        method = note.method
        if params.get("threadId") != session.thread_id:
            return
        turn_ref = params.get("turnId")
        if method == "turn/completed":
            turn = _as_dict(params.get("turn"))
            if turn is not None and turn.get("id") == session.turn_id:
                session.turn = turn
                self._reconcile_turn_items(session, turn)
        elif method == "error" and turn_ref == session.turn_id:
            if params.get("willRetry") is False:
                error = _as_dict(params.get("error"))
                if error is not None:
                    session.error_info = error.get("codexErrorInfo")
        elif method in ("item/started", "item/completed") and turn_ref == session.turn_id:
            item = _as_dict(params.get("item"))
            if item is not None:
                self._on_item(session, item, completed=method == "item/completed")

    def _on_item(self, session: _Session, item: dict[str, Any], *, completed: bool) -> None:
        item_type = item.get("type")
        item_id = item.get("id")
        if not isinstance(item_type, str) or not isinstance(item_id, str):
            return
        if item_type not in _BENIGN_ITEM_TYPES:
            status = item.get("status")
            if isinstance(status, str):
                state = status
            else:
                state = "completed" if completed else "inProgress"
            session.items[item_id] = state
            if state in _TERMINAL_ITEM_STATUSES:
                session.item_times[item_id] = session.now()
        if item_type == "fileChange":
            self._remember_changes(session, item_id, item.get("changes"))
        if not completed:
            return
        if item_type == "agentMessage":
            text = item.get("text")
            if isinstance(text, str) and text.strip():
                self._add_message(session, text, agent_message=True)
        elif item_type == "commandExecution":
            exit_code = item.get("exitCode")
            suffix = f" (exit {exit_code})" if isinstance(exit_code, int) else ""
            self._add_message(session, f"command {item.get('status')}{suffix}")
        elif item_type == "fileChange":
            changes = item.get("changes")
            paths: list[str] = []
            if isinstance(changes, list):
                for change in changes[:8]:
                    change_dict = _as_dict(change)
                    if change_dict is not None and isinstance(change_dict.get("path"), str):
                        paths.append(change_dict["path"])
            listing = ", ".join(paths) if paths else "no paths reported"
            self._add_message(session, f"file change {item.get('status')}: {listing}")

    @staticmethod
    def _remember_changes(session: _Session, item_id: str, changes: object) -> None:
        if not isinstance(changes, list):
            return
        summary: list[dict[str, str]] = []
        for change in changes[:_MAX_CHANGE_SUMMARY]:
            change_dict = _as_dict(change)
            if change_dict is None or not isinstance(change_dict.get("path"), str):
                continue
            kind = _as_dict(change_dict.get("kind"))
            kind_name = kind.get("type") if kind is not None else None
            summary.append(
                {
                    "path": change_dict["path"][:512],
                    "kind": kind_name if isinstance(kind_name, str) else "unknown",
                }
            )
        session.file_changes[item_id] = (len(changes), summary)
        session.changes_seen.set()

    def _reconcile_turn_items(self, session: _Session, turn: Mapping[str, Any]) -> None:
        items = turn.get("items")
        if not isinstance(items, list):
            return
        for raw in items:
            item = _as_dict(raw)
            if item is None:
                continue
            item_id = item.get("id")
            item_type = item.get("type")
            status = item.get("status")
            if (
                isinstance(item_id, str)
                and isinstance(item_type, str)
                and item_type not in _BENIGN_ITEM_TYPES
            ):
                if isinstance(status, str):
                    session.items[item_id] = status
                elif item_id not in session.items:
                    session.items[item_id] = "completed"
                if session.items[item_id] in _TERMINAL_ITEM_STATUSES:
                    session.item_times.setdefault(item_id, session.now())

    def _add_message(self, session: _Session, text: str, *, agent_message: bool = False) -> None:
        settings = self._settings
        limit = (
            settings.max_final_message_bytes if agent_message else settings.max_progress_text_bytes
        )
        bounded = _truncate(text, limit)
        if not bounded.strip():
            return
        if session.final_agent_message is not None:
            occurred_at, previous = session.final_agent_message
            previous = _truncate(previous, settings.max_progress_text_bytes)
            if previous.strip():
                session.latest_dropped_message = self._retain_message(
                    session.messages, (occurred_at, previous)
                )
        message = (session.now(), bounded)
        session.final_agent_message = message if agent_message else None
        if not agent_message:
            session.latest_dropped_message = self._retain_message(session.messages, message)

    def _retain_message(
        self, messages: list[tuple[datetime, str]], message: tuple[datetime, str]
    ) -> tuple[datetime, str] | None:
        cap = self._settings.max_progress_events
        if len(messages) == cap:
            return message
        if len(messages) == cap - 1:
            messages.append((message[0], "further progress events omitted"))
            return message
        messages.append(message)
        return None

    # ---- turn outcome -------------------------------------------------------------------

    def _effect_state(self, session: _Session) -> tuple[bool, bool]:
        """Return (any_effect_item, all_effect_items_terminal); declined items had no effect."""
        relevant = [status for status in session.items.values() if status != "declined"]
        if any(
            record.intent.operation.rsplit(".", 1)[-1] in {"harness_write_file", "harness_mkdir"}
            and record.outcome == "SUCCEEDED"
            for record in session.developer_actions
        ):
            relevant.append("completed")
        for entry in session.actions:
            if entry.state == "approved" and entry.item_id is not None:
                if entry.item_id not in session.items:
                    relevant.append("approved")
        any_effect = bool(relevant)
        all_terminal = all(status in _TERMINAL_ITEM_STATUSES for status in relevant)
        return any_effect, all_terminal

    def _turn_outcome(self, session: _Session) -> _Outcome:
        turn = session.turn
        assert turn is not None
        if session.developer_ambiguous:
            return _Outcome(
                "UNKNOWN",
                "UNKNOWN_OUTCOME",
                "a Developer tool action has an ambiguous outcome",
                "codex.developer_tool_ambiguous",
                "UNKNOWN",
            )
        any_effect, all_terminal = self._effect_state(session)
        if session.guard_stop:
            guard_effects: Literal["NONE", "PARTIAL", "UNKNOWN"] = (
                "NONE" if not any_effect else "PARTIAL" if all_terminal else "UNKNOWN"
            )
            message = self._guard_stop_text(session)
            return _Outcome(
                "FAILED",
                "VERIFIED_QUOTA" if session.rate_limit_reached else "PROVIDER_FAILURE",
                message,
                "codex.subscription_guard_stop",
                guard_effects,
                quota_signal=session.rate_limit_reached,
            )
        status = turn.get("status")
        if status == "completed":
            if not all_terminal:
                return _Outcome(
                    "UNKNOWN",
                    "UNKNOWN_OUTCOME",
                    "the turn completed but a command or file change never finished",
                    "codex.item_unresolved",
                    "UNKNOWN",
                )
            return _Outcome("SUCCEEDED", effects="COMPLETE" if any_effect else "NONE")
        effects: Literal["NONE", "UNKNOWN"] = "UNKNOWN" if any_effect else "NONE"
        if status == "interrupted":
            if session.interrupt_sent:
                timeout = session.stop_reason != "CANCELLATION"
                if timeout:
                    return _Outcome(
                        "FAILED",
                        "TIMEOUT",
                        "request timeout elapsed; turn interrupted",
                        None,
                        effects,
                    )
                return _Outcome(
                    "CANCELLED",
                    "CANCELLATION",
                    "cancellation requested; turn interrupted",
                    None,
                    effects,
                )
            return _Outcome(
                "FAILED",
                "PROVIDER_FAILURE",
                "the provider interrupted the turn",
                "codex.turn_interrupted",
                effects,
            )
        if status == "failed":
            return self._failed_turn(session, turn, effects)
        return _Outcome(
            "UNKNOWN",
            "UNKNOWN_OUTCOME",
            "turn/completed carried an unexpected status",
            "codex.turn_status_unexpected",
            "UNKNOWN",
        )

    def _failed_turn(
        self,
        session: _Session,
        turn: Mapping[str, Any],
        effects: Literal["NONE", "UNKNOWN"],
    ) -> _Outcome:
        error = _as_dict(turn.get("error"))
        info = error.get("codexErrorInfo") if error is not None else None
        if info is None:
            info = session.error_info
        code = _safe_code(info)
        if code == "unauthorized":
            return _Outcome(
                "FAILED",
                "AUTHENTICATION",
                "the provider reported the account is not authorized",
                code,
                effects,
            )
        if code == "usageLimitExceeded" or (
            code == "rateLimitExceeded" and session.rate_limit_reached
        ):
            return _Outcome(
                "FAILED",
                "VERIFIED_QUOTA",
                "the provider reported the usage limit was reached",
                code,
                effects,
                quota_signal=True,
            )
        return _Outcome(
            "FAILED", "PROVIDER_FAILURE", "the turn failed", code or "codex.turn_failed", effects
        )

    # ---- approvals ----------------------------------------------------------------------

    def _make_handler(
        self, session: _Session, authorizer: ActionAuthorizer | None
    ) -> Callable[[JsonRpcRequest], Awaitable[Any]]:
        async def handler(request: JsonRpcRequest) -> Any:
            if session.developer_policy is None:
                return await self._handle_server_request(session, authorizer, request)
            async with session.mediated_request_lock:
                try:
                    return await self._handle_server_request(session, authorizer, request)
                except asyncio.CancelledError:
                    if not session.read_only and request.method == "item/tool/call":
                        session.developer_ambiguous = True
                    raise

        return handler

    @staticmethod
    def _decline(method: str) -> dict[str, Any]:
        return dict(DECLINE_RESULTS[method])

    async def _handle_server_request(
        self, session: _Session, authorizer: ActionAuthorizer | None, request: JsonRpcRequest
    ) -> Any:
        method = request.method
        if method == "item/tool/call" and session.developer_policy is not None:
            return await self._handle_developer_tool_call(session, request)
        operation = _APPROVAL_OPERATIONS.get(method)
        if operation is None:
            return None  # the client's own decline / error answer
        params = _as_dict(request.params)
        item_id = params.get("itemId") if params is not None else None
        if (
            params is None
            or not isinstance(item_id, str)
            or not item_id
            or params.get("threadId") != session.thread_id
            or session.thread_id is None
            or (session.turn_id is not None and params.get("turnId") != session.turn_id)
        ):
            return self._decline(method)
        server_key = json.dumps(request.id)
        if server_key in session.seen_server_ids:
            return self._decline(method)
        session.seen_server_ids.add(server_key)
        if method == "item/fileChange/requestApproval":
            await self._await_change_set(session, item_id)
        arguments = self._intent_arguments(session, method, params, item_id)
        oversized = (
            len(json.dumps(arguments, sort_keys=True, ensure_ascii=True))
            > self._settings.max_action_argument_bytes
        )
        if oversized:
            arguments = {"itemId": item_id, "argumentsOmitted": True}
        try:
            intent = ActionIntent(
                action_id=self._action_id(session.request.request_id, server_key),
                scope=session.request.scope,
                step_id=session.request.step_id,
                attempt_id=session.request.attempt_id,
                agent_id=session.request.agent_id,
                snapshot_id=session.request.snapshot_id,
                operation=operation,
                target=self._intent_target(method, params, item_id),
                arguments_json=json.dumps(arguments, ensure_ascii=True, sort_keys=True),
            )
        except (ValidationError, ValueError, TypeError):
            return self._decline(method)
        if not await self._journal_intent(session, intent):
            return self._decline(method)
        if session.developer_policy is not None:
            session.action_order.append(intent.action_id)
        entry = _ActionEntry(
            intent=intent,
            method=method,
            created_at=session.now(),
            # Until a decision exists, a torn-down handler leaves the action cancelled.
            state="cancelled",
            denial="POLICY_CANCELLED",
            item_id=item_id if method != "item/permissions/requestApproval" else None,
        )
        session.actions.append(entry)
        if oversized:
            entry.state, entry.denial = "denied", "POLICY_MALFORMED"
            return await self._decided(
                session, entry, "ADAPTER_DECLINED", "action arguments exceed the size bound"
            )
        if session.developer_policy is not None:
            entry.state, entry.denial = "denied", "POLICY_DENIED"
            return await self._decided(
                session,
                entry,
                "ADAPTER_DECLINED",
                "native Codex approvals are disabled for mediated Developer execution",
            )
        if self._never_approvable(method, params):
            entry.state, entry.denial = "denied", "POLICY_DENIED"
            return await self._decided(
                session, entry, "ADAPTER_DECLINED", "request kind is never approved by the adapter"
            )
        if session.stop.is_set():
            return await self._decided(
                session, entry, "ADAPTER_DECLINED", "stop requested before the decision"
            )
        decision, denial = await self._authorize(session, intent, authorizer)
        if decision is None or decision.allowed is not True:
            entry.state = "cancelled" if denial == "POLICY_CANCELLED" else "denied"
            entry.denial = denial or "POLICY_DENIED"
            if decision is None:
                return await self._decided(
                    session, entry, "ADAPTER_DECLINED", f"authorizer unavailable: {denial}"
                )
            return await self._decided(session, entry, "AUTHORIZER", decision.reason)
        answer = self._accept_answer(method, params)
        if answer is None:
            entry.state, entry.denial = "denied", "POLICY_MALFORMED"
            return await self._decided(
                session,
                entry,
                "ADAPTER_DECLINED",
                "authorizer allowed but no accept answer could be built",
            )
        sent = await self._decided(session, entry, "AUTHORIZER", decision.reason, answer)
        if sent is not answer:
            return sent  # the decision could not be journaled; _decided declined it
        entry.state, entry.denial = "approved", None
        entry.approved_at = session.now()
        return answer

    async def _handle_developer_tool_call(
        self, session: _Session, request: JsonRpcRequest
    ) -> dict[str, Any]:
        params = _as_dict(request.params)
        if params is None or session.developer_tools is None:
            return _tool_call_result(False, "Developer tool call is unavailable")
        thread_id = params.get("threadId")
        turn_id = params.get("turnId")
        # Current CLIs send no itemId for dynamic tool calls; callId identifies the call.
        item_id = params.get("itemId")
        call_id = params.get("callId")
        tool_name = params.get("tool")
        if (
            session.thread_id is None
            or session.turn_id is None
            or thread_id != session.thread_id
            or turn_id != session.turn_id
            or (
                item_id is not None
                and (
                    not isinstance(item_id, str)
                    or not 1 <= len(item_id) <= 512
                    or not item_id.isprintable()
                )
            )
            or params.get("namespace") is not None
            or not isinstance(call_id, str)
            or not 1 <= len(call_id) <= 512
            or not call_id.isprintable()
            or not isinstance(tool_name, str)
        ):
            return _tool_call_result(False, "Developer tool call lineage is invalid")
        try:
            arguments = validate_developer_tool_arguments(tool_name, params.get("arguments"))
        except DeveloperToolProtocolError:
            return _tool_call_result(False, "Developer tool arguments are invalid")
        stable_call_id = hashlib.sha256(
            json.dumps(
                [thread_id, turn_id, item_id, call_id], ensure_ascii=True, separators=(",", ":")
            ).encode("ascii")
        ).hexdigest()
        result = await session.developer_tools.perform(
            stable_call_id, tool_name, arguments.model_dump(mode="json")
        )
        if result.action is not None:
            action_id = result.action.intent.action_id
            if all(
                existing.intent.action_id != action_id for existing in session.developer_actions
            ):
                session.developer_actions.append(result.action)
                session.action_order.append(action_id)
        if result.ambiguous and not session.read_only:
            session.developer_ambiguous = True
        self._add_message(session, f"Developer tool {tool_name}: {result.text}")
        return _tool_call_result(result.success, result.text)

    @staticmethod
    async def _journal_intent(session: _Session, intent: ActionIntent) -> bool:
        """Journal a freshly minted intent; False means it is not recorded and must be declined."""
        if session.journal is None:
            return True
        try:
            await session.journal.record_intent(intent)
        except Exception:
            return False
        return True

    async def _decided(
        self,
        session: _Session,
        entry: _ActionEntry,
        source: LiveDecisionSource,
        reason: str,
        accept: dict[str, Any] | None = None,
    ) -> Any:
        """Journal the decision and return the answer to send: the accept answer only when it
        was journaled, otherwise the decline (also when the journal write fails)."""
        answer = accept if accept is not None else self._decline(entry.method)
        if session.journal is None:
            return answer
        try:
            decision = LiveActionDecision(
                source=source,
                allowed=accept is not None,
                reason=_truncate(reason, 1024) or "no reason given",
                answer_json=json.dumps(answer, ensure_ascii=True, sort_keys=True),
            )
            await session.journal.record_decision(entry.intent, decision)
        except Exception:
            if accept is not None:
                entry.state, entry.denial = "denied", "POLICY_ERROR"
            return self._decline(entry.method)
        return answer

    @staticmethod
    def _action_id(request_id: str, server_key: str) -> str:
        digest = hashlib.sha256(f"{request_id}\x00{server_key}".encode()).hexdigest()
        return f"action.codex-{digest[:32]}"

    @staticmethod
    def _intent_target(method: str, params: Mapping[str, Any], item_id: str) -> str:
        if method == "item/commandExecution/requestApproval":
            command = params.get("command")
            if isinstance(command, str) and command.strip():
                return command[:1024]
        elif method == "item/fileChange/requestApproval":
            root = params.get("grantRoot")
            if isinstance(root, str) and root.strip():
                return root[:1024]
        elif method == "item/permissions/requestApproval":
            cwd = params.get("cwd")
            if isinstance(cwd, str) and cwd.strip():
                return f"cwd:{cwd}"[:1024]
        return f"item:{item_id}"

    @staticmethod
    async def _await_change_set(session: _Session, item_id: str) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _CHANGE_SET_WAIT_SECONDS
        while item_id not in session.file_changes and not session.stop.is_set():
            remaining = deadline - loop.time()
            if remaining <= 0:
                return
            session.changes_seen.clear()
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(remaining):
                    await session.changes_seen.wait()

    @staticmethod
    def _never_approvable(method: str, params: Mapping[str, Any]) -> bool:
        """Requests the adapter declines without asking, because accepting them would grant
        more than the single reviewed item: input to an existing terminal, or a file-change
        grant root (a session-wide write grant that later items would not re-authorize)."""
        if method == "item/commandExecution/requestApproval":
            kind = params.get("kind")
            return kind is not None and kind != "command"
        if method == "item/fileChange/requestApproval":
            return params.get("grantRoot") is not None
        return False

    @staticmethod
    def _intent_arguments(
        session: _Session, method: str, params: Mapping[str, Any], item_id: str
    ) -> dict[str, Any]:
        keys: tuple[str, ...]
        if method == "item/commandExecution/requestApproval":
            keys = (
                "itemId",
                "approvalId",
                "kind",
                "environmentId",
                "command",
                "cwd",
                "commandActions",
                "reason",
                "additionalPermissions",
                "networkApprovalContext",
            )
        elif method == "item/fileChange/requestApproval":
            keys = ("itemId", "grantRoot", "reason")
        else:
            keys = ("itemId", "environmentId", "cwd", "permissions", "reason")
        arguments = {key: params[key] for key in keys if params.get(key) is not None}
        if method == "item/commandExecution/requestApproval":
            arguments.setdefault("kind", "command")
        elif method == "item/fileChange/requestApproval":
            known = session.file_changes.get(item_id)
            if known is None:
                arguments["changesObserved"] = False
            else:
                total, summary = known
                arguments["changesObserved"] = True
                arguments["changeCount"] = total
                arguments["changes"] = summary
        return arguments

    @staticmethod
    def _accept_answer(method: str, params: Mapping[str, Any]) -> dict[str, Any] | None:
        if method == "item/permissions/requestApproval":
            requested = _as_dict(params.get("permissions"))
            if requested is None:
                return None
            granted = {
                key: requested[key]
                for key in ("fileSystem", "network")
                if isinstance(requested.get(key), dict)
            }
            return {"permissions": granted}
        available = params.get("availableDecisions")
        if isinstance(available, list) and "accept" not in available:
            return None
        return {"decision": "accept"}

    async def _authorize(
        self, session: _Session, intent: ActionIntent, authorizer: ActionAuthorizer | None
    ) -> tuple[ActionPolicyDecision | None, PolicyDenialKind | None]:
        if authorizer is None:
            return None, "POLICY_ABSENT"
        try:
            pending = asyncio.ensure_future(authorizer(intent))
        except Exception:
            return None, "POLICY_ERROR"
        stop = asyncio.ensure_future(session.stop.wait())
        try:
            await asyncio.wait(
                {pending, stop},
                timeout=self._settings.approval_timeout_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if pending.done():
                try:
                    decision = pending.result()
                except Exception:
                    return None, "POLICY_ERROR"
                if not isinstance(decision, ActionPolicyDecision):
                    return None, "POLICY_MALFORMED"
                return decision, (None if decision.allowed else "POLICY_DENIED")
            if stop.done():
                return None, "POLICY_CANCELLED"
            return None, "POLICY_ERROR"
        finally:
            for task in (pending, stop):
                if not task.done():
                    task.cancel()
            await asyncio.gather(pending, stop, return_exceptions=True)

    # ---- result assembly ----------------------------------------------------------------

    def _refusal(
        self,
        request: ProviderExecutionRequest,
        kind: ProviderErrorKind,
        message: str,
        observed: datetime,
        *,
        cancelled: bool = False,
    ) -> ProviderAdapterResult:
        outcome = _Outcome("CANCELLED" if cancelled else "FAILED", kind, message, None, "NONE")
        return self._finish(_Session(request), outcome, _NOTHING_STARTED)

    @staticmethod
    def _scope_empty(session: _Session, termination: TerminationReport | None) -> bool:
        """True only for the recorded fact "scope cgroup empty" (or no process ever started).

        Child reports count only for this execution's own scope. Owner-mediated sessions count
        only after their exact joined session receives the owner's RESOLVED reply.
        """
        if session.owner_port is not None:
            if session.owner_launch_refused:
                return True
            if not session.owner_launch_entered:
                return termination is _NOTHING_STARTED
            return session.owner_placement is not None and session.owner_resolved
        if termination is None:
            return False
        if termination is _NOTHING_STARTED:
            return True
        return termination.group_gone and (
            session.unit_full is not None and termination.scope_unit == session.unit_full
        )

    def _finish(
        self,
        session: _Session,
        draft: _Outcome,
        termination: TerminationReport | None,
    ) -> ProviderAdapterResult:
        request = session.request
        group_gone = self._scope_empty(session, termination)
        outcome = draft
        if session.developer_ambiguous:
            outcome = _Outcome(
                "UNKNOWN",
                "UNKNOWN_OUTCOME",
                "a Developer tool action has an ambiguous outcome",
                "codex.developer_tool_ambiguous",
                "UNKNOWN",
            )
        if draft.forced and not group_gone and draft.outcome != "UNKNOWN":
            # The turn was never confirmed finished and teardown was not observed to
            # complete: neither the outcome nor the effects can be claimed.
            outcome = _Outcome(
                "UNKNOWN",
                draft.kind,
                draft.message,
                draft.native_code,
                "UNKNOWN",
                forced=True,
            )
        observed = session.now()
        known = outcome.outcome != "UNKNOWN"
        error = (
            ProviderError(
                kind=outcome.kind,
                message=outcome.message,
                observed_at=observed,
                native_code=outcome.native_code,
            )
            if outcome.kind is not None and outcome.message is not None
            else None
        )
        quota = self._quota(observed, outcome) if outcome.quota_signal else None
        started_at = session.started_at
        result = ProviderExecutionResult(
            request_id=request.request_id,
            scope=request.scope,
            attempt_id=request.attempt_id,
            outcome=outcome.outcome,
            started_at=started_at,
            finished_at=observed if known else None,
            observed_at=observed,
            process_terminated=True if group_gone else None,
            effects=outcome.effects,
            error=error,
            quota=quota,
            provider_session_ref=session.thread_id,
            observed_cli_version=session.cli_version,
        )
        messages = session.messages
        latest_dropped = session.latest_dropped_message
        if session.final_agent_message is not None:
            messages = messages.copy()
            latest_dropped = self._retain_message(messages, session.final_agent_message)
        if latest_dropped is not None:
            # Move the omission marker one slot earlier to make room for the latest message.
            messages = [*messages[:-2], messages[-1], latest_dropped]
        events: list[ProviderEvent] = []
        for occurred_at, message in messages:
            events.append(
                ProviderEvent(
                    request_id=request.request_id,
                    scope=request.scope,
                    attempt_id=request.attempt_id,
                    sequence=len(events),
                    occurred_at=occurred_at,
                    payload=ProviderProgressPayload(message=message),
                )
            )
        events.append(
            ProviderEvent(
                request_id=request.request_id,
                scope=request.scope,
                attempt_id=request.attempt_id,
                sequence=len(events),
                occurred_at=observed,
                payload=ProviderTerminalPayload(outcome=outcome.outcome),
            )
        )
        records, denials = self._action_records(session, observed)
        all_records = (*records, *session.developer_actions)
        records_by_id = {record.intent.action_id: record for record in all_records}
        ordered_records = tuple(
            records_by_id[action_id]
            for action_id in session.action_order
            if action_id in records_by_id
        )
        ordered_ids = set(session.action_order)
        ordered_records += tuple(
            record for record in all_records if record.intent.action_id not in ordered_ids
        )
        return ProviderAdapterResult(
            exchange=ProviderEventBatch(request=request, events=tuple(events), result=result),
            actions=ordered_records,
            policy_denials=denials,
        )

    @staticmethod
    def _quota(observed: datetime, outcome: _Outcome) -> QuotaObservation:
        return QuotaObservation(
            availability="EXHAUSTED",
            observed_at=observed,
            quota_evidence=ProviderObservationEvidence(
                source="DECLARATION",
                reference=f"codex app-server turn error {outcome.native_code or 'rate limit'}",
                observed_at=observed,
            ),
        )

    @staticmethod
    def _action_records(
        session: _Session, observed: datetime
    ) -> tuple[tuple[ActionRecord, ...], tuple[PolicyDenialKind, ...]]:
        records: list[ActionRecord] = []
        denials: list[PolicyDenialKind] = []
        for entry in session.actions:
            created = entry.created_at
            if entry.state != "approved":
                outcome: Literal["FAILED", "CANCELLED"] = (
                    "CANCELLED" if entry.state == "cancelled" else "FAILED"
                )
                records.append(
                    ActionRecord(
                        intent=entry.intent,
                        outcome=outcome,
                        created_at=created,
                        updated_at=created,
                        finished_at=created,
                    )
                )
                denials.append(entry.denial or "POLICY_DENIED")
                continue
            approved = entry.approved_at or created
            if entry.item_id is None:
                # A permission grant: the grant itself was delivered; its later use is
                # tracked through the command/file-change items, not here.
                records.append(
                    ActionRecord(
                        intent=entry.intent,
                        outcome="SUCCEEDED",
                        created_at=created,
                        updated_at=approved,
                        dispatched_at=approved,
                        finished_at=approved,
                    )
                )
                continue
            status = session.items.get(entry.item_id)
            finished = max(session.item_times.get(entry.item_id, observed), approved)
            if status == "completed":
                records.append(
                    ActionRecord(
                        intent=entry.intent,
                        outcome="SUCCEEDED",
                        created_at=created,
                        updated_at=finished,
                        dispatched_at=approved,
                        finished_at=finished,
                    )
                )
            elif status in ("failed", "declined"):
                records.append(
                    ActionRecord(
                        intent=entry.intent,
                        outcome="FAILED",
                        created_at=created,
                        updated_at=finished,
                        dispatched_at=approved,
                        finished_at=finished,
                    )
                )
            else:
                records.append(
                    ActionRecord(
                        intent=entry.intent,
                        outcome="UNKNOWN",
                        created_at=created,
                        updated_at=observed,
                        dispatched_at=approved,
                    )
                )
        return tuple(records), tuple(denials)
