from __future__ import annotations

import asyncio
import dataclasses
import os
import sqlite3
import stat
from pathlib import Path
from typing import Any

import pytest
from codex_credential_support import (
    seed_eligible,
    seed_present_unverified,
    write_marker_auth_file,
)

from agent_harness.providers.codex.credential_eligibility import (
    CredentialNotEligibleError,
    CredentialRefusal,
    CredentialVerificationRefused,
    confirm_launch_identity,
    observe_auth_file,
    reconcile_own_refresh,
    require_eligible_credential,
    verify_authentication,
)
from agent_harness.providers.codex.credential_store import (
    REASON_CODES,
    STORE_FILE_NAME,
    CodexCredentialStore,
    CredentialEligibilityRecord,
    CredentialProfileMismatchError,
    CredentialRecordMissingError,
    CredentialRevisionConflict,
    CredentialTransitionError,
)
from agent_harness.providers.codex.launch import ProfileLock, try_lock_profile
from agent_harness.providers.codex.profile_home import (
    CodexAuthFileIdentity,
    CodexProfileLayout,
    inspect_auth_file_identity,
    prepare_profile_home,
)
from agent_harness.state.interfaces import (
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)

PID = "profile.one"
SECRET_MARKER = "SYNTHETIC-SECRET-MARKER-0123456789"
STATES = ("ABSENT", "PRESENT_UNVERIFIED", "ELIGIBLE", "QUARANTINED")
ALLOWED_PUBLIC = {
    ("ABSENT", "PRESENT_UNVERIFIED"),
    ("ABSENT", "QUARANTINED"),
    ("PRESENT_UNVERIFIED", "PRESENT_UNVERIFIED"),
    ("PRESENT_UNVERIFIED", "ABSENT"),
    ("PRESENT_UNVERIFIED", "QUARANTINED"),
    ("ELIGIBLE", "PRESENT_UNVERIFIED"),
    ("ELIGIBLE", "QUARANTINED"),
    ("QUARANTINED", "ABSENT"),
    ("QUARANTINED", "PRESENT_UNVERIFIED"),
}


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "profiles"
    path.mkdir()
    return path


def _store(root: Path, profile_id: str = PID) -> CodexCredentialStore:
    layout = prepare_profile_home(root, profile_id)
    return CodexCredentialStore.initialize(layout.profile_dir, profile_id)


def _identity(root: Path, profile_id: str = PID) -> CodexAuthFileIdentity:
    identity = inspect_auth_file_identity(prepare_profile_home(root, profile_id))
    assert identity is not None
    return identity


def _put_in_state(root: Path, state: str) -> CodexCredentialStore:
    """Drive a fresh profile to `state` through legal transitions only."""
    if state == "ABSENT":
        return _store(root)
    if state == "PRESENT_UNVERIFIED":
        return seed_present_unverified(root, PID)
    if state == "ELIGIBLE":
        seed_eligible(root, PID)
        return CodexCredentialStore.open_existing(root / PID, PID)
    store = _store(root)
    store.transition(
        expected_revision=1,
        to_state="QUARANTINED",
        reason_code="AUTH_FILE_UNSAFE",
        auth_file_identity=None,
    )
    return store


class FakeVerifier:
    """Test double for the injected verification port; never touches a provider."""

    def __init__(self, outcome: Any = "SUCCESS", *, before: Any = None) -> None:
        self.outcome = outcome
        self.before = before
        self.observed_account_id_sha256: str | None = None
        self.calls: list[tuple[CodexProfileLayout, CodexAuthFileIdentity]] = []

    async def verify(
        self, layout: CodexProfileLayout, auth_file_identity: CodexAuthFileIdentity
    ) -> Any:
        self.calls.append((layout, auth_file_identity))
        if self.before is not None:
            self.before(layout)
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


def _lock(root: Path, profile_id: str = PID) -> ProfileLock:
    lock = try_lock_profile(root, profile_id)
    assert lock is not None
    return lock


# ---- store: creation, format and safety ----------------------------------------------------


def test_initialize_creates_private_absent_record_and_is_idempotent(root: Path) -> None:
    store = _store(root)
    path = root / PID / STORE_FILE_NAME
    assert stat.S_IMODE(os.lstat(path).st_mode) == 0o600
    record = store.read()
    assert (record.profile_id, record.revision, record.state) == (PID, 1, "ABSENT")
    assert record.auth_file_identity is None and record.reason_code == "INITIALIZED"
    again = CodexCredentialStore.initialize(root / PID, PID)
    assert again.read() == record


def test_open_existing_never_creates_a_missing_record(root: Path) -> None:
    prepare_profile_home(root, PID)
    with pytest.raises(CredentialRecordMissingError):
        CodexCredentialStore.open_existing(root / PID, PID)
    assert not (root / PID / STORE_FILE_NAME).exists()


def test_store_file_with_group_or_other_access_is_refused(root: Path) -> None:
    _store(root)
    os.chmod(root / PID / STORE_FILE_NAME, 0o644)
    with pytest.raises(StorageCorruptionError):
        CodexCredentialStore.open_existing(root / PID, PID)


def test_store_symlink_is_refused(root: Path, tmp_path: Path) -> None:
    _store(root)
    target = tmp_path / "elsewhere.sqlite3"
    (root / PID / STORE_FILE_NAME).rename(target)
    (root / PID / STORE_FILE_NAME).symlink_to(target)
    with pytest.raises(StorageCorruptionError):
        CodexCredentialStore.open_existing(root / PID, PID)


def test_garbage_and_foreign_databases_are_unsupported(root: Path) -> None:
    prepare_profile_home(root, PID)
    path = root / PID / STORE_FILE_NAME
    path.write_bytes(b"not a database at all" * 10)
    path.chmod(0o600)
    with pytest.raises((UnsupportedStorageFormat, StorageCorruptionError)):
        CodexCredentialStore.open_existing(root / PID, PID)
    path.unlink()
    foreign = sqlite3.connect(path)
    foreign.execute("CREATE TABLE other(x)")
    foreign.commit()
    foreign.close()
    path.chmod(0o600)
    with pytest.raises(UnsupportedStorageFormat):
        CodexCredentialStore.open_existing(root / PID, PID)


def test_record_bound_to_another_profile_is_refused(root: Path) -> None:
    _store(root, "profile.one")
    prepare_profile_home(root, "profile.two")
    copy = root / "profile.two" / STORE_FILE_NAME
    copy.write_bytes((root / "profile.one" / STORE_FILE_NAME).read_bytes())
    copy.chmod(0o600)
    with pytest.raises(CredentialProfileMismatchError):
        CodexCredentialStore.open_existing(root / "profile.two", "profile.two")


def test_tampered_state_without_history_is_corruption(root: Path) -> None:
    _store(root)
    connection = sqlite3.connect(root / PID / STORE_FILE_NAME)
    connection.execute(
        "UPDATE state SET revision=2, state='QUARANTINED', reason_code='AUTH_FILE_UNSAFE'"
    )
    connection.commit()
    connection.close()
    with pytest.raises(StorageCorruptionError):
        CodexCredentialStore.open_existing(root / PID, PID)


def test_database_refuses_revision_skips_and_record_deletion(root: Path) -> None:
    _store(root)
    connection = sqlite3.connect(root / PID / STORE_FILE_NAME)
    with pytest.raises(sqlite3.DatabaseError):
        connection.execute("UPDATE state SET revision=5")
    with pytest.raises(sqlite3.DatabaseError):
        connection.execute("UPDATE state SET revision=0")
    with pytest.raises(sqlite3.DatabaseError):
        connection.execute("DELETE FROM state")
    with pytest.raises(sqlite3.DatabaseError):
        connection.execute("DELETE FROM history")
    connection.close()
    assert CodexCredentialStore.open_existing(root / PID, PID).read().revision == 1


# ---- store: transitions --------------------------------------------------------------------


@pytest.mark.parametrize("source", STATES)
@pytest.mark.parametrize("target", STATES)
def test_public_transition_table_matches_the_protocol(root: Path, source: str, target: str) -> None:
    store = _put_in_state(root, source)
    record = store.read()
    assert record.state == source
    identity = None if target in ("ABSENT", "QUARANTINED") else _identity_or_marker(root)
    if source == "ELIGIBLE" and target == "PRESENT_UNVERIFIED":
        identity = record.auth_file_identity
    if (source, target) in ALLOWED_PUBLIC:
        after = store.transition(
            expected_revision=record.revision,
            to_state=target,  # type: ignore[arg-type]
            reason_code="OPERATOR_RECOVERY",
            auth_file_identity=identity,
        )
        assert after.state == target and after.revision == record.revision + 1
        assert store.read() == after
    else:
        with pytest.raises(CredentialTransitionError):
            store.transition(
                expected_revision=record.revision,
                to_state=target,  # type: ignore[arg-type]
                reason_code="OPERATOR_RECOVERY",
                auth_file_identity=identity,
            )
        assert store.read() == record


def _identity_or_marker(root: Path) -> CodexAuthFileIdentity:
    if not (root / PID / "codex" / "auth.json").exists():
        write_marker_auth_file(root, PID)
    return _identity(root)


@pytest.mark.parametrize("source", STATES)
def test_no_public_transition_can_set_eligible(root: Path, source: str) -> None:
    store = _put_in_state(root, source)
    record = store.read()
    identity = _identity_or_marker(root)
    with pytest.raises(CredentialTransitionError, match="ELIGIBLE"):
        store.transition(
            expected_revision=record.revision,
            to_state="ELIGIBLE",
            reason_code="AUTH_VERIFIED",
            auth_file_identity=identity,
        )
    assert store.read() == record


def test_promotion_requires_present_unverified_bound_to_the_same_identity(root: Path) -> None:
    store = _put_in_state(root, "PRESENT_UNVERIFIED")
    record = store.read()
    assert record.auth_file_identity is not None
    other = dataclasses.replace(
        record.auth_file_identity, inode=record.auth_file_identity.inode + 1
    )
    with pytest.raises(CredentialTransitionError):
        store._promote_to_eligible(expected_revision=record.revision, auth_file_identity=other)
    promoted = store._promote_to_eligible(
        expected_revision=record.revision, auth_file_identity=record.auth_file_identity
    )
    assert promoted.state == "ELIGIBLE"
    for state in ("ABSENT", "QUARANTINED"):
        sibling = root.parent / f"sibling-{state}"
        sibling.mkdir()
        wrong = _put_in_state(sibling, state)
        with pytest.raises(CredentialTransitionError):
            wrong._promote_to_eligible(
                expected_revision=wrong.read().revision,
                auth_file_identity=record.auth_file_identity,
            )


def test_invalidating_eligible_must_keep_the_recorded_identity(root: Path) -> None:
    store = _put_in_state(root, "ELIGIBLE")
    record = store.read()
    assert record.auth_file_identity is not None
    other = dataclasses.replace(record.auth_file_identity, size=record.auth_file_identity.size + 1)
    with pytest.raises(CredentialTransitionError):
        store.transition(
            expected_revision=record.revision,
            to_state="PRESENT_UNVERIFIED",
            reason_code="VERIFICATION_STARTED",
            auth_file_identity=other,
        )


def test_stale_revision_conflicts_and_revisions_advance_by_one(root: Path) -> None:
    store = _put_in_state(root, "PRESENT_UNVERIFIED")
    record = store.read()
    store.transition(
        expected_revision=record.revision,
        to_state="QUARANTINED",
        reason_code="AUTH_FILE_UNSAFE",
        auth_file_identity=None,
    )
    with pytest.raises(CredentialRevisionConflict):
        store.transition(
            expected_revision=record.revision,
            to_state="QUARANTINED",
            reason_code="AUTH_FILE_UNSAFE",
            auth_file_identity=None,
        )
    assert store.read().revision == record.revision + 1


def test_invalid_reason_and_identity_inputs_are_refused(root: Path) -> None:
    store = _put_in_state(root, "ABSENT")
    for reason in ("free text", "", "secret-value"):
        with pytest.raises(CredentialTransitionError):
            store.transition(
                expected_revision=1,
                to_state="QUARANTINED",
                reason_code=reason,
                auth_file_identity=None,
            )
    with pytest.raises(CredentialTransitionError):
        store.transition(
            expected_revision=1,
            to_state="PRESENT_UNVERIFIED",
            reason_code="AUTH_FILE_OBSERVED",
            auth_file_identity=object(),  # type: ignore[arg-type]
        )
    with pytest.raises(CredentialTransitionError):
        store.transition(
            expected_revision=0,
            to_state="QUARANTINED",
            reason_code="AUTH_FILE_UNSAFE",
            auth_file_identity=None,
        )
    assert store.read().revision == 1


# ---- gate: refusals -------------------------------------------------------------------------


def _refusal_code(root: Path, operation: str = "TASK") -> str:
    with pytest.raises(CredentialNotEligibleError) as info:
        require_eligible_credential(root, PID, operation=operation)  # type: ignore[arg-type]
    return info.value.code


def test_gate_refuses_a_missing_record_without_creating_one(root: Path) -> None:
    prepare_profile_home(root, PID)
    assert _refusal_code(root) == "RECORD_MISSING"
    assert not (root / PID / STORE_FILE_NAME).exists()


@pytest.mark.parametrize("operation", ("TASK", "QUOTA"))
@pytest.mark.parametrize("state", ("ABSENT", "PRESENT_UNVERIFIED", "QUARANTINED"))
def test_gate_refuses_every_non_eligible_state_without_writing(
    root: Path, state: str, operation: str
) -> None:
    store = _put_in_state(root, state)
    before = store.read()
    assert _refusal_code(root, operation) == f"STATE_{state}"
    assert store.read() == before


@pytest.mark.parametrize("operation", ("TASK", "QUOTA"))
def test_gate_allows_eligible_with_the_pinned_identity(root: Path, operation: str) -> None:
    _put_in_state(root, "ELIGIBLE")
    grant = require_eligible_credential(root, PID, operation=operation)  # type: ignore[arg-type]
    assert grant.auth_file_identity == _identity(root)
    assert grant.operation == operation
    confirm_launch_identity(grant, _identity(root))


def test_gate_refuses_a_corrupt_record(root: Path) -> None:
    _put_in_state(root, "ELIGIBLE")
    (root / PID / STORE_FILE_NAME).write_bytes(b"\x00" * 4096)
    assert _refusal_code(root) == "RECORD_CORRUPT"


def test_gate_refuses_a_zero_length_store_left_by_an_interrupted_initialize(root: Path) -> None:
    prepare_profile_home(root, PID)
    path = root / PID / STORE_FILE_NAME
    path.touch(mode=0o600)
    assert _refusal_code(root) == "RECORD_CORRUPT"


def test_gate_refuses_a_record_bound_to_another_profile(root: Path) -> None:
    _put_in_state(root, "ELIGIBLE")
    other = prepare_profile_home(root, "profile.two")
    copy = other.profile_dir / STORE_FILE_NAME
    copy.write_bytes((root / PID / STORE_FILE_NAME).read_bytes())
    copy.chmod(0o600)
    write_marker_auth_file(root, "profile.two")
    with pytest.raises(CredentialNotEligibleError) as info:
        require_eligible_credential(root, "profile.two", operation="TASK")
    assert info.value.code == "PROFILE_MISMATCH"


def test_gate_refuses_when_the_store_is_busy(root: Path) -> None:
    _put_in_state(root, "ELIGIBLE")
    blocker = sqlite3.connect(root / PID / STORE_FILE_NAME, timeout=0.01)
    blocker.execute("BEGIN EXCLUSIVE")
    try:
        assert _refusal_code(root) == "STORE_UNAVAILABLE"
    finally:
        blocker.rollback()
        blocker.close()


def _replace_auth_file(root: Path) -> None:
    path = root / PID / "codex" / "auth.json"
    path.unlink()
    # A different size keeps the identity distinct even if the inode number is reused.
    path.write_text("non-secret test marker, replaced", encoding="ascii")
    path.chmod(0o600)


def test_changed_identity_under_eligible_quarantines_and_refuses(root: Path) -> None:
    store = _put_in_state(root, "ELIGIBLE")
    _replace_auth_file(root)
    assert _refusal_code(root) == "AUTH_FILE_CHANGED"
    record = store.read()
    assert record.state == "QUARANTINED" and record.reason_code == "AUTH_FILE_CHANGED"
    assert _refusal_code(root) == "STATE_QUARANTINED"


def test_refresh_under_own_lock_keeps_eligible_with_the_new_identity(root: Path) -> None:
    store = _put_in_state(root, "ELIGIBLE")
    _replace_auth_file(root)
    lock = _lock(root)
    try:
        reconcile_own_refresh(
            root, PID, lock, observed_account_hash="a" * 64, expected_account_hash="a" * 64
        )
    finally:
        lock.release()
    record = store.read()
    assert record.state == "ELIGIBLE" and record.reason_code == "PROVIDER_REFRESH_OBSERVED"
    assert record.auth_file_identity == _identity(root)
    assert require_eligible_credential(root, PID, operation="TASK").revision == record.revision


def test_refresh_under_own_lock_with_account_mismatch_quarantines(root: Path) -> None:
    store = _put_in_state(root, "ELIGIBLE")
    _replace_auth_file(root)
    lock = _lock(root)
    try:
        reconcile_own_refresh(
            root, PID, lock, observed_account_hash="a" * 64, expected_account_hash="b" * 64
        )
    finally:
        lock.release()
    record = store.read()
    assert record.state == "QUARANTINED" and record.reason_code == "AUTH_FILE_CHANGED"


def test_in_place_rewrite_of_the_auth_file_is_a_changed_identity(root: Path) -> None:
    store = _put_in_state(root, "ELIGIBLE")
    path = root / PID / "codex" / "auth.json"
    path.write_text("non-secret test marker, longer", encoding="ascii")
    assert _refusal_code(root) == "AUTH_FILE_CHANGED"
    assert store.read().state == "QUARANTINED"


def test_removed_auth_file_under_eligible_quarantines(root: Path) -> None:
    store = _put_in_state(root, "ELIGIBLE")
    (root / PID / "codex" / "auth.json").unlink()
    assert _refusal_code(root) == "AUTH_FILE_MISSING"
    assert store.read().state == "QUARANTINED"


def test_unsafe_auth_file_under_eligible_quarantines(root: Path) -> None:
    store = _put_in_state(root, "ELIGIBLE")
    (root / PID / "codex" / "auth.json").chmod(0o644)
    assert _refusal_code(root) == "AUTH_FILE_UNSAFE"
    assert store.read().state == "QUARANTINED"


def test_symlinked_auth_file_under_eligible_quarantines(root: Path, tmp_path: Path) -> None:
    store = _put_in_state(root, "ELIGIBLE")
    path = root / PID / "codex" / "auth.json"
    path.unlink()
    target = tmp_path / "elsewhere-auth.json"
    target.write_text("non-secret test marker", encoding="ascii")
    path.symlink_to(target)
    assert _refusal_code(root) == "AUTH_FILE_UNSAFE"
    assert store.read().state == "QUARANTINED"


def test_launch_identity_that_differs_from_the_gate_quarantines(root: Path) -> None:
    store = _put_in_state(root, "ELIGIBLE")
    grant = require_eligible_credential(root, PID, operation="TASK")
    swapped = dataclasses.replace(
        grant.auth_file_identity, inode=grant.auth_file_identity.inode + 7
    )
    with pytest.raises(CredentialNotEligibleError) as info:
        confirm_launch_identity(grant, swapped)
    assert info.value.code == "AUTH_FILE_CHANGED"
    assert store.read().state == "QUARANTINED"
    with pytest.raises(CredentialNotEligibleError) as missing:
        confirm_launch_identity(grant, None)
    assert missing.value.code == "AUTH_FILE_MISSING"


def test_failed_quarantine_write_never_relaxes_the_refusal(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _put_in_state(root, "ELIGIBLE")
    _replace_auth_file(root)

    def broken(*_args: object, **_kwargs: object) -> CredentialEligibilityRecord:
        raise StorageUnavailable("disk full")

    monkeypatch.setattr(CodexCredentialStore, "transition", broken)
    assert _refusal_code(root) == "AUTH_FILE_CHANGED"
    monkeypatch.undo()
    assert store.read().state == "ELIGIBLE"
    assert _refusal_code(root) == "AUTH_FILE_CHANGED"


# ---- verification transition -----------------------------------------------------------------


async def test_successful_verification_is_the_only_path_to_eligible(root: Path) -> None:
    store = _put_in_state(root, "PRESENT_UNVERIFIED")
    verifier = FakeVerifier("SUCCESS")
    lock = _lock(root)
    try:
        result = await verify_authentication(root, PID, lock, verifier)
    finally:
        lock.release()
    assert (result.outcome, result.state) == ("SUCCESS", "ELIGIBLE")
    record = store.read()
    assert record.state == "ELIGIBLE" and record.reason_code == "AUTH_VERIFIED"
    assert record.auth_file_identity == _identity(root)
    assert len(verifier.calls) == 1 and verifier.calls[0][1] == record.auth_file_identity
    require_eligible_credential(root, PID, operation="TASK")


async def test_verification_from_eligible_durably_invalidates_before_the_verifier_runs(
    root: Path,
) -> None:
    store = _put_in_state(root, "ELIGIBLE")
    seen: list[CredentialEligibilityRecord] = []

    def before(_layout: CodexProfileLayout) -> None:
        seen.append(CodexCredentialStore.open_existing(root / PID, PID).read())

    verifier = FakeVerifier("SUCCESS", before=before)
    start_revision = store.read().revision
    lock = _lock(root)
    try:
        result = await verify_authentication(root, PID, lock, verifier)
    finally:
        lock.release()
    assert seen[0].state == "PRESENT_UNVERIFIED"
    assert seen[0].reason_code == "VERIFICATION_STARTED"
    assert seen[0].revision == start_revision + 1
    assert result.state == "ELIGIBLE" and result.revision == start_revision + 2


async def test_invalidation_persistence_failure_refuses_before_any_verifier_call(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _put_in_state(root, "ELIGIBLE")

    def broken(*_args: object, **_kwargs: object) -> CredentialEligibilityRecord:
        raise StorageUnavailable("disk full")

    monkeypatch.setattr(CodexCredentialStore, "transition", broken)
    verifier = FakeVerifier("SUCCESS")
    lock = _lock(root)
    try:
        with pytest.raises(CredentialVerificationRefused) as info:
            await verify_authentication(root, PID, lock, verifier)
    finally:
        lock.release()
    assert info.value.code == "STORE_UNAVAILABLE"
    assert verifier.calls == []


@pytest.mark.parametrize("start", ("ELIGIBLE", "PRESENT_UNVERIFIED"))
@pytest.mark.parametrize("outcome", ("FAILED", "UNSUPPORTED"))
async def test_non_definitive_failures_leave_present_unverified_never_eligible(
    root: Path, start: str, outcome: str
) -> None:
    store = _put_in_state(root, start)
    lock = _lock(root)
    try:
        result = await verify_authentication(root, PID, lock, FakeVerifier(outcome))
    finally:
        lock.release()
    assert result.state == "PRESENT_UNVERIFIED" and result.outcome == outcome
    assert store.read().state == "PRESENT_UNVERIFIED"
    assert _refusal_code(root) == "STATE_PRESENT_UNVERIFIED"


@pytest.mark.parametrize(
    ("outcome", "reason"),
    (
        ("UNAUTHORIZED", "VERIFICATION_UNAUTHORIZED"),
        ("MALFORMED", "VERIFICATION_MALFORMED"),
        ("BILLING_UNKNOWN", "VERIFICATION_BILLING_UNKNOWN"),
        ("AMBIGUOUS", "VERIFICATION_AMBIGUOUS"),
    ),
)
async def test_definitive_or_uncertain_outcomes_quarantine(
    root: Path, outcome: str, reason: str
) -> None:
    store = _put_in_state(root, "ELIGIBLE")
    lock = _lock(root)
    try:
        result = await verify_authentication(root, PID, lock, FakeVerifier(outcome))
    finally:
        lock.release()
    assert result.state == "QUARANTINED" and result.reason_code == reason
    assert store.read().state == "QUARANTINED"


@pytest.mark.parametrize(
    "bad", (RuntimeError("boom"), None, 5, "success", "SUCCESS ", b"SUCCESS", object())
)
async def test_verifier_failures_and_unrecognized_results_are_ambiguous_and_quarantine(
    root: Path, bad: Any
) -> None:
    store = _put_in_state(root, "PRESENT_UNVERIFIED")
    lock = _lock(root)
    try:
        result = await verify_authentication(root, PID, lock, FakeVerifier(bad))
    finally:
        lock.release()
    assert result.state == "QUARANTINED" and result.reason_code == "VERIFICATION_AMBIGUOUS"
    assert store.read().state == "QUARANTINED"


async def test_cancellation_after_invalidation_leaves_the_profile_non_eligible(root: Path) -> None:
    store = _put_in_state(root, "ELIGIBLE")
    lock = _lock(root)
    try:
        with pytest.raises(asyncio.CancelledError):
            await verify_authentication(root, PID, lock, FakeVerifier(asyncio.CancelledError()))
    finally:
        lock.release()
    assert store.read().state == "PRESENT_UNVERIFIED"
    assert _refusal_code(root) == "STATE_PRESENT_UNVERIFIED"


async def test_refresh_during_verification_becomes_eligible_with_the_new_identity(
    root: Path,
) -> None:
    store = _put_in_state(root, "PRESENT_UNVERIFIED")
    verifier = FakeVerifier("SUCCESS", before=lambda _layout: _replace_auth_file(root))
    lock = _lock(root)
    try:
        result = await verify_authentication(root, PID, lock, verifier)
    finally:
        lock.release()
    record = store.read()
    assert result.state == "ELIGIBLE" and result.reason_code == "PROVIDER_REFRESH_OBSERVED"
    assert record.auth_file_identity == _identity(root)


async def test_refresh_during_verification_with_account_mismatch_quarantines(root: Path) -> None:
    store = _put_in_state(root, "PRESENT_UNVERIFIED")
    verifier = FakeVerifier("SUCCESS", before=lambda _layout: _replace_auth_file(root))
    verifier.observed_account_id_sha256 = "a" * 64
    lock = _lock(root)
    try:
        result = await verify_authentication(
            root, PID, lock, verifier, expected_account_id_sha256="b" * 64
        )
    finally:
        lock.release()
    assert result.state == "QUARANTINED" and result.reason_code == "AUTH_FILE_CHANGED"
    assert store.read().state == "QUARANTINED"


async def test_file_changed_before_verification_is_rebound_to_the_new_identity(
    root: Path,
) -> None:
    store = _put_in_state(root, "PRESENT_UNVERIFIED")
    old = store.read().auth_file_identity
    _replace_auth_file(root)
    lock = _lock(root)
    try:
        result = await verify_authentication(root, PID, lock, FakeVerifier("SUCCESS"))
    finally:
        lock.release()
    record = store.read()
    assert result.state == "ELIGIBLE" and record.auth_file_identity == _identity(root)
    assert record.auth_file_identity != old


async def test_file_changed_since_eligible_quarantines_without_verifying(root: Path) -> None:
    store = _put_in_state(root, "ELIGIBLE")
    _replace_auth_file(root)
    verifier = FakeVerifier("SUCCESS")
    lock = _lock(root)
    try:
        with pytest.raises(CredentialVerificationRefused) as info:
            await verify_authentication(root, PID, lock, verifier)
    finally:
        lock.release()
    assert info.value.code == "AUTH_FILE_CHANGED" and verifier.calls == []
    record = store.read()
    assert record.state == "QUARANTINED" and record.reason_code == "AUTH_FILE_CHANGED"
    connection = sqlite3.connect(root / PID / STORE_FILE_NAME)
    try:
        states = [
            row[0] for row in connection.execute("SELECT state FROM history ORDER BY revision")
        ]
    finally:
        connection.close()
    assert states.count("ELIGIBLE") == 1 and states[-1] == "QUARANTINED"


@pytest.mark.parametrize("state", ("ABSENT", "QUARANTINED"))
async def test_verification_refuses_absent_and_quarantined_before_the_verifier(
    root: Path, state: str
) -> None:
    store = _put_in_state(root, state)
    verifier = FakeVerifier("SUCCESS")
    lock = _lock(root)
    try:
        with pytest.raises(CredentialVerificationRefused) as info:
            await verify_authentication(root, PID, lock, verifier)
    finally:
        lock.release()
    assert info.value.code == f"STATE_{state}" and verifier.calls == []
    assert store.read().state == state


@pytest.mark.parametrize("missing", ("absent", "unsafe"))
async def test_verification_quarantines_a_missing_or_unsafe_file_without_calling_the_verifier(
    root: Path, missing: str
) -> None:
    store = _put_in_state(root, "ELIGIBLE")
    path = root / PID / "codex" / "auth.json"
    if missing == "absent":
        path.unlink()
    else:
        path.chmod(0o666)
    verifier = FakeVerifier("SUCCESS")
    lock = _lock(root)
    try:
        with pytest.raises(CredentialVerificationRefused) as info:
            await verify_authentication(root, PID, lock, verifier)
    finally:
        lock.release()
    assert info.value.code == ("AUTH_FILE_MISSING" if missing == "absent" else "AUTH_FILE_UNSAFE")
    assert verifier.calls == []
    assert store.read().state == "QUARANTINED"


async def test_verification_requires_the_held_profile_lock(root: Path) -> None:
    _put_in_state(root, "PRESENT_UNVERIFIED")
    verifier = FakeVerifier("SUCCESS")
    lock = _lock(root)
    lock.release()
    with pytest.raises(CredentialVerificationRefused) as released:
        await verify_authentication(root, PID, lock, verifier)
    other = _lock(root, "profile.two")
    try:
        with pytest.raises(CredentialVerificationRefused) as wrong:
            await verify_authentication(root, PID, other, verifier)
    finally:
        other.release()
    assert released.value.code == wrong.value.code == "LOCK_NOT_HELD"
    assert verifier.calls == []


# ---- observation and quarantine recovery -------------------------------------------------------


def test_observation_moves_absent_to_present_unverified_and_never_to_eligible(root: Path) -> None:
    store = _put_in_state(root, "ABSENT")
    lock = _lock(root)
    try:
        assert observe_auth_file(root, PID, lock).state == "ABSENT"
        write_marker_auth_file(root, PID)
        record = observe_auth_file(root, PID, lock)
        assert record.state == "PRESENT_UNVERIFIED"
        assert observe_auth_file(root, PID, lock) == record
        (root / PID / "codex" / "auth.json").unlink()
        assert observe_auth_file(root, PID, lock).state == "ABSENT"
    finally:
        lock.release()
    assert store.read().state == "ABSENT"


@pytest.mark.parametrize("file_present", (True, False))
def test_quarantine_resolves_only_to_absent_or_present_unverified(
    root: Path, file_present: bool
) -> None:
    store = _put_in_state(root, "ELIGIBLE")
    _replace_auth_file(root)
    assert _refusal_code(root) == "AUTH_FILE_CHANGED"
    if not file_present:
        (root / PID / "codex" / "auth.json").unlink()
    lock = _lock(root)
    try:
        record = observe_auth_file(root, PID, lock)
    finally:
        lock.release()
    assert record.state == ("PRESENT_UNVERIFIED" if file_present else "ABSENT")
    assert record.reason_code == "OPERATOR_RECOVERY"
    assert _refusal_code(root) == f"STATE_{record.state}"
    assert store.read() == record


def test_observation_refuses_eligible_and_an_unsafe_quarantine_recovery(root: Path) -> None:
    store = _put_in_state(root, "ELIGIBLE")
    lock = _lock(root)
    try:
        with pytest.raises(CredentialVerificationRefused) as info:
            observe_auth_file(root, PID, lock)
        assert info.value.code == "STATE_ELIGIBLE" and store.read().state == "ELIGIBLE"
        (root / PID / "codex" / "auth.json").chmod(0o644)
        assert _refusal_code(root) == "AUTH_FILE_UNSAFE"
        with pytest.raises(CredentialVerificationRefused) as unsafe:
            observe_auth_file(root, PID, lock)
        assert unsafe.value.code == "AUTH_FILE_UNSAFE" and store.read().state == "QUARANTINED"
    finally:
        lock.release()


def test_unsafe_file_observed_while_unverified_quarantines(root: Path) -> None:
    store = _put_in_state(root, "PRESENT_UNVERIFIED")
    (root / PID / "codex" / "auth.json").chmod(0o644)
    lock = _lock(root)
    try:
        with pytest.raises(CredentialVerificationRefused):
            observe_auth_file(root, PID, lock)
    finally:
        lock.release()
    assert store.read().state == "QUARANTINED"


# ---- no credential material in refusals, records or the store ---------------------------------


def test_refusals_records_and_store_carry_only_allowed_fields(root: Path) -> None:
    layout = prepare_profile_home(root, PID)
    auth = layout.codex_home / "auth.json"
    auth.write_text(SECRET_MARKER, encoding="ascii")
    auth.chmod(0o600)
    store = _store(root)
    store.transition(
        expected_revision=1,
        to_state="PRESENT_UNVERIFIED",
        reason_code="AUTH_FILE_OBSERVED",
        auth_file_identity=_identity(root),
    )
    store._promote_to_eligible(expected_revision=2, auth_file_identity=_identity(root))
    auth.write_text(SECRET_MARKER + "!", encoding="ascii")

    with pytest.raises(CredentialNotEligibleError) as info:
        require_eligible_credential(root, PID, operation="TASK")
    refusal = info.value
    rendered = " ".join(
        (
            str(refusal),
            repr(refusal),
            repr(vars(refusal)),
            str(refusal.__cause__),
            str(refusal.args),
        )
    )
    assert SECRET_MARKER not in rendered
    assert str(root) not in rendered and "auth.json" not in rendered
    assert set(vars(refusal)) == {"code", "profile_id", "state", "operation"}
    assert str(refusal) == "Codex credential refused (AUTH_FILE_CHANGED)"

    record = store.read()
    assert {field.name for field in dataclasses.fields(record)} == {
        "profile_id",
        "revision",
        "state",
        "reason_code",
        "auth_file_identity",
        "updated_at",
    }
    assert record.reason_code in REASON_CODES
    assert SECRET_MARKER not in repr(record)
    raw = (root / PID / STORE_FILE_NAME).read_bytes()
    assert SECRET_MARKER.encode() not in raw and str(root).encode() not in raw
    columns = sqlite3.connect(root / PID / STORE_FILE_NAME)
    try:
        names = {
            row[1]
            for table in ("state", "history")
            for row in columns.execute(f"PRAGMA table_info({table})")
        }
    finally:
        columns.close()
    assert names == {
        "singleton",
        "profile_id",
        "revision",
        "state",
        "reason_code",
        "auth_identity",
        "updated_at",
    }


def test_refusal_with_an_unknown_code_is_replaced_by_a_fixed_code() -> None:
    error = CredentialRefusal("anything with /secret/path", PID)
    assert error.code == "STORE_UNAVAILABLE"
    assert "secret" not in str(error)
