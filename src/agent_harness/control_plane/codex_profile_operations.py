"""Supported Codex account operations behind the Product API (M2-U2).

Each action acts on one catalog Codex profile:

* `observe` reconciles the local credential record with auth.json metadata under the profile lock.
* `verify` runs the non-turn authentication check through an injected verifier factory. Without a
  factory the action is refused, so no provider process starts by default. The rate-limit snapshot
  that check already reads is stored as the profile's latest quota observation.
* `login` only reports the exact terminal command through an injected login port. It never starts a
  process; the owner runs the command in a terminal.
* `disable` sets the catalog profile to disabled with compare-and-set. It is refused while the
  profile lock is held (a running Task or check), while the Product Runtime owner is active, or
  while a changed auth file is not yet reconciled.
* `enable` sets a disabled profile back to enabled with compare-and-set. It is refused unless the
  credential record is ELIGIBLE, and it never changes credit use.
* `credit_use` can only turn credit use off. Enabling it is refused because the Spending Guard that
  would enforce it is not implemented (MASTER_PLAN M2-02).

Responses and refusals carry fixed codes only. No auth.json bytes, tokens, account identifiers or
paths beyond the profiles root shown by the status endpoint are returned.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, NoReturn, Protocol

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts.common import OpaqueId
from agent_harness.control_plane.codex_profile_commands import (
    VerifierFactory,
    ensure_credential_record,
)
from agent_harness.control_plane.codex_profile_status import login_command
from agent_harness.control_plane.codex_quota_observation import record_check_observation
from agent_harness.providers.codex.credential_eligibility import (
    CredentialRefusal,
    observe_auth_file,
    verify_authentication,
)
from agent_harness.providers.codex.credential_store import (
    CodexCredentialStore,
    CredentialRecordMissingError,
)
from agent_harness.providers.codex.identity import PROVIDER_ID
from agent_harness.providers.codex.launch import (
    ProfileBusy,
    ProfileLock,
    acquire_profile_lock_only,
)
from agent_harness.providers.codex.profile_home import (
    CodexProfileHomeError,
    inspect_auth_file_identity,
    prepare_profile_home,
)
from agent_harness.state.product_catalog import CatalogProfile, ProductCatalogConflict

_ID = TypeAdapter(OpaqueId)
_NOT_FOUND: Final = "The Codex profile is not in the catalog."
_NOT_ELIGIBLE: Final = "The credential is not ELIGIBLE. Run observe, then check the login."
_ACTIVE_OWNER_STATES: Final[frozenset[str]] = frozenset(
    {"STARTING", "RUNNING", "STOPPING", "RECOVERY_REQUIRED"}
)
_UNRESOLVED_CHANGE_REASONS: Final[frozenset[str]] = frozenset(
    {"AUTH_FILE_CHANGED", "AUTH_FILE_UNSAFE", "AUTH_FILE_MISSING"}
)


class CodexProfileOperationRefused(Exception):
    """A refusal with an HTTP status, a fixed code and a fixed message."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class CodexLoginInstruction:
    command: str
    process_started: bool


class CodexLoginPort(Protocol):
    """Login port: describes how the owner logs in. It must not start a process."""

    def instruction(self, profile_id: str, command: str) -> CodexLoginInstruction: ...


class TerminalCommandLoginPort:
    """Production login port: reports the exact terminal command and starts nothing."""

    def instruction(self, profile_id: str, command: str) -> CodexLoginInstruction:
        del profile_id
        return CodexLoginInstruction(command=command, process_started=False)


class _ProfileCatalog(Protocol):
    def get_profile(self, profile_id: str) -> CatalogProfile | None: ...

    def put_profile(
        self, record: CatalogProfile, expected_settings_revision: int | None
    ) -> object: ...


class _RuntimeHeadReader(Protocol):
    def get_head(self) -> Any: ...


def _refuse(status: int, code: str, message: str) -> NoReturn:
    raise CodexProfileOperationRefused(status, code, message)


def _failure(error: BaseException) -> CodexProfileOperationRefused:
    """Map a storage or credential failure to a refusal; the mapping never carries paths."""
    if isinstance(error, CredentialRefusal):
        return CodexProfileOperationRefused(
            409, error.code, f"The credential record refused this operation ({error.code})."
        )
    if isinstance(error, ProductCatalogConflict):
        return CodexProfileOperationRefused(
            409, "profile_changed", "The profile changed. Read it again before retrying."
        )
    return CodexProfileOperationRefused(
        503, "codex_profile_unavailable", "The Codex profile records are unavailable."
    )


def _credential(state: str, reason_code: str, revision: int) -> dict[str, Any]:
    return {"state": state, "reason_code": reason_code, "revision": revision}


def _unresolved_credential_change(profiles_root: Path, profile_id: str) -> bool:
    """True when a changed or missing auth file is not yet reconciled (called under the lock)."""
    try:
        record = CodexCredentialStore.open_existing(profiles_root / profile_id, profile_id).read()
    except CredentialRecordMissingError:
        return False
    if record.state == "QUARANTINED":
        return record.reason_code in _UNRESOLVED_CHANGE_REASONS
    if record.state == "ELIGIBLE":
        try:
            observed = inspect_auth_file_identity(prepare_profile_home(profiles_root, profile_id))
        except (CodexProfileHomeError, OSError):
            return True
        return observed != record.auth_file_identity
    return False


class CodexProfileOperations:
    """Request-scoped account operations; it keeps no state between requests."""

    def __init__(
        self,
        resources: Any,
        *,
        runtime_head_reader: _RuntimeHeadReader | None,
        verifier_factory: VerifierFactory | None,
        login_port: CodexLoginPort,
    ) -> None:
        self._catalog: _ProfileCatalog = resources.catalog
        settings = getattr(
            getattr(resources, "provider_runtime_observation", None), "settings", None
        )
        self._profiles_root: Path | None = getattr(settings, "profiles_root", None)
        self._codex_binary: Path | None = getattr(settings, "codex_binary", None)
        self._runtime_head_reader = runtime_head_reader
        self._verifier_factory = verifier_factory
        self._login_port = login_port

    def observe(self, profile_id: str) -> dict[str, Any]:
        try:
            _, root = self._context(profile_id)
            with self._locked(root, profile_id) as lock:
                ensure_credential_record(root, profile_id)
                record = observe_auth_file(root, profile_id, lock)
            return {
                "profile_id": profile_id,
                "action": "observe",
                "outcome": "OK",
                "credential": _credential(record.state, record.reason_code, record.revision),
            }
        except CodexProfileOperationRefused:
            raise
        except Exception as error:
            raise _failure(error) from None

    def verify(self, profile_id: str) -> dict[str, Any]:
        factory = self._verifier_factory
        try:
            item, root = self._context(profile_id)
            if factory is None:
                _refuse(503, "codex_check_unavailable", "The login check is not composed here.")
            with self._locked(root, profile_id) as lock:
                verifier = factory(root, profile_id, lock)
                result = asyncio.run(
                    verify_authentication(
                        root,
                        profile_id,
                        lock,
                        verifier,
                        expected_account_id_sha256=item.account_id_sha256,
                    )
                )
                recorded = record_check_observation(root / profile_id, verifier)
            return {
                "profile_id": profile_id,
                "action": "verify",
                "outcome": result.outcome,
                "credential": _credential(result.state, result.reason_code, result.revision),
                "quota_observation_recorded": recorded,
            }
        except CodexProfileOperationRefused:
            raise
        except Exception as error:
            raise _failure(error) from None

    def login(self, profile_id: str) -> dict[str, Any]:
        try:
            _, root = self._context(profile_id)
            binary = self._codex_binary
            if binary is None:
                _refuse(
                    503, "codex_runtime_unavailable", "The pinned Codex binary is not configured."
                )
            instruction = self._login_port.instruction(
                profile_id, login_command(root, binary, profile_id)
            )
            if instruction.process_started:
                _refuse(503, "codex_login_unavailable", "Login must be run in a terminal.")
            return {
                "profile_id": profile_id,
                "action": "login",
                "mode": "TERMINAL_COMMAND",
                "command": instruction.command,
                "process_started": False,
            }
        except CodexProfileOperationRefused:
            raise
        except Exception as error:
            raise _failure(error) from None

    def disable(self, profile_id: str) -> dict[str, Any]:
        try:
            item, root = self._context(profile_id)
            if not item.enabled:
                return _disabled_result(profile_id, "NO_CHANGE")
            self._refuse_active_owner()
            with self._locked(root, profile_id):
                if _unresolved_credential_change(root, profile_id):
                    _refuse(
                        409,
                        "credential_changed_unresolved",
                        "The auth file changed or is unsafe. Fix it, then run observe.",
                    )
                current = self._profile(profile_id)
                if not current.enabled:
                    return _disabled_result(profile_id, "NO_CHANGE")
                self._update(current, enabled=False)
            return _disabled_result(profile_id, "OK")
        except CodexProfileOperationRefused:
            raise
        except Exception as error:
            raise _failure(error) from None

    def enable(self, profile_id: str) -> dict[str, Any]:
        """Re-enable a disabled profile. Only `enabled` changes: credit use is never touched."""
        try:
            item, root = self._context(profile_id)
            if item.enabled:
                return _enabled_result(profile_id, "NO_CHANGE")
            self._refuse_active_owner()
            with self._locked(root, profile_id):
                if _unresolved_credential_change(root, profile_id):
                    _refuse(
                        409,
                        "credential_changed_unresolved",
                        "The auth file changed or is unsafe. Fix it, then run observe.",
                    )
                _require_eligible(root, profile_id)
                current = self._profile(profile_id)
                if current.enabled:
                    return _enabled_result(profile_id, "NO_CHANGE")
                self._update(current, enabled=True)
            return _enabled_result(profile_id, "OK")
        except CodexProfileOperationRefused:
            raise
        except Exception as error:
            raise _failure(error) from None

    def set_credit_use(self, profile_id: str, allowed: bool) -> dict[str, Any]:
        try:
            item = self._profile(profile_id)
            if allowed:
                # Enabling needs an enforced Spending Guard (MASTER_PLAN M2-02). Until it exists the
                # switch stays off; turning it off is always allowed.
                _refuse(
                    409,
                    "credit_use_unsupported",
                    "Credit use cannot be enabled: the Spending Guard is not built.",
                )
            if not item.allow_credit_use:
                outcome = "NO_CHANGE"
            else:
                self._update(item, allow_credit_use=False)
                outcome = "OK"
            return {
                "profile_id": profile_id,
                "action": "credit_use",
                "outcome": outcome,
                "allow_credit_use": False,
            }
        except CodexProfileOperationRefused:
            raise
        except Exception as error:
            raise _failure(error) from None

    def _profile(self, profile_id: str) -> CatalogProfile:
        try:
            valid_id = _ID.validate_python(profile_id, strict=True)
        except (ValidationError, TypeError):
            _refuse(404, "profile_not_found", _NOT_FOUND)
        item = self._catalog.get_profile(valid_id)
        if item is None or item.profile.provider_id != PROVIDER_ID:
            _refuse(404, "profile_not_found", _NOT_FOUND)
        return item

    def _context(self, profile_id: str) -> tuple[CatalogProfile, Path]:
        item = self._profile(profile_id)
        root = self._profiles_root
        if root is None:
            _refuse(503, "codex_runtime_unavailable", "The provider runtime is not configured.")
        if item.profiles_root_ref != str(root):
            _refuse(
                409, "PROFILE_ROOT_MISMATCH", "The profile is bound to a different profiles root."
            )
        return item, root

    @contextmanager
    def _locked(self, root: Path, profile_id: str) -> Iterator[ProfileLock]:
        try:
            lock = acquire_profile_lock_only(root, profile_id)
        except (CodexProfileHomeError, OSError, ValueError) as error:
            raise _failure(error) from None
        if isinstance(lock, ProfileBusy):
            _refuse(409, "profile_in_use", "The profile is in use by a running Task or check.")
        try:
            yield lock
        finally:
            lock.release()

    def _refuse_active_owner(self) -> None:
        reader = self._runtime_head_reader
        if reader is None:
            _refuse(
                503,
                "runtime_status_unavailable",
                "The Product Runtime status is unavailable, so the profile cannot be changed.",
            )
        owner = reader.get_head().owner
        if owner is not None and owner.state in _ACTIVE_OWNER_STATES:
            _refuse(
                409,
                "runtime_owner_active",
                "The Product Runtime owner is active. Stop it before changing this profile.",
            )

    def _update(self, current: CatalogProfile, **changes: Any) -> None:
        updated = current.model_copy(
            update={**changes, "settings_revision": current.settings_revision + 1}
        )
        self._catalog.put_profile(updated, current.settings_revision)


def _disabled_result(profile_id: str, outcome: str) -> dict[str, Any]:
    return {"profile_id": profile_id, "action": "disable", "outcome": outcome, "enabled": False}


def _enabled_result(profile_id: str, outcome: str) -> dict[str, Any]:
    return {"profile_id": profile_id, "action": "enable", "outcome": outcome, "enabled": True}


def _require_eligible(profiles_root: Path, profile_id: str) -> None:
    """Refuse re-enabling unless the credential record is ELIGIBLE (called under the lock)."""
    try:
        state = (
            CodexCredentialStore.open_existing(profiles_root / profile_id, profile_id).read().state
        )
    except CredentialRecordMissingError:
        state = None
    if state != "ELIGIBLE":
        _refuse(409, "credential_not_eligible", _NOT_ELIGIBLE)


__all__ = [
    "CodexLoginInstruction",
    "CodexLoginPort",
    "CodexProfileOperationRefused",
    "CodexProfileOperations",
    "TerminalCommandLoginPort",
]
