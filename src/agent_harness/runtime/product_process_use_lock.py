"""Owner-side verification and duplication of a borrowed Codex profile lock."""

from __future__ import annotations

import os
import stat
from pathlib import Path

from agent_harness.providers.codex.launch import ProfileLock, ProfileLockDuplicate
from agent_harness.providers.codex.recovery_capsule import (
    ProfileIdentity,
    RecoveryCapsuleV2,
    capsule_sha256,
    verify_capsule_physical_identities,
)
from agent_harness.runtime.product_process_use_requests import (
    QuotaProcessUseLaunchRequest,
    TaskProcessUseLaunchRequest,
)


class ProfileLockDuplicateCleanupError(RuntimeError):
    """A failed recheck left a helper-owned duplicate that could not be released."""

    def __init__(self, duplicate: ProfileLockDuplicate) -> None:
        super().__init__("profile-lock duplicate release could not be proven complete")
        self.duplicate = duplicate


def _matches_pins(
    lock: ProfileLock,
    request: TaskProcessUseLaunchRequest | QuotaProcessUseLaunchRequest,
    capsule: RecoveryCapsuleV2,
) -> bool:
    profile = next(
        (item for item in capsule.profiles if item.profile_id == request.profile_id), None
    )
    if profile is None:
        return False
    info = os.fstat(lock.fd)
    identity = request.profile_lock
    return (
        lock.profile_id == request.profile_id == profile.profile_id
        and lock.path == Path(profile.lock.path)
        and identity.profile_id == profile.profile_id
        and identity.device == info.st_dev == profile.lock.device
        and identity.inode == info.st_ino == profile.lock.inode
        and identity.uid == info.st_uid == profile.lock.owner_uid
        and identity.file_type == stat.S_IFMT(info.st_mode) == stat.S_IFREG
        and identity.mode == stat.S_IMODE(info.st_mode) == profile.lock.mode
        and identity.link_count == info.st_nlink == 1
    )


def duplicate_process_use_profile_lock(
    request: TaskProcessUseLaunchRequest | QuotaProcessUseLaunchRequest,
    lock_source: ProfileLock,
    *,
    expected_runtime_id: str,
    expected_generation_id: str,
    expected_capsule_digest: str,
    expected_capsule: RecoveryCapsuleV2,
    expected_profile: ProfileIdentity,
) -> ProfileLockDuplicate:
    """Return an owner-owned duplicate bound to independently verified capsule pins."""
    if type(request) not in (TaskProcessUseLaunchRequest, QuotaProcessUseLaunchRequest):
        raise TypeError("request must be an exact process-use launch request")
    if type(lock_source) is not ProfileLock:
        raise TypeError("lock source must be a witnessed ProfileLock")
    if type(expected_capsule) is not RecoveryCapsuleV2:
        raise TypeError("expected capsule must be a verified RecoveryCapsuleV2")
    if type(expected_profile) is not ProfileIdentity:
        raise TypeError("expected profile must be an exact capsule ProfileIdentity")
    capsule_profile = next(
        (item for item in expected_capsule.profiles if item.profile_id == request.profile_id), None
    )
    if capsule_profile is None or expected_profile != capsule_profile:
        raise ValueError("expected profile does not match the capsule profile pin")
    if (
        expected_runtime_id != expected_capsule.runtime_id
        or request.runtime_id != expected_runtime_id
        or expected_generation_id != str(expected_capsule.candidate_generation)
        or request.generation_id != expected_generation_id
        or expected_capsule_digest != capsule_sha256(expected_capsule)
        or request.capsule_digest != expected_capsule_digest
    ):
        raise ValueError("request does not match the expected Runtime, generation, or capsule")

    verify_capsule_physical_identities(expected_capsule)
    lock_source.validate_for_supervisor()
    if not _matches_pins(lock_source, request, expected_capsule):
        raise ValueError("borrowed profile lock does not match the pinned capsule identity")

    duplicate = lock_source.duplicate_for_supervisor()
    try:
        verify_capsule_physical_identities(expected_capsule)
        duplicate.validate_for_supervisor()
        if not _matches_pins(duplicate, request, expected_capsule):
            raise ValueError("duplicated profile lock does not match the pinned capsule identity")
        return duplicate
    except BaseException as error:
        try:
            duplicate.release()
        except BaseException as cleanup_error:
            if duplicate.held:
                raise ProfileLockDuplicateCleanupError(duplicate) from cleanup_error
            raise
        if duplicate.held:
            raise ProfileLockDuplicateCleanupError(duplicate) from error
        raise


__all__ = ["ProfileLockDuplicateCleanupError", "duplicate_process_use_profile_lock"]
