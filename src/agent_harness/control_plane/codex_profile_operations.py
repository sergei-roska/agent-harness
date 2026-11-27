"""Supported Codex account operations behind the Product API (M2-U2).

Each action acts on one catalog Codex profile:

* `observe` reconciles the local credential record with auth.json metadata under the profile lock.
* `verify` runs the non-turn authentication check through an injected verifier factory. Without a
  factory the action is refused, so no provider process starts by default. The rate-limit snapshot
  that check already reads is stored as the profile's latest quota observation.
* `login` only reports the exact terminal command through an injected login port. It never starts a
  process; the owner runs the command in a terminal.
* `create` adds a catalog profile that is disabled, with credit use off and no account hash, plus an
  empty Harness-owned home and an ABSENT credential record. It starts nothing and returns the login
  command. The account is learned later by observe and verify, never accepted from the client.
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

from agent_harness.contracts.common import Name, OpaqueId
from agent_harness.contracts.configuration import AccountProfile
from agent_harness.control_plane.codex_profile_commands import (
    VerifierFactory,
    ensure_credential_record,
)
from agent_harness.control_plane.codex_profile_status import login_command
from agent_harness.control_plane.codex_quota_observation import (
    observed_billing_of,
    observed_version_of,
    record_check_observation,
)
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
    remove_auth_file,
)
from agent_harness.state.product_catalog import CatalogProfile, ProductCatalogConflict

_ID = TypeAdapter(OpaqueId)
_NAME = TypeAdapter(Name)
_NOT_FOUND: Final = "The Codex profile is not in the catalog."
_INVALID_ID: Final = (
    "The profile ID must be 1 to 64 characters: lowercase letters and digits, "
    "separated by single '.', '_' or '-'."
)
_INVALID_NAME: Final = "The display name must be 1 to 128 characters and not blank."
_EXISTS: Final = "A profile or its home already exists for this ID. Nothing was changed."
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


def _new_profile_id(value: object) -> str:
    try:
        return _ID.validate_python(value, strict=True)
    except (ValidationError, TypeError):
        _refuse(400, "invalid_profile_id", _INVALID_ID)


def _display_name(value: object) -> str:
    try:
        return _NAME.validate_python(value, strict=True)
    except (ValidationError, TypeError):
        _refuse(400, "invalid_display_name", _INVALID_NAME)


def _home_exists(profiles_root: Path, profile_id: str) -> bool:
    path = profiles_root / profile_id
    return path.exists() or path.is_symlink()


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
                observed_version = observed_version_of(verifier)
                observed_billing = observed_billing_of(verifier)
            return {
                "profile_id": profile_id,
                "action": "verify",
                "outcome": result.outcome,
                "credential": _credential(result.state, result.reason_code, result.revision),
                "quota_observation_recorded": recorded,
                "observed_cli_version": observed_version,
                "observed_billing": observed_billing,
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

    def create(self, profile_id: object, display_name: object) -> dict[str, Any]:
        """Create a disabled Codex profile; nothing is logged in and no process starts.

        The catalog row is written first with compare-and-set, so concurrent creates have one
        winner and the loser changes nothing. The home and the ABSENT record follow. If that step
        fails, the disabled row remains and `observe` completes the home, as it does for any profile
        whose record is missing.
        """
        try:
            valid_id = _new_profile_id(profile_id)
            name = _display_name(display_name)
            root, binary = self._creation_settings()
            instruction = self._login_port.instruction(
                valid_id, login_command(root, binary, valid_id)
            )
            if instruction.process_started:
                _refuse(503, "codex_login_unavailable", "Login must be run in a terminal.")
            if self._catalog.get_profile(valid_id) is not None or _home_exists(root, valid_id):
                _refuse(409, "profile_exists", _EXISTS)
            record = CatalogProfile(
                settings_revision=1,
                profile=AccountProfile(
                    profile_id=valid_id, revision=1, name=name, provider_id=PROVIDER_ID
                ),
                profiles_root_ref=str(root),
                enabled=False,
                allow_credit_use=False,
                account_id_sha256=None,
            )
            try:
                self._catalog.put_profile(record, None)
            except ProductCatalogConflict:
                _refuse(409, "profile_exists", _EXISTS)
            ensure_credential_record(root, valid_id)
            stored = CodexCredentialStore.open_existing(root / valid_id, valid_id).read()
            return {
                "profile_id": valid_id,
                "display_name": name,
                "action": "create",
                "outcome": "CREATED",
                "enabled": False,
                "allow_credit_use": False,
                "credential": _credential(stored.state, stored.reason_code, stored.revision),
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

    def remove(self, profile_id: str) -> dict[str, Any]:
        """Retire one profile before attempting safe local auth-file removal."""
        try:
            _, root = self._context(profile_id, allow_retired=True)
            self._refuse_active_owner()
            with self._locked(root, profile_id):
                self._refuse_active_owner()
                current = self._profile(profile_id, allow_retired=True)
                if not current.retired:
                    current = self._update(current, enabled=False, retired=True)
                try:
                    store = CodexCredentialStore.open_existing(root / profile_id, profile_id)
                    record = store.read()
                    if record.state == "ELIGIBLE":
                        store.transition(
                            expected_revision=record.revision,
                            to_state="QUARANTINED",
                            reason_code="LOCAL_REMOVAL_REQUESTED",
                            auth_file_identity=record.auth_file_identity,
                        )
                except CredentialRecordMissingError:
                    pass
                except Exception:
                    return _removal_result(profile_id, "INCOMPLETE", "UNKNOWN")
                try:
                    remove_auth_file(root, profile_id)
                except (CodexProfileHomeError, OSError, ValueError):
                    return _removal_result(profile_id, "INCOMPLETE", "UNKNOWN")
            return _removal_result(profile_id, "REMOVED", "ABSENT")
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

    def _profile(self, profile_id: str, *, allow_retired: bool = False) -> CatalogProfile:
        try:
            valid_id = _ID.validate_python(profile_id, strict=True)
        except (ValidationError, TypeError):
            _refuse(404, "profile_not_found", _NOT_FOUND)
        item = self._catalog.get_profile(valid_id)
        if item is None or item.profile.provider_id != PROVIDER_ID:
            _refuse(404, "profile_not_found", _NOT_FOUND)
        if item.retired and not allow_retired:
            _refuse(409, "profile_retired", "The Codex profile has been retired.")
        return item

    def _creation_settings(self) -> tuple[Path, Path]:
        root = self._profiles_root
        binary = self._codex_binary
        if root is None or binary is None:
            _refuse(
                503,
                "codex_runtime_unavailable",
                "The provider runtime or the pinned Codex binary is not configured.",
            )
        if root.is_symlink() or not root.is_dir():
            _refuse(503, "codex_runtime_unavailable", "The profiles root is not a directory.")
        return root, binary

    def _context(
        self, profile_id: str, *, allow_retired: bool = False
    ) -> tuple[CatalogProfile, Path]:
        item = self._profile(profile_id, allow_retired=allow_retired)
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

    def _update(self, current: CatalogProfile, **changes: Any) -> CatalogProfile:
        updated = current.model_copy(
            update={**changes, "settings_revision": current.settings_revision + 1}
        )
        self._catalog.put_profile(updated, current.settings_revision)
        return updated


def _disabled_result(profile_id: str, outcome: str) -> dict[str, Any]:
    return {"profile_id": profile_id, "action": "disable", "outcome": outcome, "enabled": False}


def _enabled_result(profile_id: str, outcome: str) -> dict[str, Any]:
    return {"profile_id": profile_id, "action": "enable", "outcome": outcome, "enabled": True}


def _removal_result(profile_id: str, outcome: str, auth_file: str) -> dict[str, Any]:
    return {
        "profile_id": profile_id,
        "action": "remove",
        "outcome": outcome,
        "retired": True,
        "enabled": False,
        "local_auth_file": auth_file,
        "provider_revocation": "NOT_PERFORMED",
    }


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
