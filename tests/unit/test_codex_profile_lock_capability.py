"""Offline tests for acquisition-backed profile lock duplication."""

from __future__ import annotations

import fcntl
import os
from pathlib import Path

import pytest

from agent_harness.providers.codex import launch as launch_module
from agent_harness.providers.codex.launch import (
    ProfileLock,
    ScopeLaunch,
    ScopeSettings,
    try_lock_profile,
)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "profiles"
    path.mkdir()
    return path


def test_supervisor_duplicates_share_the_acquired_flock_until_last_release(root: Path) -> None:
    lock = try_lock_profile(root, "p1")
    assert lock is not None
    first = lock.duplicate_for_supervisor()
    second = lock.duplicate_for_supervisor()
    assert first.held and second.held
    first.revalidate()
    second.revalidate()
    scope = ScopeLaunch(ScopeSettings(), first, "a2")
    assert isinstance(scope.lock, ProfileLock)
    assert scope.lock.fd == first.fd
    assert scope.unit == "agent-harness-p1-a2"

    lock.release()
    assert try_lock_profile(root, "p1") is None
    first.release()
    assert try_lock_profile(root, "p1") is None
    second.revalidate()
    second.release()

    reacquired = try_lock_profile(root, "p1")
    assert reacquired is not None
    reacquired.release()


def test_duplicate_refuses_when_another_open_description_reacquired_the_flock(root: Path) -> None:
    lock = try_lock_profile(root, "p1")
    assert lock is not None
    fcntl.flock(lock.fd, fcntl.LOCK_UN)

    competitor = try_lock_profile(root, "p1")
    assert competitor is not None
    with pytest.raises(ValueError, match="active exclusive ownership"):
        lock.duplicate_for_supervisor()

    competitor.release()
    lock.release()


def test_raw_profile_lock_descriptor_cannot_mint_supervisor_capability(root: Path) -> None:
    acquired = try_lock_profile(root, "p1")
    assert acquired is not None
    borrowed_fd = acquired.fd
    uncredentialed = ProfileLock(borrowed_fd, "p1", acquired.path)
    with pytest.raises(ValueError, match="acquisition capability"):
        uncredentialed.duplicate_for_supervisor()
    acquired.release()


def test_released_profile_lock_cannot_be_duplicated(root: Path) -> None:
    lock = try_lock_profile(root, "p1")
    assert lock is not None
    lock.release()
    with pytest.raises(ValueError, match="active acquisition capability"):
        lock.duplicate_for_supervisor()


def test_profile_lock_duplicate_refuses_invalid_and_reused_descriptor(root: Path) -> None:
    lock = try_lock_profile(root, "p1")
    assert lock is not None
    fd = lock.fd
    os.close(fd)
    with pytest.raises(ValueError, match="descriptor is invalid"):
        lock.duplicate_for_supervisor()
    lock.release()

    lock = try_lock_profile(root, "p1")
    assert lock is not None
    fd = lock.fd
    os.close(fd)
    opened_fd = os.open(lock.path, os.O_RDWR | os.O_CLOEXEC)
    if opened_fd != fd:
        os.dup2(opened_fd, fd)
        os.close(opened_fd)
    reused_fd = fd
    try:
        with pytest.raises(ValueError, match="flock acquisition"):
            lock.duplicate_for_supervisor()
        lock.release()
        os.fstat(reused_fd)
    finally:
        os.close(reused_fd)


def test_release_does_not_close_same_file_replacement_when_ofd_query_is_unavailable(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = try_lock_profile(root, "p1")
    assert lock is not None
    fd = lock.fd
    os.close(fd)
    opened_fd = os.open(lock.path, os.O_RDWR | os.O_CLOEXEC)
    if opened_fd != fd:
        os.dup2(opened_fd, fd)
        os.close(opened_fd)
    monkeypatch.setattr(launch_module, "_same_open_file_description", lambda _left, _right: None)

    lock.release()
    assert lock.held
    os.fstat(fd)
    assert try_lock_profile(root, "p1") is None

    monkeypatch.undo()
    lock.release()
    assert not lock.held
    reacquired = try_lock_profile(root, "p1")
    assert reacquired is not None
    reacquired.release()
    os.close(fd)


def test_profile_lock_duplicate_refuses_changed_path_identity(root: Path) -> None:
    lock = try_lock_profile(root, "p1")
    assert lock is not None
    lock.path.unlink()
    lock.path.touch(mode=0o600)
    with pytest.raises(ValueError, match="path identity changed"):
        lock.duplicate_for_supervisor()
    lock.release()
