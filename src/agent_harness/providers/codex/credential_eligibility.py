"""Codex credential eligibility gate and authentication-verification transition.

Implements the local, offline part of docs/CODEX_SECRET_PROVISIONING_PROTOCOL.md:

* `require_eligible_credential` / `confirm_launch_identity` are the per-use Task and quota
  gate. They allow use only from ELIGIBLE with the same pinned auth-file metadata identity
  and refuse every other state before any process is spawned.
* `verify_authentication` is the authentication-verification transition behind an injected
  verifier port. It never starts a process itself and never reads auth.json.
* `reconcile_own_refresh` accepts a token refresh made by the Harness's own child while it
  held the profile lock (ELIGIBLE -> ELIGIBLE, PROVIDER_REFRESH_OBSERVED).
* `observe_auth_file` is the explicit local observation/recovery operation that moves a
  profile between ABSENT, PRESENT_UNVERIFIED and QUARANTINED.

Refusals carry a fixed code and the opaque profile ID only: no paths, identities, account
data, provider output or credential bytes.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, Protocol

from agent_harness.providers.codex.credential_store import (
    CodexCredentialStore,
    CredentialEligibilityRecord,
    CredentialProfileMismatchError,
    CredentialRecordMissingError,
    CredentialRevisionConflict,
    CredentialState,
    CredentialTransitionError,
)
from agent_harness.providers.codex.launch import ProfileLock
from agent_harness.providers.codex.profile_home import (
    CodexAuthFileIdentity,
    CodexProfileHomeError,
    CodexProfileLayout,
    inspect_auth_file_identity,
    prepare_profile_home,
)
from agent_harness.state.interfaces import (
    StorageCorruptionError,
    StorageError,
    UnsupportedStorageFormat,
)

CredentialOperation = Literal["TASK", "QUOTA"]

REFUSAL_CODES: Final[frozenset[str]] = frozenset(
    {
        "RECORD_MISSING",
        "RECORD_CORRUPT",
        "STORE_UNAVAILABLE",
        "PROFILE_MISMATCH",
        "REVISION_CONFLICT",
        "STATE_ABSENT",
        "STATE_PRESENT_UNVERIFIED",
        "STATE_QUARANTINED",
        "STATE_ELIGIBLE",
        "AUTH_FILE_MISSING",
        "AUTH_FILE_CHANGED",
        "AUTH_FILE_UNSAFE",
        "LOCK_NOT_HELD",
        "TRANSITION_REFUSED",
    }
)

VerificationOutcome = Literal[
    "SUCCESS",
    "UNAUTHORIZED",
    "MALFORMED",
    "BILLING_UNKNOWN",
    "AMBIGUOUS",
    "FAILED",
    "UNSUPPORTED",
]
_VERIFIER_OUTCOMES: Final[frozenset[str]] = frozenset(
    {
        "SUCCESS",
        "UNAUTHORIZED",
        "MALFORMED",
        "BILLING_UNKNOWN",
        "AMBIGUOUS",
        "FAILED",
        "UNSUPPORTED",
    }
)
_QUARANTINE_REASON: Final[dict[str, str]] = {
    "UNAUTHORIZED": "VERIFICATION_UNAUTHORIZED",
    "MALFORMED": "VERIFICATION_MALFORMED",
    "BILLING_UNKNOWN": "VERIFICATION_BILLING_UNKNOWN",
    "AMBIGUOUS": "VERIFICATION_AMBIGUOUS",
}


class CredentialRefusal(Exception):
    """Base of the typed refusals. The message is the fixed code; nothing else is exposed."""

    def __init__(self, code: str, profile_id: str, state: str | None = None) -> None:
        if code not in REFUSAL_CODES:
            code = "STORE_UNAVAILABLE"
        super().__init__(f"Codex credential refused ({code})")
        self.code = code
        self.profile_id = profile_id
        self.state = state


class CredentialNotEligibleError(CredentialRefusal):
    """A Task or quota operation was refused before any process start."""

    def __init__(
        self, code: str, profile_id: str, operation: CredentialOperation, state: str | None = None
    ) -> None:
        super().__init__(code, profile_id, state)
        self.operation = operation


class CredentialVerificationRefused(CredentialRefusal):
    """An authentication verification or observation was refused before provider work."""


class CredentialVerifier(Protocol):
    """Injected non-turn authentication verification port.

    The implementation (future, separately authorized) receives only the Harness-owned
    layout and the pinned metadata identity and returns one fixed outcome. Anything else it
    returns, or raises, is treated as an ambiguous completion.
    """

    async def verify(
        self, layout: CodexProfileLayout, auth_file_identity: CodexAuthFileIdentity
    ) -> str: ...


@dataclass(frozen=True)
class EligibleCredentialGrant:
    """Result of a passed gate: the ELIGIBLE record revision and the identity it pins."""

    profile_id: str
    profile_dir: Path
    operation: CredentialOperation
    revision: int
    auth_file_identity: CodexAuthFileIdentity


@dataclass(frozen=True)
class CredentialVerificationResult:
    """Final durable state after one verification attempt."""

    outcome: str
    state: CredentialState
    revision: int
    reason_code: str


def _code_for(error: BaseException) -> str:
    if isinstance(error, CredentialRecordMissingError):
        return "RECORD_MISSING"
    if isinstance(error, CredentialProfileMismatchError):
        return "PROFILE_MISMATCH"
    if isinstance(error, CredentialRevisionConflict):
        return "REVISION_CONFLICT"
    if isinstance(error, CredentialTransitionError):
        return "TRANSITION_REFUSED"
    if isinstance(error, (StorageCorruptionError, UnsupportedStorageFormat)):
        return "RECORD_CORRUPT"
    return "STORE_UNAVAILABLE"


def _open_and_read(
    layout: CodexProfileLayout,
) -> tuple[CodexCredentialStore, CredentialEligibilityRecord]:
    store = CodexCredentialStore.open_existing(layout.profile_dir, layout.profile_id)
    return store, store.read()


def _best_effort_quarantine(
    store: CodexCredentialStore,
    record: CredentialEligibilityRecord,
    reason_code: str,
    identity: CodexAuthFileIdentity | None,
) -> None:
    """Try to persist QUARANTINED; a failure never relaxes the refusal that follows."""
    try:
        store.transition(
            expected_revision=record.revision,
            to_state="QUARANTINED",
            reason_code=reason_code,
            auth_file_identity=identity,
        )
    except (StorageError, CredentialTransitionError):
        pass


def _inspect(
    layout: CodexProfileLayout,
) -> tuple[CodexAuthFileIdentity | None, bool]:
    """Observe auth.json metadata; the flag is True when the file is unsafe or unreadable."""
    try:
        return inspect_auth_file_identity(layout), False
    except (CodexProfileHomeError, OSError):
        return None, True


def require_eligible_credential(
    profiles_root: Path, profile_id: str, *, operation: CredentialOperation
) -> EligibleCredentialGrant:
    """Allow a Task or quota operation only from ELIGIBLE with an unchanged auth file.

    Call under the profile lock, before the launch specification is built. Every other
    outcome raises CredentialNotEligibleError. A changed, missing or unsafe auth file under
    an ELIGIBLE record durably moves the profile to QUARANTINED before refusing.
    """
    layout = prepare_profile_home(profiles_root, profile_id)

    def refuse(code: str, state: str | None = None) -> CredentialNotEligibleError:
        return CredentialNotEligibleError(code, profile_id, operation, state)

    try:
        store, record = _open_and_read(layout)
    except StorageError as error:
        raise refuse(_code_for(error)) from None
    if record.state != "ELIGIBLE":
        raise refuse(f"STATE_{record.state}", record.state)
    observed, unsafe = _inspect(layout)
    if unsafe:
        _best_effort_quarantine(store, record, "AUTH_FILE_UNSAFE", None)
        raise refuse("AUTH_FILE_UNSAFE", record.state)
    if observed is None:
        _best_effort_quarantine(store, record, "AUTH_FILE_MISSING", None)
        raise refuse("AUTH_FILE_MISSING", record.state)
    if record.auth_file_identity is None or observed != record.auth_file_identity:
        _best_effort_quarantine(store, record, "AUTH_FILE_CHANGED", observed)
        raise refuse("AUTH_FILE_CHANGED", record.state)
    return EligibleCredentialGrant(
        profile_id=profile_id,
        profile_dir=layout.profile_dir,
        operation=operation,
        revision=record.revision,
        auth_file_identity=observed,
    )


def confirm_launch_identity(
    grant: EligibleCredentialGrant, launch_identity: CodexAuthFileIdentity | None
) -> None:
    """Require the launch specification to pin exactly the identity the gate verified."""
    if launch_identity is not None and launch_identity == grant.auth_file_identity:
        return
    try:
        store = CodexCredentialStore.open_existing(grant.profile_dir, grant.profile_id)
        record = store.read()
        if record.revision == grant.revision and record.state == "ELIGIBLE":
            _best_effort_quarantine(
                store,
                record,
                "AUTH_FILE_CHANGED" if launch_identity is not None else "AUTH_FILE_MISSING",
                launch_identity,
            )
    except StorageError:
        pass
    raise CredentialNotEligibleError(
        "AUTH_FILE_CHANGED" if launch_identity is not None else "AUTH_FILE_MISSING",
        grant.profile_id,
        grant.operation,
        "ELIGIBLE",
    )


def _require_lock(lock: ProfileLock, profile_id: str) -> None:
    if not isinstance(lock, ProfileLock) or not lock.held or lock.profile_id != profile_id:
        raise CredentialVerificationRefused("LOCK_NOT_HELD", profile_id)


def _account_hash_holds(observed: str | None, expected: str | None) -> bool:
    """False only when both account hashes exist and differ."""
    return observed is None or expected is None or observed == expected


def reconcile_own_refresh(
    profiles_root: Path,
    profile_id: str,
    lock: ProfileLock,
    *,
    observed_account_hash: str | None = None,
    expected_account_hash: str | None = None,
) -> None:
    """Accept a provider token refresh made by the Harness's own child under the held lock.

    Call after a Task or quota child has exited while the profile lock is still held. An
    ELIGIBLE record whose auth.json metadata changed but is still safe (and whose observed
    account hash, where both hashes exist, equals the catalog hash) moves ELIGIBLE -> ELIGIBLE
    with the new identity and reason PROVIDER_REFRESH_OBSERVED. An unsafe or missing file, or
    an account-hash mismatch, quarantines. Best effort: on any failure the record is left as
    is and the next gate quarantines the changed file, so a failure never relaxes anything.
    """
    if not isinstance(lock, ProfileLock) or not lock.held or lock.profile_id != profile_id:
        return
    try:
        layout = prepare_profile_home(profiles_root, profile_id)
        store, record = _open_and_read(layout)
        if record.state != "ELIGIBLE" or record.auth_file_identity is None:
            return
        observed, unsafe = _inspect(layout)
        if unsafe:
            _best_effort_quarantine(store, record, "AUTH_FILE_UNSAFE", None)
        elif observed is None:
            _best_effort_quarantine(store, record, "AUTH_FILE_MISSING", None)
        elif observed == record.auth_file_identity:
            return
        elif _account_hash_holds(observed_account_hash, expected_account_hash):
            store._refresh_to_eligible(
                expected_revision=record.revision, auth_file_identity=observed
            )
        else:
            _best_effort_quarantine(store, record, "AUTH_FILE_CHANGED", observed)
    except (StorageError, CredentialTransitionError, CodexProfileHomeError, OSError):
        return


async def verify_authentication(
    profiles_root: Path,
    profile_id: str,
    lock: ProfileLock,
    verifier: CredentialVerifier,
    *,
    expected_account_id_sha256: str | None = None,
) -> CredentialVerificationResult:
    """Run one authentication verification from PRESENT_UNVERIFIED or ELIGIBLE.

    From ELIGIBLE the record is first durably invalidated to PRESENT_UNVERIFIED; a failure
    to persist refuses before the verifier is called. A fresh SUCCESS whose evidence is
    bound to the same re-observed auth-file identity is the only path that sets ELIGIBLE. A
    definitive unauthorized result, malformed or ambiguous outcome, billing uncertainty or a
    foreign or unsafe file change quarantines; other failures, cancellation or a crash leave
    PRESENT_UNVERIFIED. A safe change made by the verifier's own child under the held lock,
    with the account-hash check intact, is accepted as PROVIDER_REFRESH_OBSERVED.
    No failure path restores the prior ELIGIBLE state.
    """
    _require_lock(lock, profile_id)
    layout = prepare_profile_home(profiles_root, profile_id)

    def refuse(code: str, state: str | None = None) -> CredentialVerificationRefused:
        return CredentialVerificationRefused(code, profile_id, state)

    try:
        store, record = _open_and_read(layout)
    except StorageError as error:
        raise refuse(_code_for(error)) from None
    if record.state not in ("PRESENT_UNVERIFIED", "ELIGIBLE"):
        raise refuse(f"STATE_{record.state}", record.state)
    started_eligible = record.state == "ELIGIBLE"
    try:
        if started_eligible:
            # Durable invalidation precedes everything else; no verifier call without it.
            record = store.transition(
                expected_revision=record.revision,
                to_state="PRESENT_UNVERIFIED",
                reason_code="VERIFICATION_STARTED",
                auth_file_identity=record.auth_file_identity,
            )
        observed, unsafe = _inspect(layout)
        if unsafe or observed is None:
            code = "AUTH_FILE_UNSAFE" if unsafe else "AUTH_FILE_MISSING"
            store.transition(
                expected_revision=record.revision,
                to_state="QUARANTINED",
                reason_code=code,
                auth_file_identity=None,
            )
            raise refuse(code, "PRESENT_UNVERIFIED")
        if observed != record.auth_file_identity:
            if started_eligible:
                # A rewritten file under an ELIGIBLE record is never rebound or verified.
                store.transition(
                    expected_revision=record.revision,
                    to_state="QUARANTINED",
                    reason_code="AUTH_FILE_CHANGED",
                    auth_file_identity=observed,
                )
                raise refuse("AUTH_FILE_CHANGED", "PRESENT_UNVERIFIED")
            record = store.transition(
                expected_revision=record.revision,
                to_state="PRESENT_UNVERIFIED",
                reason_code="AUTH_FILE_OBSERVED",
                auth_file_identity=observed,
            )
    except (StorageError, CredentialTransitionError) as error:
        raise refuse(_code_for(error)) from None

    try:
        raw = await verifier.verify(layout, observed)
    except asyncio.CancelledError:
        raise
    except Exception:
        raw = "AMBIGUOUS"
    outcome = raw if type(raw) is str and raw in _VERIFIER_OUTCOMES else "AMBIGUOUS"

    try:
        if outcome == "SUCCESS":
            recheck, unsafe = _inspect(layout)
            if (
                lock.held
                and not unsafe
                and recheck is not None
                and recheck != observed
                and _account_hash_holds(
                    getattr(verifier, "observed_account_id_sha256", None),
                    expected_account_id_sha256,
                )
            ):
                # The verifier's own child refreshed the token under the held lock.
                return _result(
                    outcome,
                    store._refresh_to_eligible(
                        expected_revision=record.revision, auth_file_identity=recheck
                    ),
                )
            if not lock.held or unsafe or recheck != observed:
                code = "AUTH_FILE_UNSAFE" if unsafe else "AUTH_FILE_CHANGED"
                final = store.transition(
                    expected_revision=record.revision,
                    to_state="QUARANTINED",
                    reason_code=code,
                    auth_file_identity=recheck,
                )
                return _result(code, final)
            return _result(
                outcome,
                store._promote_to_eligible(
                    expected_revision=record.revision, auth_file_identity=observed
                ),
            )
        reason = _QUARANTINE_REASON.get(outcome)
        if reason is not None:
            return _result(
                outcome,
                store.transition(
                    expected_revision=record.revision,
                    to_state="QUARANTINED",
                    reason_code=reason,
                    auth_file_identity=observed,
                ),
            )
        return _result(outcome, record)
    except (StorageError, CredentialTransitionError) as error:
        raise refuse(_code_for(error)) from None


def _result(outcome: str, record: CredentialEligibilityRecord) -> CredentialVerificationResult:
    return CredentialVerificationResult(
        outcome=outcome,
        state=record.state,
        revision=record.revision,
        reason_code=record.reason_code,
    )


def observe_auth_file(
    profiles_root: Path, profile_id: str, lock: ProfileLock
) -> CredentialEligibilityRecord:
    """Explicit local observation: reconcile ABSENT/PRESENT_UNVERIFIED/QUARANTINED with disk.

    Never produces ELIGIBLE. Not run by startup, Task submission, quota refresh or health
    polling. An ELIGIBLE profile is refused here: it is invalidated only by verification or
    by the gate. A QUARANTINED profile resolves to ABSENT or PRESENT_UNVERIFIED.
    """
    _require_lock(lock, profile_id)
    layout = prepare_profile_home(profiles_root, profile_id)

    def refuse(code: str, state: str | None = None) -> CredentialVerificationRefused:
        return CredentialVerificationRefused(code, profile_id, state)

    try:
        store, record = _open_and_read(layout)
    except StorageError as error:
        raise refuse(_code_for(error)) from None
    if record.state == "ELIGIBLE":
        raise refuse("STATE_ELIGIBLE", record.state)
    observed, unsafe = _inspect(layout)
    recovering = record.state == "QUARANTINED"
    reason = "OPERATOR_RECOVERY" if recovering else "AUTH_FILE_OBSERVED"
    try:
        if unsafe:
            if recovering:
                raise refuse("AUTH_FILE_UNSAFE", record.state)
            store.transition(
                expected_revision=record.revision,
                to_state="QUARANTINED",
                reason_code="AUTH_FILE_UNSAFE",
                auth_file_identity=None,
            )
            raise refuse("AUTH_FILE_UNSAFE", record.state)
        if observed is None:
            if record.state == "ABSENT":
                return record
            return store.transition(
                expected_revision=record.revision,
                to_state="ABSENT",
                reason_code="OPERATOR_RECOVERY" if recovering else "AUTH_FILE_ABSENT_OBSERVED",
                auth_file_identity=None,
            )
        if record.state == "PRESENT_UNVERIFIED" and record.auth_file_identity == observed:
            return record
        return store.transition(
            expected_revision=record.revision,
            to_state="PRESENT_UNVERIFIED",
            reason_code=reason,
            auth_file_identity=observed,
        )
    except (StorageError, CredentialTransitionError) as error:
        raise refuse(_code_for(error)) from None


__all__ = [
    "REFUSAL_CODES",
    "CredentialNotEligibleError",
    "CredentialOperation",
    "CredentialRefusal",
    "CredentialVerificationRefused",
    "CredentialVerificationResult",
    "CredentialVerifier",
    "EligibleCredentialGrant",
    "VerificationOutcome",
    "confirm_launch_identity",
    "observe_auth_file",
    "reconcile_own_refresh",
    "require_eligible_credential",
    "verify_authentication",
]
