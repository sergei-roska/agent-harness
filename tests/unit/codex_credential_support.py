"""Offline test support for seeding Codex credential eligibility records.

Writes a non-secret marker as auth.json (the Harness never reads its content) and walks the
real store through ABSENT -> PRESENT_UNVERIFIED -> ELIGIBLE. The private promotion is used
directly because the verification transition is async; tests of the transition itself use the
public `verify_authentication` with a fake verifier.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from agent_harness.providers.codex.credential_store import (
    STORE_FILE_NAME,
    CodexCredentialStore,
    CredentialEligibilityRecord,
)
from agent_harness.providers.codex.profile_home import (
    CodexAuthFileIdentity,
    inspect_auth_file_identity,
    prepare_profile_home,
)

AUTH_MARKER = "non-secret test marker"


def write_marker_auth_file(root: Path, profile_id: str) -> Path:
    layout = prepare_profile_home(root, profile_id)
    path = layout.codex_home / "auth.json"
    path.write_text(AUTH_MARKER, encoding="ascii")
    path.chmod(0o600)
    return path


def seed_present_unverified(root: Path, profile_id: str) -> CodexCredentialStore:
    layout = prepare_profile_home(root, profile_id)
    store = CodexCredentialStore.initialize(layout.profile_dir, profile_id)
    if not (layout.codex_home / "auth.json").exists():
        write_marker_auth_file(root, profile_id)
    identity = inspect_auth_file_identity(layout)
    assert identity is not None
    record = store.read()
    store.transition(
        expected_revision=record.revision,
        to_state="PRESENT_UNVERIFIED",
        reason_code="AUTH_FILE_OBSERVED",
        auth_file_identity=identity,
    )
    return store


def seed_eligible(root: Path, profile_id: str) -> CredentialEligibilityRecord:
    """Create the record and auth.json marker for a profile and leave it ELIGIBLE."""
    store = seed_present_unverified(root, profile_id)
    record = store.read()
    identity: CodexAuthFileIdentity | None = record.auth_file_identity
    assert identity is not None
    return store._promote_to_eligible(
        expected_revision=record.revision, auth_file_identity=identity
    )


GATE_CASES: tuple[str, ...] = (
    "ABSENT",
    "PRESENT_UNVERIFIED",
    "QUARANTINED",
    "MISSING",
    "CORRUPT",
    "MISMATCH",
    "CHANGED",
)
GATE_REASONS = {
    "ABSENT": "STATE_ABSENT",
    "PRESENT_UNVERIFIED": "STATE_PRESENT_UNVERIFIED",
    "QUARANTINED": "STATE_QUARANTINED",
    "MISSING": "RECORD_MISSING",
    "CORRUPT": "RECORD_CORRUPT",
    "MISMATCH": "PROFILE_MISMATCH",
    "CHANGED": "AUTH_FILE_CHANGED",
}


def break_eligibility(root: Path, profile_id: str, case: str) -> None:
    """Move a seeded ELIGIBLE profile into one refusal case (see GATE_REASONS)."""
    layout = prepare_profile_home(root, profile_id)
    store_path = layout.profile_dir / STORE_FILE_NAME
    store = CodexCredentialStore.open_existing(layout.profile_dir, profile_id)
    record = store.read()
    if case == "PRESENT_UNVERIFIED":
        store.transition(
            expected_revision=record.revision,
            to_state="PRESENT_UNVERIFIED",
            reason_code="VERIFICATION_STARTED",
            auth_file_identity=record.auth_file_identity,
        )
    elif case in ("QUARANTINED", "ABSENT"):
        after = store.transition(
            expected_revision=record.revision,
            to_state="QUARANTINED",
            reason_code="AUTH_FILE_UNSAFE",
            auth_file_identity=None,
        )
        if case == "ABSENT":
            store.transition(
                expected_revision=after.revision,
                to_state="ABSENT",
                reason_code="OPERATOR_RECOVERY",
                auth_file_identity=None,
            )
    elif case == "MISSING":
        store_path.unlink()
    elif case == "CORRUPT":
        store_path.write_bytes(b"\x00" * 4096)
    elif case == "MISMATCH":
        other = prepare_profile_home(root, "profile.other")
        CodexCredentialStore.initialize(other.profile_dir, "profile.other")
        shutil.copyfile(other.profile_dir / STORE_FILE_NAME, store_path)
        store_path.chmod(0o600)
    elif case == "CHANGED":
        auth = layout.codex_home / "auth.json"
        auth.write_text(AUTH_MARKER + " (changed after verification)", encoding="ascii")
    else:
        raise ValueError(case)
