"""Acquire an exact pre-existing Codex profile lock during offline recovery."""

from __future__ import annotations

import fcntl
import os
import stat
from pathlib import Path
from types import TracebackType
from typing import Self

from agent_harness.providers.codex.recovery_capsule import (
    Capsule,
    PhysicalIdentity,
    ProfileIdentity,
    RecoveryCapsule,
    RecoveryCapsuleV2,
)


class ProfileRecoveryLockError(RuntimeError):
    """A recovery lock could not be validated or acquired safely."""


class ProfileRecoveryLockBusy(ProfileRecoveryLockError):
    """The exact profile lock is held by another process."""


def _identity_matches(info: os.stat_result, identity: PhysicalIdentity) -> bool:
    kind_matches = (
        stat.S_ISDIR(info.st_mode) if identity.kind == "directory" else stat.S_ISREG(info.st_mode)
    )
    return (
        kind_matches
        and info.st_dev == identity.device
        and info.st_ino == identity.inode
        and info.st_uid == identity.owner_uid
        and stat.S_IMODE(info.st_mode) == identity.mode
    )


def _open_directory_path(path: str) -> int:
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        raise ProfileRecoveryLockError("profile recovery lock is unsupported")
    parts = Path(path).parts[1:]
    if not parts:
        raise ProfileRecoveryLockError("profile recovery path is invalid")
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_DIRECTORY | os.O_NOFOLLOW
    current = os.open("/", flags)
    try:
        for part in parts:
            next_fd = os.open(part, flags, dir_fd=current)
            os.close(current)
            current = next_fd
        return current
    except OSError as error:
        os.close(current)
        raise ProfileRecoveryLockError("profile recovery path is unresolved") from error


def _check_directory(fd: int, identity: PhysicalIdentity) -> None:
    if not _identity_matches(os.fstat(fd), identity):
        raise ProfileRecoveryLockError("profile recovery directory identity changed")


class HeldProfileRecoveryLock:
    """A held lock plus directory anchors for explicit recovery revalidation."""

    def __init__(
        self,
        capsule: Capsule,
        profile: ProfileIdentity,
        profiles_root_fd: int,
        profile_root_fd: int,
        lock_fd: int,
    ) -> None:
        self._capsule = capsule
        self._profile = profile
        self._profiles_root_fd = profiles_root_fd
        self._profile_root_fd = profile_root_fd
        self._lock_fd = lock_fd
        self._released = False

    def revalidate(self) -> None:
        """Confirm the named root, profile, and lock still identify held objects."""
        if self._released:
            raise ProfileRecoveryLockError("profile recovery lock is released")
        root_fd = -1
        profile_fd = -1
        named_lock_fd = -1
        try:
            _check_directory(self._profiles_root_fd, self._capsule.profiles_root)
            _check_directory(self._profile_root_fd, self._profile.profile_root)
            root_fd = _open_directory_path(self._capsule.profiles_root.path)
            _check_directory(root_fd, self._capsule.profiles_root)
            profile_fd = os.open(
                self._profile.profile_id,
                os.O_RDONLY | os.O_CLOEXEC | os.O_DIRECTORY | os.O_NOFOLLOW,
                dir_fd=root_fd,
            )
            _check_directory(profile_fd, self._profile.profile_root)
            if os.fstat(profile_fd).st_ino != os.fstat(self._profile_root_fd).st_ino:
                raise ProfileRecoveryLockError("profile recovery directory was replaced")
            named_lock_fd = os.open(
                "profile.lock",
                os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0),
                dir_fd=profile_fd,
            )
            lock_info = os.fstat(self._lock_fd)
            named_info = os.fstat(named_lock_fd)
            if (
                not _identity_matches(lock_info, self._profile.lock)
                or lock_info.st_nlink != 1
                or named_info.st_dev != lock_info.st_dev
                or named_info.st_ino != lock_info.st_ino
                or not _identity_matches(named_info, self._profile.lock)
                or named_info.st_nlink != 1
            ):
                raise ProfileRecoveryLockError("profile recovery lock identity changed")
        except ProfileRecoveryLockError:
            raise
        except OSError as error:
            raise ProfileRecoveryLockError("profile recovery lock path is unresolved") from error
        finally:
            for fd in (named_lock_fd, profile_fd, root_fd):
                if fd >= 0:
                    os.close(fd)

    def release(self) -> None:
        """Close the lock and all retained directory descriptors once."""
        if self._released:
            return
        self._released = True
        for fd in (self._lock_fd, self._profile_root_fd, self._profiles_root_fd):
            try:
                os.close(fd)
            except OSError:
                pass

    def __enter__(self) -> Self:
        if self._released:
            raise ProfileRecoveryLockError("profile recovery lock is released")
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.release()


def acquire_profile_recovery_lock(capsule: Capsule, profile_id: str) -> HeldProfileRecoveryLock:
    """Acquire the exact pre-existing lock named by a validated recovery capsule."""
    if type(capsule) not in (RecoveryCapsule, RecoveryCapsuleV2):
        raise ProfileRecoveryLockError("unsupported recovery capsule")
    try:
        capsule = type(capsule).model_validate(capsule.model_dump(mode="python"))
    except (TypeError, ValueError) as error:
        raise ProfileRecoveryLockError("recovery capsule is invalid") from error
    if type(profile_id) is not str:
        raise ProfileRecoveryLockError("selected profile is invalid")
    profile = next((item for item in capsule.profiles if item.profile_id == profile_id), None)
    if profile is None:
        raise ProfileRecoveryLockError("selected profile is not in the recovery capsule")
    profiles_root_fd = -1
    profile_root_fd = -1
    lock_fd = -1
    try:
        profiles_root_fd = _open_directory_path(capsule.profiles_root.path)
        _check_directory(profiles_root_fd, capsule.profiles_root)
        profile_root_fd = os.open(
            profile_id,
            os.O_RDONLY | os.O_CLOEXEC | os.O_DIRECTORY | os.O_NOFOLLOW,
            dir_fd=profiles_root_fd,
        )
        _check_directory(profile_root_fd, profile.profile_root)
        if capsule.profiles_root.owner_uid != capsule.runtime_uid:
            raise ProfileRecoveryLockError("recovery profiles root owner is unsafe")
        if (
            profile.profile_root.owner_uid != capsule.runtime_uid
            or profile.profile_root.mode != 0o700
            or profile.lock.owner_uid != capsule.runtime_uid
            or profile.lock.mode != 0o600
        ):
            raise ProfileRecoveryLockError("recovery profile identity is unsafe")
        lock_fd = os.open(
            "profile.lock",
            os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0),
            dir_fd=profile_root_fd,
        )
        lock_info = os.fstat(lock_fd)
        if not _identity_matches(lock_info, profile.lock) or lock_info.st_nlink != 1:
            raise ProfileRecoveryLockError("profile recovery lock identity changed")
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ProfileRecoveryLockBusy("profile recovery lock is busy") from error
        guard = HeldProfileRecoveryLock(
            capsule, profile, profiles_root_fd, profile_root_fd, lock_fd
        )
        profiles_root_fd = profile_root_fd = lock_fd = -1
        try:
            guard.revalidate()
        except BaseException:
            guard.release()
            raise
        return guard
    except ProfileRecoveryLockError:
        raise
    except OSError as error:
        raise ProfileRecoveryLockError("profile recovery lock is unresolved") from error
    finally:
        for fd in (lock_fd, profile_root_fd, profiles_root_fd):
            if fd >= 0:
                os.close(fd)
