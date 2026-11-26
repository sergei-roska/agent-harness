"""Provider-neutral, journaled broker for the approved Developer tool set."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import shutil
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final, Protocol, cast

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts import (
    ActionIntent,
    ActionRecord,
    ConfigurationSnapshot,
    ProviderExecutionRequest,
    RoleDefinition,
)
from agent_harness.contracts.common import OpaqueId
from agent_harness.core.command_sandbox import CommandResult, CommandSandboxError, CommandSpec
from agent_harness.core.workspace_files import (
    WorkspaceFileConflict,
    WorkspaceFileDenied,
    WorkspaceFileError,
    WorkspaceFileIOError,
    WorkspaceFileLimit,
    WorkspaceFilePolicy,
    WorkspaceFiles,
)
from agent_harness.roles.developer import developer_role
from agent_harness.roles.reviewer_tester import REVIEWER_TESTER_ROLE_ID, reviewer_tester_role
from agent_harness.state.developer_tool_bindings import DeveloperToolBindings
from agent_harness.state.invocations import LiveActionEntry
from agent_harness.state.product_catalog import ProductCatalog, RoleApproval

_OPAQUE_ID = TypeAdapter(OpaqueId)
_MAX_TOOL_CONTENT_BYTES: Final = 1_048_576
_MAX_COPY_ENTRIES: Final = 10_000
_MAX_COPY_BYTES: Final = 64 * 1024 * 1024
_MAX_COPY_DEPTH: Final = 32
_MAX_CALL_ID_BYTES: Final = 256
_READ_MAX_LINES: Final = 1000
_READ_MAX_BYTES: Final = 49_152


class DeveloperToolError(Exception):
    """A Developer tool request could not be safely bound or dispatched."""


class _ReadableActionJournal(Protocol):
    async def record_intent(self, intent: ActionIntent) -> None: ...

    async def get_live_actions(self) -> tuple[LiveActionEntry, ...]: ...


class DeveloperPolicyGrantReader(Protocol):
    """Read the currently granted policy digest for one exact Project/snapshot pair."""

    def current_policy_sha256(self, project_id: str, snapshot_id: str) -> str | None: ...


class _CommandRunner(Protocol):
    async def run(self, command_id: str, input_directory: Path) -> CommandResult: ...


@dataclass(frozen=True, slots=True)
class DeveloperToolPolicy:
    """Frozen Project-specific file and exact-command policy for one snapshot."""

    project_id: str
    snapshot_id: str
    files: WorkspaceFilePolicy
    commands: tuple[CommandSpec, ...] = ()

    def __post_init__(self) -> None:
        for name, value in (("project_id", self.project_id), ("snapshot_id", self.snapshot_id)):
            try:
                _OPAQUE_ID.validate_python(value)
            except (ValidationError, TypeError, ValueError):
                raise ValueError(f"{name} is invalid") from None
        if not isinstance(self.files, WorkspaceFilePolicy):
            raise TypeError("files must be a WorkspaceFilePolicy")
        if not isinstance(self.commands, tuple) or any(
            not isinstance(item, CommandSpec) for item in self.commands
        ):
            raise TypeError("commands must be a tuple of CommandSpec values")
        command_ids = tuple(item.command_id for item in self.commands)
        if len(command_ids) != len(set(command_ids)):
            raise ValueError("command IDs must be unique")
        for spec in self.commands:
            try:
                _OPAQUE_ID.validate_python(spec.command_id)
            except (ValidationError, TypeError, ValueError):
                raise ValueError("command ID is invalid") from None
            if (
                not isinstance(spec.arguments, tuple)
                or any(not isinstance(item, str) or "\x00" in item for item in spec.arguments)
                or not isinstance(spec.runtime_roots, tuple)
                or isinstance(spec.timeout_seconds, bool)
                or not math.isfinite(spec.timeout_seconds)
                or not isinstance(spec.output_limit_bytes, int)
                or isinstance(spec.output_limit_bytes, bool)
            ):
                raise ValueError("command specification is not immutable and bounded")
            if (
                spec.working_directory != Path("/workspace")
                and Path("/workspace") not in spec.working_directory.parents
            ):
                raise ValueError("command working directory must be in /workspace")

    @property
    def policy_json(self) -> str:
        data = {
            "commands": [
                {
                    "arguments": list(spec.arguments),
                    "command_id": spec.command_id,
                    "executable": str(spec.executable),
                    "output_limit_bytes": spec.output_limit_bytes,
                    "runtime_roots": [str(root) for root in spec.runtime_roots],
                    "timeout_seconds": spec.timeout_seconds,
                    "working_directory": str(spec.working_directory),
                }
                for spec in self.commands
            ],
            "files": {
                "denied_read_paths": list(self.files.denied_read_paths),
                "protected_write_paths": list(self.files.protected_write_paths),
                "read_prefixes": list(self.files.read_prefixes),
                "write_prefixes": list(self.files.write_prefixes),
            },
            "developer_write_protection_version": 1,
            "policy_version": 1,
            "project_id": self.project_id,
            "snapshot_id": self.snapshot_id,
        }
        return _canonical_json(data)

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.policy_json.encode("utf-8")).hexdigest()

    @classmethod
    def from_policy_json(cls, policy_json: str) -> DeveloperToolPolicy:
        """Decode exactly the canonical version-1 policy encoding without scalar coercion."""
        if (
            type(policy_json) is not str
            or not policy_json.isascii()
            or len(policy_json.encode("ascii")) > 1_048_576
        ):
            raise ValueError("policy JSON is outside its supported bounds")
        try:
            raw = json.loads(
                policy_json,
                object_pairs_hook=_policy_object_without_duplicates,
                parse_constant=_reject_policy_constant,
            )
        except (json.JSONDecodeError, RecursionError, TypeError, ValueError):
            raise ValueError("policy JSON is malformed") from None
        if type(raw) is not dict:
            raise ValueError("policy JSON must describe an object")
        try:
            canonical = _canonical_json(raw)
        except DeveloperToolError:
            raise ValueError("policy JSON contains unsupported data") from None
        if canonical != policy_json:
            raise ValueError("policy JSON must use its exact canonical encoding")
        fields = _policy_object(
            raw,
            {
                "commands",
                "files",
                "developer_write_protection_version",
                "policy_version",
                "project_id",
                "snapshot_id",
            },
            "policy",
        )
        if (
            type(fields["policy_version"]) is not int
            or fields["policy_version"] != 1
            or type(fields["developer_write_protection_version"]) is not int
            or fields["developer_write_protection_version"] != 1
        ):
            raise ValueError("policy versions are unsupported")
        file_values = _policy_object(
            fields["files"],
            {
                "denied_read_paths",
                "protected_write_paths",
                "read_prefixes",
                "write_prefixes",
            },
            "file policy",
        )
        try:
            files = WorkspaceFilePolicy(
                read_prefixes=_policy_string_tuple(file_values["read_prefixes"], "read_prefixes"),
                write_prefixes=_policy_string_tuple(
                    file_values["write_prefixes"], "write_prefixes"
                ),
                denied_read_paths=_policy_string_tuple(
                    file_values["denied_read_paths"], "denied_read_paths"
                ),
                protected_write_paths=_policy_string_tuple(
                    file_values["protected_write_paths"], "protected_write_paths"
                ),
            )
        except WorkspaceFileError:
            raise ValueError("file policy paths are invalid") from None
        raw_commands = fields["commands"]
        if type(raw_commands) is not list:
            raise ValueError("commands must be an array")
        commands: list[CommandSpec] = []
        for raw_command in raw_commands:
            command = _policy_object(
                raw_command,
                {
                    "arguments",
                    "command_id",
                    "executable",
                    "output_limit_bytes",
                    "runtime_roots",
                    "timeout_seconds",
                    "working_directory",
                },
                "command",
            )
            arguments = _policy_string_tuple(command["arguments"], "arguments")
            roots = _policy_string_tuple(command["runtime_roots"], "runtime_roots")
            timeout = command["timeout_seconds"]
            output_limit = command["output_limit_bytes"]
            if type(timeout) not in (int, float) or type(output_limit) is not int:
                raise ValueError("command numeric values are invalid")
            try:
                commands.append(
                    CommandSpec(
                        command_id=_policy_string(command["command_id"], "command_id"),
                        executable=Path(_policy_string(command["executable"], "executable")),
                        arguments=arguments,
                        working_directory=Path(
                            _policy_string(command["working_directory"], "working_directory")
                        ),
                        timeout_seconds=cast(int | float, timeout),
                        output_limit_bytes=output_limit,
                        runtime_roots=tuple(Path(root) for root in roots),
                    )
                )
            except (CommandSandboxError, TypeError, ValueError) as error:
                raise ValueError("command fields are invalid") from error
        policy = cls(
            project_id=_policy_string(fields["project_id"], "project_id"),
            snapshot_id=_policy_string(fields["snapshot_id"], "snapshot_id"),
            files=files,
            commands=tuple(commands),
        )
        if policy.policy_json != policy_json:
            raise ValueError("policy fields do not round-trip exactly")
        return policy


def current_policy_granted(reader: DeveloperPolicyGrantReader, policy: DeveloperToolPolicy) -> bool:
    """Return false on absent, changed, or unreadable current policy state."""
    try:
        return reader.current_policy_sha256(policy.project_id, policy.snapshot_id) == policy.sha256
    except Exception:
        return False


def _snapshot_role_approval(
    catalog: ProductCatalog, snapshot: ConfigurationSnapshot, expected_role: RoleDefinition
) -> RoleApproval:
    from agent_harness.core.product_snapshot import require_product_snapshot

    provenance = require_product_snapshot(catalog, snapshot)
    entry = next(
        (
            role
            for role in provenance.roles
            if role.role_id == expected_role.role_id
            and role.role_revision == expected_role.revision
        ),
        None,
    )
    if entry is None or entry.status != "PRODUCT" or entry.approval is None:
        raise DeveloperToolError("snapshot provenance does not pin a PRODUCT Role approval")
    return entry.approval


def _current_role_approval_matches(
    catalog: ProductCatalog,
    profile_id: str,
    pinned_approval: RoleApproval,
    expected_role: RoleDefinition,
) -> bool:
    try:
        stored = catalog.get_role(expected_role.role_id, expected_role.revision)
        restrictions = catalog.get_live_restrictions(
            expected_role.role_id, expected_role.revision, profile_id
        )
    except Exception:
        return False
    return bool(
        stored is not None
        and stored.definition.role == expected_role
        and stored.definition.status == "PRODUCT"
        and stored.approval == pinned_approval
        and restrictions.role_status == "PRODUCT"
        and restrictions.role_approval == pinned_approval
        and restrictions.permits_attempt
        and restrictions.profile_id == profile_id
        and restrictions.profile_present
        and restrictions.profile_enabled
    )


@dataclass(frozen=True, slots=True)
class DeveloperToolResult:
    success: bool
    text: str
    action: ActionRecord | None = None
    ambiguous: bool = False


class DeveloperTools:
    """One Task/Run tool broker; every effect follows durable intent and decision commits."""

    def __init__(
        self,
        request: ProviderExecutionRequest,
        snapshot: ConfigurationSnapshot,
        workspace: Path,
        policy: DeveloperToolPolicy,
        bindings: DeveloperToolBindings,
        catalog: ProductCatalog,
        grant_reader: DeveloperPolicyGrantReader,
        action_journal: _ReadableActionJournal,
        clock: Callable[[], datetime],
        stop_event: asyncio.Event,
        command_runner: _CommandRunner | None = None,
        *,
        read_only: bool = False,
    ) -> None:
        expected_role = self._validate_lineage(request, snapshot, policy, read_only=read_only)
        try:
            approval_pin = _snapshot_role_approval(catalog, snapshot, expected_role)
        except Exception:
            raise DeveloperToolError("snapshot provenance does not pin Role approval") from None
        if not _current_role_approval_matches(
            catalog, request.profile_id, approval_pin, expected_role
        ):
            raise DeveloperToolError("current Role approval differs from snapshot provenance")
        if not current_policy_granted(grant_reader, policy):
            raise DeveloperToolError("current Developer policy grant does not match the snapshot")
        if not isinstance(stop_event, asyncio.Event):
            raise TypeError("stop_event must be an asyncio.Event")
        if not callable(clock):
            raise TypeError("clock must be callable")
        if not callable(getattr(action_journal, "get_live_actions", None)):
            raise TypeError("action_journal must provide readable invocation history")
        if policy.commands and command_runner is None:
            raise DeveloperToolError("a configured command runner is required")
        if not isinstance(workspace, Path) or not workspace.is_absolute():
            raise DeveloperToolError("workspace must be an explicit absolute path")
        self._request = request
        self._snapshot = snapshot
        self._policy = policy
        self._approval_pin = approval_pin
        self._expected_role = expected_role
        self._read_only = read_only
        self._bindings = bindings
        self._catalog = catalog
        self._grant_reader = grant_reader
        self._journal = action_journal
        self._clock = clock
        self._stop_event = stop_event
        self._command_runner = command_runner
        self._files = WorkspaceFiles(workspace, policy.files)
        try:
            if not _current_role_approval_matches(
                catalog, request.profile_id, approval_pin, expected_role
            ):
                raise DeveloperToolError("current Role approval changed during broker admission")
            if not current_policy_granted(grant_reader, policy):
                raise DeveloperToolError(
                    "current Developer policy grant changed during broker admission"
                )
            binding = bindings.pin(request.scope, request.snapshot_id, policy.policy_json)
        except BaseException:
            self._files.close()
            raise
        if binding.policy_sha256 != policy.sha256 or binding.snapshot_id != policy.snapshot_id:
            self._files.close()
            raise DeveloperToolError("retained policy binding does not match this Run")
        self._serial = asyncio.Lock()
        self._cache: dict[str, tuple[str, DeveloperToolResult]] = {}
        self._closed = False

    async def perform(self, call_id: str, tool_name: str, arguments: object) -> DeveloperToolResult:
        _validate_call_id(call_id)
        if not isinstance(tool_name, str) or not tool_name.isascii() or len(tool_name) > 96:
            return DeveloperToolResult(False, "unsupported Developer tool")
        if self._read_only and tool_name in (
            "harness_write_file",
            "harness_replace_in_file",
            "harness_mkdir",
        ):
            return DeveloperToolResult(
                False, "workspace mutations are disabled in read-only sessions"
            )
        try:
            normalized = _normalize_arguments(tool_name, arguments)
        except DeveloperToolError as error:
            return DeveloperToolResult(False, str(error))
        signature = hashlib.sha256(
            _canonical_json({"arguments": normalized, "tool_name": tool_name}).encode("utf-8")
        ).hexdigest()
        async with self._serial:
            cached = self._cache.get(call_id)
            if cached is not None:
                if cached[0] == signature:
                    live_allowed, was_cancelled = await self._live_permits()
                    if was_cancelled:
                        raise asyncio.CancelledError
                    if not live_allowed or self._stop_event.is_set():
                        result = DeveloperToolResult(
                            False,
                            "current authorization no longer permits the cached result",
                            cached[1].action,
                            cached[1].ambiguous,
                        )
                        self._cache[call_id] = (signature, result)
                        return result
                    return cached[1]
                return DeveloperToolResult(False, "call ID was reused with different arguments")
            if self._closed:
                result = DeveloperToolResult(False, "Developer tool broker is closed")
                self._cache[call_id] = (signature, result)
                return result
            if self._stop_event.is_set():
                result = DeveloperToolResult(False, "Task stop is active")
                self._cache[call_id] = (signature, result)
                return result
            intent = self._intent(call_id, tool_name, normalized)
            result, cancelled = await self._perform_locked(intent, tool_name, normalized)
            self._cache[call_id] = (signature, result)
        if cancelled:
            raise asyncio.CancelledError
        return result

    async def close(self) -> None:
        async with self._serial:
            if not self._closed:
                self._closed = True
                await _drain(asyncio.to_thread(self._files.close))

    @staticmethod
    def _validate_lineage(
        request: ProviderExecutionRequest,
        snapshot: ConfigurationSnapshot,
        policy: DeveloperToolPolicy,
        *,
        read_only: bool = False,
    ) -> RoleDefinition:
        if (
            request.scope.project_id != policy.project_id
            or request.scope.project_id != snapshot.project.project_id
        ):
            raise DeveloperToolError("request Project does not match the pinned tool policy")
        if request.snapshot_id != policy.snapshot_id or request.snapshot_id != snapshot.snapshot_id:
            raise DeveloperToolError("request snapshot does not match the pinned tool policy")
        if snapshot.developer_tool_policy_sha256 != policy.sha256:
            raise DeveloperToolError("snapshot does not pin the exact Developer tool policy")
        if request.workspace_ref != snapshot.project.workspace_ref:
            raise DeveloperToolError("request workspace does not match the pinned snapshot")
        roles = {role.role_id: role for role in snapshot.roles}
        agents = {agent.agent_id: agent for agent in snapshot.agents}
        profiles = {profile.profile_id: profile for profile in snapshot.profiles}
        agent = agents.get(request.agent_id)
        profile = profiles.get(request.profile_id)
        expected_role = (
            reviewer_tester_role()
            if read_only and agent is not None and agent.role_id == REVIEWER_TESTER_ROLE_ID
            else developer_role()
        )
        if roles.get(expected_role.role_id) != expected_role or agent is None or profile is None:
            raise DeveloperToolError("request does not resolve to the exact Role source")
        if (agent.role_id, agent.role_revision, agent.profile_id, agent.provider_id) != (
            expected_role.role_id,
            expected_role.revision,
            request.profile_id,
            request.provider.provider_id,
        ):
            raise DeveloperToolError("request Agent/Profile linkage does not match the snapshot")
        if profile.provider_id != request.provider.provider_id:
            raise DeveloperToolError("request Profile provider does not match the snapshot")
        return expected_role

    def _intent(self, call_id: str, tool_name: str, arguments: dict[str, object]) -> ActionIntent:
        safe_arguments = dict(arguments)
        if tool_name == "harness_write_file":
            content = safe_arguments.pop("content")
            if not isinstance(content, str):
                raise DeveloperToolError("write content must be UTF-8 text")
            content_bytes = content.encode("utf-8")
            safe_arguments["content_bytes"] = len(content_bytes)
            safe_arguments["content_sha256"] = hashlib.sha256(content_bytes).hexdigest()
        elif tool_name == "harness_replace_in_file":
            for key in ("old_text", "new_text"):
                text_value = safe_arguments.pop(key)
                if not isinstance(text_value, str):
                    raise DeveloperToolError("replace text must be UTF-8 text")
                text_bytes = text_value.encode("utf-8")
                safe_arguments[f"{key}_bytes"] = len(text_bytes)
                safe_arguments[f"{key}_sha256"] = hashlib.sha256(text_bytes).hexdigest()
        safe_arguments["policy_sha256"] = self._policy.sha256
        target = str(safe_arguments.get("path", safe_arguments.get("command_id", "unsupported")))
        action_key = _canonical_json(
            {
                "call_id": call_id,
                "request_id": self._request.request_id,
                "scope": self._request.scope.model_dump(mode="json"),
            }
        )
        action_id = "action." + hashlib.sha256(action_key.encode("utf-8")).hexdigest()[:32]
        return ActionIntent(
            action_id=action_id,
            scope=self._request.scope,
            step_id=self._request.step_id,
            attempt_id=self._request.attempt_id,
            agent_id=self._request.agent_id,
            snapshot_id=self._request.snapshot_id,
            operation=f"harness.tool.v1.{tool_name}",
            target=target,
            arguments_json=_canonical_json(safe_arguments),
            idempotency_key=action_id,
        )

    async def _perform_locked(
        self, intent: ActionIntent, tool_name: str, arguments: dict[str, object]
    ) -> tuple[DeveloperToolResult, bool]:
        created_at = self._clock()
        cancelled = False
        try:
            entries, was_cancelled = await _drain(self._journal.get_live_actions())
            cancelled |= was_cancelled
        except Exception:
            return DeveloperToolResult(
                False, "action history is unavailable", ambiguous=True
            ), cancelled
        if cancelled:
            return DeveloperToolResult(False, "tool call was cancelled before intent"), True
        if any(entry.intent.action_id == intent.action_id for entry in entries):
            return DeveloperToolResult(
                False, "previous action outcome requires reconciliation", ambiguous=True
            ), cancelled
        policy_allowed, policy_reason = self._check_tool_policy(tool_name, arguments)
        try:
            _, was_cancelled = await _drain(self._journal.record_intent(intent))
            cancelled |= was_cancelled
        except Exception:
            return DeveloperToolResult(
                False, "action intent could not be committed", ambiguous=True
            ), cancelled
        live_allowed, was_cancelled = await self._live_permits()
        cancelled |= was_cancelled
        allowed = (
            policy_allowed and live_allowed and not cancelled and not self._stop_event.is_set()
        )
        reason = (
            "policy and current Role restrictions permit this action"
            if allowed
            else policy_reason or "live restrictions or stop denied action"
        )
        try:
            (_, created), was_cancelled = await _drain(
                asyncio.to_thread(
                    self._bindings.authorize,
                    self._request.scope,
                    self._request.snapshot_id,
                    intent.action_id,
                    intent.fingerprint,
                    self._policy.sha256,
                    allowed,
                    reason[:1024],
                    self._clock(),
                )
            )
            cancelled |= was_cancelled
        except Exception:
            return DeveloperToolResult(
                False, "local action authorization could not be committed", ambiguous=True
            ), cancelled
        # Only the call that created a receipt may dispatch. A matching old receipt proves
        # only that a prior instance reached authorization, not that its effect completed.
        if not created:
            return DeveloperToolResult(
                False, "previous authorization requires reconciliation", ambiguous=True
            ), cancelled
        live_allowed, was_cancelled = await self._live_permits()
        cancelled |= was_cancelled
        if not allowed or not live_allowed or cancelled or self._stop_event.is_set():
            action = self._record(intent, "FAILED", created_at)
            return DeveloperToolResult(False, "action denied before dispatch", action), cancelled
        return await self._dispatch(intent, tool_name, arguments, created_at, cancelled)

    def _check_tool_policy(self, tool_name: str, arguments: dict[str, object]) -> tuple[bool, str]:
        try:
            if tool_name == "harness_list_files":
                self._files.check_list_path(str(arguments["path"]))
            elif tool_name == "harness_read_file":
                self._files.check_read_path(str(arguments["path"]))
            elif tool_name == "harness_write_file":
                path = str(arguments["path"])
                self._files.check_write_path(path)
                if _developer_protected_write(path):
                    return False, "Developer write policy protects this configuration path"
            elif tool_name == "harness_replace_in_file":
                path = str(arguments["path"])
                self._files.check_read_path(path)
                self._files.check_write_path(path)
                if _developer_protected_write(path):
                    return False, "Developer write policy protects this configuration path"
            elif tool_name == "harness_mkdir":
                path = str(arguments["path"])
                self._files.check_mkdir_path(path)
                if _developer_protected_write(path):
                    return False, "Developer write policy protects this configuration path"
            elif tool_name == "harness_run_command":
                command_id = str(arguments["command_id"])
                if not any(spec.command_id == command_id for spec in self._policy.commands):
                    return False, "command ID is not allowlisted"
            else:
                return False, "unsupported Developer tool"
        except WorkspaceFileError:
            return False, "workspace path is denied by policy"
        return True, ""

    async def _live_permits(self) -> tuple[bool, bool]:
        cancelled = False
        try:
            self._bindings.validate_identity()
            role, was_cancelled = await _drain(
                asyncio.to_thread(
                    self._catalog.get_role,
                    self._expected_role.role_id,
                    self._expected_role.revision,
                )
            )
            cancelled |= was_cancelled
            restrictions, was_cancelled = await _drain(
                asyncio.to_thread(
                    self._catalog.get_live_restrictions,
                    self._expected_role.role_id,
                    self._expected_role.revision,
                    self._request.profile_id,
                )
            )
            cancelled |= was_cancelled
        except Exception:
            return False, cancelled
        exact_role = (
            role is not None
            and role.definition.role == self._expected_role
            and role.definition.status == "PRODUCT"
            and role.approval == self._approval_pin
        )
        exact_restriction_approval = restrictions.role_approval == self._approval_pin
        grant_allowed, was_cancelled = await _drain(
            asyncio.to_thread(current_policy_granted, self._grant_reader, self._policy)
        )
        cancelled |= was_cancelled
        try:
            self._bindings.validate_identity()
        except Exception:
            return False, cancelled
        return bool(
            grant_allowed
            and exact_role
            and exact_restriction_approval
            and restrictions.permits_attempt
            and restrictions.profile_present
            and restrictions.profile_enabled
            and restrictions.profile_id == self._request.profile_id
        ), cancelled

    async def _dispatch(
        self,
        intent: ActionIntent,
        tool_name: str,
        arguments: dict[str, object],
        created_at: datetime,
        cancelled: bool,
    ) -> tuple[DeveloperToolResult, bool]:
        if self._stop_event.is_set() or cancelled:
            action = self._record(intent, "FAILED", created_at)
            return DeveloperToolResult(False, "Task stop is active", action), cancelled
        dispatched_at: datetime | None = None
        try:
            if tool_name == "harness_read_file":
                dispatched_at = self._clock()
                data, was_cancelled = await _drain(
                    asyncio.to_thread(self._files.read_bytes, str(arguments["path"]))
                )
                cancelled |= was_cancelled
                text = _render_read_window(
                    str(arguments["path"]),
                    data.decode("utf-8", errors="strict"),
                    cast(int, arguments.get("start_line", 1)),
                    cast(int, arguments.get("max_lines", _READ_MAX_LINES)),
                )
            elif tool_name == "harness_list_files":
                dispatched_at = self._clock()
                entries, was_cancelled = await _drain(
                    asyncio.to_thread(self._files.list_dir, str(arguments["path"]))
                )
                cancelled |= was_cancelled
                text = _canonical_json(list(entries))
            elif tool_name == "harness_write_file":
                dispatched_at = self._clock()
                content = str(arguments["content"]).encode("utf-8")
                expected_sha256 = arguments.get("expected_sha256")
                if expected_sha256 is not None and not isinstance(expected_sha256, str):
                    raise DeveloperToolError("expected_sha256 is invalid")
                digest, was_cancelled = await _drain(
                    asyncio.to_thread(
                        self._files.write_bytes,
                        str(arguments["path"]),
                        content,
                        expected_sha256=expected_sha256,
                    )
                )
                cancelled |= was_cancelled
                text = f"sha256:{digest}"
            elif tool_name == "harness_replace_in_file":
                dispatched_at = self._clock()
                path = str(arguments["path"])
                expected_sha256 = arguments.get("expected_sha256")
                old_data, was_cancelled = await _drain(
                    asyncio.to_thread(self._files.read_bytes, path)
                )
                cancelled |= was_cancelled
                current_sha256 = hashlib.sha256(old_data).hexdigest()
                if expected_sha256 is not None and expected_sha256 != current_sha256:
                    raise _ReplaceRefused("file does not match expected_sha256; nothing changed")
                old_text = str(arguments["old_text"])
                current_text = old_data.decode("utf-8", errors="strict")
                occurrences = _count_occurrences(current_text, old_text)
                if occurrences != 1:
                    raise _ReplaceRefused(
                        "old_text was not found; nothing changed"
                        if occurrences == 0
                        else f"old_text occurs {occurrences} times; it must occur exactly once;"
                        " nothing changed"
                    )
                updated = current_text.replace(old_text, str(arguments["new_text"]), 1)
                digest, was_cancelled = await _drain(
                    asyncio.to_thread(
                        self._files.write_bytes,
                        path,
                        updated.encode("utf-8"),
                        expected_sha256=current_sha256,
                    )
                )
                cancelled |= was_cancelled
                text = f"replaced 1 occurrence in {path}; sha256:{digest}"
            elif tool_name == "harness_mkdir":
                dispatched_at = self._clock()
                _, was_cancelled = await _drain(
                    asyncio.to_thread(self._files.mkdir, str(arguments["path"]))
                )
                cancelled |= was_cancelled
                text = "directory created"
            elif tool_name == "harness_run_command":
                text, was_cancelled, outcome, ambiguous, dispatched_at = await self._run_command(
                    str(arguments["command_id"])
                )
                cancelled |= was_cancelled
                finished = self._record(intent, outcome, created_at, dispatched_at)
                return (
                    DeveloperToolResult(outcome == "SUCCEEDED", text, finished, ambiguous),
                    cancelled,
                )
            else:
                raise DeveloperToolError("unsupported Developer tool")
        except _ReplaceRefused as refusal:
            action = self._record(intent, "FAILED", created_at, dispatched_at)
            return DeveloperToolResult(False, str(refusal), action), cancelled
        except WorkspaceFileIOError:
            outcome = (
                "UNKNOWN"
                if tool_name in {"harness_write_file", "harness_replace_in_file", "harness_mkdir"}
                else "FAILED"
            )
            action = self._record(intent, outcome, created_at, dispatched_at)
            return (
                DeveloperToolResult(
                    False, "workspace operation failed safely", action, outcome == "UNKNOWN"
                ),
                cancelled,
            )
        except WorkspaceFileError as error:
            action = self._record(intent, "FAILED", created_at, dispatched_at)
            message = "workspace operation failed"
            if isinstance(error, WorkspaceFileConflict):
                message = "workspace content changed; compare-and-swap failed"
            elif isinstance(error, WorkspaceFileDenied):
                message = "workspace operation is denied"
            elif isinstance(error, WorkspaceFileLimit):
                message = "workspace operation exceeded a limit"
            return DeveloperToolResult(False, message, action), cancelled
        except UnicodeDecodeError:
            action = self._record(intent, "FAILED", created_at, dispatched_at)
            return DeveloperToolResult(False, "file is not valid UTF-8 text", action), cancelled
        except Exception:
            outcome = "UNKNOWN" if tool_name == "harness_run_command" else "FAILED"
            action = self._record(intent, outcome, created_at, dispatched_at)
            return (
                DeveloperToolResult(
                    False, "workspace operation failed", action, outcome == "UNKNOWN"
                ),
                cancelled,
            )
        action = self._record(intent, "SUCCEEDED", created_at, dispatched_at)
        return DeveloperToolResult(True, text, action), cancelled

    async def _run_command(self, command_id: str) -> tuple[str, bool, str, bool, datetime | None]:
        if self._command_runner is None:
            return "command runner unavailable", False, "FAILED", False, None
        try:
            root, cancelled = await _drain(asyncio.to_thread(self._create_snapshot))
        except Exception:
            return "command input could not be prepared", False, "FAILED", False, None
        if cancelled:
            await _drain(asyncio.to_thread(_cleanup_snapshot, root))
            return "command was cancelled before dispatch", True, "FAILED", False, None
        # Snapshot preparation awaits filesystem work. Approval can be revoked while that
        # copy is being built, so check the live catalog and stop signal at the final
        # boundary before invoking the configured runner.
        live_allowed, was_cancelled = await self._live_permits()
        cancelled |= was_cancelled
        if not live_allowed or cancelled or self._stop_event.is_set():
            await _drain(asyncio.to_thread(_cleanup_snapshot, root))
            return "action denied before command dispatch", cancelled, "FAILED", False, None
        dispatched_at = self._clock()
        try:
            result, command_cancelled = await _drain(self._command_runner.run(command_id, root))
            cancelled |= command_cancelled
            if not result.contained:
                outcome = "UNKNOWN"
                ambiguous = True
            elif result.timed_out or result.exit_code != 0:
                outcome = "FAILED"
                ambiguous = False
            else:
                outcome = "SUCCEEDED"
                ambiguous = False
            text = _decode_command_output(result)
        except Exception:
            outcome = "UNKNOWN"
            ambiguous = True
            text = "command outcome is unknown and requires reconciliation"
        except asyncio.CancelledError:
            outcome = "UNKNOWN"
            ambiguous = True
            text = "command outcome is unknown and requires reconciliation"
        finally:
            _, cleanup_cancelled = await _drain(asyncio.to_thread(_cleanup_snapshot, root))
            cancelled |= cleanup_cancelled
        return text, cancelled, outcome, ambiguous, dispatched_at

    def _create_snapshot(self) -> Path:
        root = Path(tempfile.mkdtemp(prefix="harness-command-input-", dir=str(self._bindings.root)))
        try:
            count = 0
            total_bytes = 0

            def copy_directory(relative: str, destination: Path, depth: int) -> None:
                nonlocal count, total_bytes
                if depth > _MAX_COPY_DEPTH:
                    raise DeveloperToolError("readable workspace exceeds command snapshot depth")
                for name in self._files.list_dir(relative):
                    if name in (".", "..") or "/" in name or "\\" in name or "\x00" in name:
                        raise DeveloperToolError("workspace entry cannot be copied safely")
                    count += 1
                    if count > _MAX_COPY_ENTRIES:
                        raise DeveloperToolError(
                            "readable workspace exceeds command snapshot entries"
                        )
                    child = name if relative == "." else f"{relative}/{name}"
                    target = destination / name
                    try:
                        self._files.list_dir(child)
                    except WorkspaceFileDenied:
                        payload = self._files.read_bytes(child)
                        total_bytes += len(payload)
                        if total_bytes > _MAX_COPY_BYTES:
                            raise DeveloperToolError(
                                "readable workspace exceeds command snapshot bytes"
                            )
                        fd = os.open(
                            target,
                            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | os.O_NOFOLLOW,
                            0o400,
                        )
                        try:
                            _write_all(fd, payload)
                            os.fchmod(fd, 0o444)
                        finally:
                            os.close(fd)
                    else:
                        target.mkdir(mode=0o700)
                        copy_directory(child, target, depth + 1)
                        target.chmod(0o555)

            copy_directory(".", root, 0)
            return root
        except BaseException:
            _cleanup_snapshot(root)
            raise

    def _record(
        self,
        intent: ActionIntent,
        outcome: str,
        created_at: datetime,
        dispatched_at: datetime | None = None,
    ) -> ActionRecord:
        finished_at = self._clock()
        if finished_at < created_at:
            finished_at = created_at
        if dispatched_at is not None and finished_at < dispatched_at:
            finished_at = dispatched_at
        return ActionRecord(
            intent=intent,
            outcome=outcome,  # type: ignore[arg-type]
            created_at=created_at,
            updated_at=finished_at,
            dispatched_at=dispatched_at,
            finished_at=finished_at if outcome != "PLANNED" else None,
        )


def _normalize_arguments(tool_name: str, arguments: object) -> dict[str, object]:
    if not isinstance(arguments, dict) or any(not isinstance(key, str) for key in arguments):
        raise DeveloperToolError("invalid Developer tool arguments")
    fields: dict[str, tuple[set[str], set[str]]] = {
        "harness_list_files": ({"path"}, set()),
        "harness_read_file": ({"start_line", "max_lines"}, {"path"}),
        "harness_write_file": ({"expected_sha256"}, {"path", "content"}),
        "harness_replace_in_file": (
            {"expected_sha256"},
            {"path", "old_text", "new_text"},
        ),
        "harness_mkdir": (set(), {"path"}),
        "harness_run_command": (set(), {"command_id"}),
    }
    definition = fields.get(tool_name)
    if definition is None:
        raise DeveloperToolError("unsupported Developer tool")
    optional, required = definition
    keys = set(arguments)
    if not required.issubset(keys) or not keys.issubset(required | optional):
        raise DeveloperToolError("invalid Developer tool arguments")
    result = dict(arguments)
    if tool_name == "harness_list_files" and "path" not in result:
        result["path"] = "."
    for key in ("start_line", "max_lines"):
        if key in result and result[key] is None:
            del result[key]
    for key, value in result.items():
        if key in {"start_line", "max_lines"}:
            limit = _READ_MAX_LINES if key == "max_lines" else 1_000_000_000
            if type(value) is not int or not 1 <= value <= limit:
                raise DeveloperToolError("invalid Developer tool arguments")
        elif key == "expected_sha256":
            if value is not None and (
                not isinstance(value, str)
                or len(value) != 64
                or any(character not in "0123456789abcdef" for character in value)
            ):
                raise DeveloperToolError("invalid Developer tool arguments")
        elif not isinstance(value, str):
            raise DeveloperToolError("invalid Developer tool arguments")
        else:
            try:
                encoded = value.encode("utf-8")
            except UnicodeEncodeError:
                raise DeveloperToolError("invalid Developer tool arguments") from None
            if key == "old_text" and not encoded:
                raise DeveloperToolError("invalid Developer tool arguments")
            large = key in {"content", "old_text", "new_text"}
            if len(encoded) > (_MAX_TOOL_CONTENT_BYTES if large else 4096):
                raise DeveloperToolError("Developer tool argument exceeds its size limit")
    return result


class _ReplaceRefused(Exception):
    """An exact replacement did not apply; the message is safe to show to the model."""


def _count_occurrences(text: str, needle: str) -> int:
    """Count occurrences including overlapping ones, so an ambiguous match is never missed."""
    count = 0
    index = text.find(needle)
    while index != -1:
        count += 1
        index = text.find(needle, index + 1)
    return count


def _render_read_window(path: str, text: str, start_line: int, max_lines: int) -> str:
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    total = len(lines)
    selected: list[str] = []
    used = 0
    truncated_line = False
    for line in lines[start_line - 1 : start_line - 1 + max_lines]:
        size = len(line.encode("utf-8")) + 1
        if used + size > _READ_MAX_BYTES:
            if not selected:
                line = line.encode("utf-8")[:_READ_MAX_BYTES].decode("utf-8", errors="ignore")
                selected.append(line)
                truncated_line = True
            break
        selected.append(line)
        used += size
    if not selected:
        if total == 0:
            status = "empty file"
        else:
            status = f"no lines at start_line {start_line}; file has {total} lines"
        return f"{path}: {status}"
    last = start_line + len(selected) - 1
    if truncated_line:
        status = f"line {start_line} is longer than the window and was cut"
    elif last < total:
        status = f"more lines follow; next start_line is {last + 1}"
    else:
        status = "end of file"
    header = f"{path}: lines {start_line}-{last} of {total} total ({status})"
    return header + "\n" + "\n".join(selected)


def _validate_call_id(call_id: str) -> None:
    if (
        not isinstance(call_id, str)
        or not call_id
        or len(call_id.encode("utf-8", "surrogatepass")) > _MAX_CALL_ID_BYTES
        or not call_id.isascii()
        or any(ord(character) < 0x21 for character in call_id)
    ):
        raise DeveloperToolError("call ID is invalid")


async def _drain[T](awaitable: Awaitable[T]) -> tuple[T, bool]:
    task = asyncio.ensure_future(awaitable)
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
    return task.result(), cancelled


def _canonical_json(value: object) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=True,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        )
    except (TypeError, ValueError, RecursionError):
        raise DeveloperToolError("tool data is outside the supported JSON boundary") from None


def _policy_object_without_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("policy JSON contains a duplicate key")
        result[key] = value
    return result


def _reject_policy_constant(value: str) -> object:
    raise ValueError(f"unsupported JSON constant: {value}")


def _policy_object(value: object, expected: set[str], label: str) -> dict[str, object]:
    if type(value) is not dict:
        raise ValueError(f"{label} must be an object")
    result = cast(dict[str, object], value)
    if set(result) != expected:
        raise ValueError(f"{label} fields are invalid")
    return result


def _policy_string(value: object, label: str) -> str:
    if type(value) is not str:
        raise ValueError(f"{label} must be a string")
    return value


def _policy_string_tuple(value: object, label: str) -> tuple[str, ...]:
    if type(value) is not list or any(type(item) is not str for item in value):
        raise ValueError(f"{label} must be an array of strings")
    return tuple(cast(list[str], value))


def _developer_protected_write(path: str) -> bool:
    protected_exact = {
        "azure-pipelines.yml",
        "bitbucket-pipelines.yml",
        "build.gradle",
        "build.gradle.kts",
        "cargo.lock",
        "cargo.toml",
        "composer.json",
        "composer.lock",
        ".gitattributes",
        ".gitignore",
        ".gitmodules",
        "gemfile",
        "gemfile.lock",
        "go.mod",
        "go.sum",
        "gradle.lockfile",
        "jenkinsfile",
        "npm-shrinkwrap.json",
        "package-lock.json",
        "package.json",
        "pipfile",
        "pipfile.lock",
        "pnpm-lock.yaml",
        "poetry.lock",
        "pyproject.toml",
        "requirements.txt",
        "setup.cfg",
        "setup.py",
        "tox.ini",
        "travis.yml",
        "uv.lock",
        "yarn.lock",
    }
    protected_dirs = {".circleci", ".devcontainer", ".github"}
    for component in path.lower().split("/"):
        if (
            component in protected_exact
            or component in protected_dirs
            or component == ".gitlab-ci.yml"
            or component.startswith("dockerfile")
            or (component.startswith("compose") and component.endswith((".yml", ".yaml")))
            or (component.startswith("requirements") and component.endswith(".txt"))
            or component.startswith("build.gradle")
            or component.endswith((".csproj", ".props", ".targets"))
            or component == "packages.lock.json"
        ):
            return True
    return False


def _decode_command_output(result: CommandResult) -> str:
    stdout = result.stdout.decode("utf-8", errors="replace")
    stderr = result.stderr.decode("utf-8", errors="replace")
    data = f"stdout:\n{stdout}\nstderr:\n{stderr}"
    if result.stdout_truncated or result.stderr_truncated:
        data += "\noutput truncated by command policy"
    return data


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise OSError("short write")
        view = view[written:]


def _cleanup_snapshot(root: Path) -> None:
    """Remove a generated command copy, including its deliberately read-only dirs."""
    try:
        for current, directories, _ in os.walk(root, topdown=False, followlinks=False):
            for name in directories:
                path = Path(current) / name
                if not path.is_symlink():
                    path.chmod(0o700)
        root.chmod(0o700)
        shutil.rmtree(root)
    except FileNotFoundError:
        return


__all__ = ["DeveloperToolError", "DeveloperToolPolicy", "DeveloperToolResult", "DeveloperTools"]
