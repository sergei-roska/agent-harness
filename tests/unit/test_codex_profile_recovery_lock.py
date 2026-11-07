"""Offline tests for exact Codex profile recovery locks."""

from __future__ import annotations

import fcntl
import getpass
import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_harness.providers.codex.client import ClientLimits
from agent_harness.providers.codex.launch import ScopeSettings
from agent_harness.providers.codex.profile_recovery_lock import (
    ProfileRecoveryLockBusy,
    ProfileRecoveryLockError,
    acquire_profile_recovery_lock,
)
from agent_harness.providers.codex.recovery_capsule import (
    ProfilePaths,
    RecoveryCapsule,
    capture_recovery_capsule,
    capture_recovery_capsule_v2,
)


def _make_capsule(tmp_path: Path) -> RecoveryCapsule:
    uid = os.getuid()
    profiles_root = tmp_path / "profiles"
    profiles_root.mkdir(mode=0o700)
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir(mode=0o700)
    cgroup_root = tmp_path / "cgroup"
    cgroup_root.mkdir(mode=0o700)
    profile_root = profiles_root / "alpha"
    profile_root.mkdir(mode=0o700)
    codex_home = profile_root / "codex"
    codex_home.mkdir(mode=0o700)
    home = profile_root / "home"
    home.mkdir(mode=0o700)
    lock = profile_root / "profile.lock"
    lock.write_bytes(b"existing lock bytes\n")
    lock.chmod(0o600)
    binaries: dict[str, Path] = {}
    for name in ("codex", "systemd-run", "systemctl", "env"):
        binary = tmp_path / "bin" / name
        binary.parent.mkdir(exist_ok=True)
        binary.write_bytes(f"fixture-{name}\n".encode("ascii"))
        binary.chmod(0o700)
        binaries[name] = binary
    return capture_recovery_capsule(
        runtime_id="runtime.recovery",
        candidate_generation=1,
        adapter_identity="agent-harness-codex-v1",
        cli_identity="codex-cli-fixture-v1",
        codex_executable=binaries["codex"],
        profiles_root=profiles_root,
        profiles=(ProfilePaths("alpha", profile_root, codex_home, home, lock),),
        project_profiles=(("project.one", "alpha"),),
        runtime_uid=uid,
        runtime_username=getpass.getuser(),
        scope=ScopeSettings(
            systemd_run=binaries["systemd-run"],
            systemctl=binaries["systemctl"],
            env_binary=binaries["env"],
            runtime_dir=runtime_dir,
            cgroup_root=cgroup_root,
        ),
        client=ClientLimits(),
    )


def _lock_path(capsule: RecoveryCapsule) -> Path:
    return Path(capsule.profiles[0].lock.path)


def _as_v2(capsule: RecoveryCapsule, tmp_path: Path) -> RecoveryCapsule:
    binaries = {item.name: Path(item.identity.physical.path) for item in capsule.executables}
    busctl = tmp_path / "bin" / "busctl"
    busctl.write_bytes(b"fixture-busctl\n")
    busctl.chmod(0o700)
    return capture_recovery_capsule_v2(
        runtime_id=capsule.runtime_id,
        candidate_generation=capsule.candidate_generation,
        adapter_identity=capsule.adapter_identity,
        cli_identity=capsule.cli_identity,
        codex_executable=binaries["codex"],
        profiles_root=Path(capsule.profiles_root.path),
        profiles=tuple(
            ProfilePaths(
                item.profile_id,
                Path(item.profile_root.path),
                Path(item.codex_home.path),
                Path(item.home.path),
                Path(item.lock.path),
            )
            for item in capsule.profiles
        ),
        project_profiles=capsule.project_profiles,
        runtime_uid=capsule.runtime_uid,
        runtime_username=capsule.runtime_username,
        scope=ScopeSettings(
            systemd_run=binaries["systemd_run"],
            systemctl=binaries["systemctl"],
            env_binary=binaries["env"],
            runtime_dir=Path(capsule.runtime_dir.path),
            cgroup_root=Path(capsule.cgroup_root.path),
        ),
        client=ClientLimits(**capsule.client.model_dump()),
        busctl_executable=busctl,
    )


def test_acquire_holds_exact_existing_exclusive_lock_without_mutation(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    path = _lock_path(capsule)
    before = path.stat()
    content = path.read_bytes()
    guard = acquire_profile_recovery_lock(capsule, "alpha")
    try:
        competing_fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(competing_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(competing_fd)
        assert path.read_bytes() == content
        after = path.stat()
        assert (
            after.st_dev,
            after.st_ino,
            after.st_uid,
            stat.S_IMODE(after.st_mode),
            after.st_nlink,
            after.st_size,
            after.st_mtime_ns,
            after.st_ctime_ns,
        ) == (
            before.st_dev,
            before.st_ino,
            before.st_uid,
            stat.S_IMODE(before.st_mode),
            before.st_nlink,
            before.st_size,
            before.st_mtime_ns,
            before.st_ctime_ns,
        )
        guard.revalidate()
    finally:
        guard.release()
        guard.release()
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(fd)


def test_contention_is_distinct_and_release_holds_until_close(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    guard = acquire_profile_recovery_lock(capsule, "alpha")
    try:
        with pytest.raises(ProfileRecoveryLockBusy):
            acquire_profile_recovery_lock(capsule, "alpha")
    finally:
        guard.release()


def test_context_manager_and_unknown_profile_fail_closed(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    with acquire_profile_recovery_lock(capsule, "alpha") as guard:
        guard.revalidate()
    with pytest.raises(ProfileRecoveryLockError):
        guard.revalidate()
    with pytest.raises(ProfileRecoveryLockError, match="not in the recovery capsule"):
        acquire_profile_recovery_lock(capsule, "missing")


def test_v2_capsule_is_supported(tmp_path: Path) -> None:
    capsule = _as_v2(_make_capsule(tmp_path), tmp_path)
    with acquire_profile_recovery_lock(capsule, "alpha") as guard:
        guard.revalidate()


def test_missing_lock_is_not_created(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    path = _lock_path(capsule)
    path.unlink()
    with pytest.raises(ProfileRecoveryLockError):
        acquire_profile_recovery_lock(capsule, "alpha")
    assert not path.exists()


@pytest.mark.parametrize("replacement", ["symlink", "regular", "hardlink", "fifo"])
def test_unsafe_lock_replacements_fail_closed(tmp_path: Path, replacement: str) -> None:
    capsule = _make_capsule(tmp_path)
    path = _lock_path(capsule)
    original = path.with_name("profile.lock.original")
    path.rename(original)
    if replacement == "symlink":
        path.symlink_to(original)
    elif replacement == "regular":
        path.write_bytes(b"replacement")
        path.chmod(0o600)
    elif replacement == "hardlink":
        path.hardlink_to(original)
    else:
        os.mkfifo(path, 0o600)
    with pytest.raises(ProfileRecoveryLockError):
        acquire_profile_recovery_lock(capsule, "alpha")


def test_profile_and_profiles_root_replacements_fail_closed(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    profile_path = Path(capsule.profiles[0].profile_root.path)
    moved_profile = profile_path.with_name("alpha.old")
    profile_path.rename(moved_profile)
    profile_path.mkdir(mode=0o700)
    with pytest.raises(ProfileRecoveryLockError):
        acquire_profile_recovery_lock(capsule, "alpha")

    root = Path(capsule.profiles_root.path)
    moved_root = root.with_name("profiles.old")
    root.rename(moved_root)
    root.mkdir(mode=0o700)
    with pytest.raises(ProfileRecoveryLockError):
        acquire_profile_recovery_lock(capsule, "alpha")


def test_profiles_root_symlink_fails_closed(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    root = Path(capsule.profiles_root.path)
    moved_root = root.with_name("profiles.old")
    root.rename(moved_root)
    root.symlink_to(moved_root, target_is_directory=True)
    with pytest.raises(ProfileRecoveryLockError):
        acquire_profile_recovery_lock(capsule, "alpha")


def test_revalidation_detects_lock_replacement_while_held(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    path = _lock_path(capsule)
    guard = acquire_profile_recovery_lock(capsule, "alpha")
    try:
        moved = path.with_name("profile.lock.held")
        path.rename(moved)
        path.write_bytes(b"new lock")
        path.chmod(0o600)
        with pytest.raises(ProfileRecoveryLockError):
            guard.revalidate()
    finally:
        guard.release()


@pytest.mark.parametrize("field", ["st_uid", "st_mode"])
def test_wrong_lock_owner_or_mode_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, field: str
) -> None:
    capsule = _make_capsule(tmp_path)
    real_fstat = os.fstat
    lock_inode = capsule.profiles[0].lock.inode

    def altered_fstat(fd: int) -> os.stat_result:
        info = real_fstat(fd)
        if info.st_ino != lock_inode:
            return info
        values = {name: getattr(info, name) for name in dir(info) if name.startswith("st_")}
        if field == "st_uid":
            values[field] = capsule.runtime_uid + 1
        else:
            values[field] = stat.S_IFREG | 0o640
        return SimpleNamespace(**values)  # type: ignore[return-value]

    monkeypatch.setattr(
        "agent_harness.providers.codex.profile_recovery_lock.os.fstat", altered_fstat
    )
    with pytest.raises(ProfileRecoveryLockError):
        acquire_profile_recovery_lock(capsule, "alpha")


def test_capsule_identity_mismatch_fails_closed(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    bad_lock = capsule.profiles[0].lock.model_copy(
        update={"inode": capsule.profiles[0].lock.inode + 1}
    )
    bad_profile = capsule.profiles[0].model_copy(update={"lock": bad_lock})
    bad_capsule = capsule.model_copy(update={"profiles": (bad_profile,)})
    with pytest.raises(ProfileRecoveryLockError):
        acquire_profile_recovery_lock(bad_capsule, "alpha")
