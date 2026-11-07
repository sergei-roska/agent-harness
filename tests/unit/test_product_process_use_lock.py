"""Offline tests for owner-side profile-lock capability binding."""

from __future__ import annotations

import fcntl
import getpass
import os
import stat
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from agent_harness.providers.codex.client import ClientLimits
from agent_harness.providers.codex.launch import (
    ProfileLock,
    ProfileLockDuplicate,
    ScopeSettings,
    try_lock_profile,
)
from agent_harness.providers.codex.recovery_capsule import (
    ProfilePaths,
    RecoveryCapsuleV2,
    capsule_sha256,
    capture_recovery_capsule_v2,
)
from agent_harness.runtime.product_process_use_lock import (
    ProfileLockDuplicateCleanupError,
    duplicate_process_use_profile_lock,
)
from agent_harness.runtime.product_process_use_requests import (
    HeldProfileLockIdentity,
    QuotaProcessUseLaunchRequest,
)


def _capsule(tmp_path: Path) -> RecoveryCapsuleV2:
    uid = os.getuid()
    profiles_root = tmp_path / "profiles"
    profiles_root.mkdir(mode=0o700)
    profile_root = profiles_root / "alpha"
    profile_root.mkdir(mode=0o700)
    codex_home = profile_root / "codex"
    codex_home.mkdir(mode=0o700)
    home = profile_root / "home"
    home.mkdir(mode=0o700)
    lock = profile_root / "profile.lock"
    lock.touch(mode=0o600)
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir(mode=0o700)
    cgroup_root = tmp_path / "cgroup"
    cgroup_root.mkdir(mode=0o700)
    binaries: dict[str, Path] = {}
    for name in ("codex", "systemd-run", "systemctl", "env", "busctl"):
        binary = tmp_path / "bin" / name
        binary.parent.mkdir(exist_ok=True)
        binary.write_bytes(f"fixture-{name}\n".encode("ascii"))
        binary.chmod(0o700)
        binaries[name] = binary
    return capture_recovery_capsule_v2(
        runtime_id="runtime.test",
        candidate_generation=4,
        adapter_identity="agent-harness-codex-v1",
        cli_identity="codex-cli-fixture-v1",
        codex_executable=binaries["codex"],
        busctl_executable=binaries["busctl"],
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


def _request(capsule: RecoveryCapsuleV2, **overrides: object) -> QuotaProcessUseLaunchRequest:
    profile = capsule.profiles[0]
    lock = Path(profile.lock.path).stat()
    values: dict[str, object] = {
        "request_id": "request.one",
        "runtime_id": capsule.runtime_id,
        "generation_id": str(capsule.candidate_generation),
        "capsule_digest": capsule_sha256(capsule),
        "provider_id": "provider.codex",
        "profile_id": profile.profile_id,
        "settings_digest": "b" * 64,
        "argv": ("/usr/bin/codex", "app-server"),
        "environment": {"PATH": "/usr/bin"},
        "cwd": "/tmp/project",
        "profile_lock": HeldProfileLockIdentity(
            profile.profile_id,
            lock.st_dev,
            lock.st_ino,
            lock.st_uid,
            stat.S_IFMT(lock.st_mode),
            stat.S_IMODE(lock.st_mode),
            lock.st_nlink,
        ),
        "observation_id": "observation.one",
    }
    values.update(overrides)
    return QuotaProcessUseLaunchRequest(**values)  # type: ignore[arg-type]


def _duplicate(
    capsule: RecoveryCapsuleV2,
    request: QuotaProcessUseLaunchRequest,
    source: ProfileLock,
) -> ProfileLockDuplicate:
    return duplicate_process_use_profile_lock(
        request,
        source,
        expected_runtime_id=capsule.runtime_id,
        expected_generation_id=str(capsule.candidate_generation),
        expected_capsule_digest=capsule_sha256(capsule),
        expected_capsule=capsule,
        expected_profile=capsule.profiles[0],
    )


def test_success_returns_independent_duplicate_and_source_can_release(tmp_path: Path) -> None:
    capsule = _capsule(tmp_path)
    request = _request(capsule)
    source = try_lock_profile(Path(capsule.profiles_root.path), "alpha")
    assert source is not None
    duplicate = _duplicate(capsule, request, source)
    try:
        assert duplicate is not source
        source.release()
        duplicate.revalidate()
        competing_fd = os.open(capsule.profiles[0].lock.path, os.O_RDONLY)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(competing_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(competing_fd)
    finally:
        duplicate.release()
        source.release()


@pytest.mark.parametrize(
    "overrides",
    [
        {"runtime_id": "runtime.other"},
        {"generation_id": "5"},
        {"capsule_digest": "f" * 64},
        {"profile_lock": HeldProfileLockIdentity("alpha", 1, 2, 3, 4, 5, 1)},
    ],
)
def test_wrong_request_pins_and_metadata_refuse(
    tmp_path: Path, overrides: dict[str, object]
) -> None:
    capsule = _capsule(tmp_path)
    request = _request(capsule, **overrides)
    source = try_lock_profile(Path(capsule.profiles_root.path), "alpha")
    assert source is not None
    try:
        with pytest.raises(ValueError):
            _duplicate(capsule, request, source)
    finally:
        source.release()


def test_wrong_expected_capsule_generation_or_profile_refuses(tmp_path: Path) -> None:
    capsule = _capsule(tmp_path)
    request = _request(capsule)
    source = try_lock_profile(Path(capsule.profiles_root.path), "alpha")
    assert source is not None
    try:
        with pytest.raises(ValueError, match="generation"):
            duplicate_process_use_profile_lock(
                request,
                source,
                expected_runtime_id=capsule.runtime_id,
                expected_generation_id="5",
                expected_capsule_digest=capsule_sha256(capsule),
                expected_capsule=capsule,
                expected_profile=capsule.profiles[0],
            )
        with pytest.raises(ValueError, match="expected profile"):
            duplicate_process_use_profile_lock(
                request,
                source,
                expected_runtime_id=capsule.runtime_id,
                expected_generation_id=str(capsule.candidate_generation),
                expected_capsule_digest=capsule_sha256(capsule),
                expected_capsule=capsule,
                expected_profile=capsule.profiles[0].model_copy(update={"profile_id": "other"}),
            )
    finally:
        source.release()


def test_wrong_selected_profile_and_root_refuse(tmp_path: Path) -> None:
    capsule = _capsule(tmp_path)
    request = _request(capsule)
    wrong_profile = replace(
        request,
        profile_id="other",
        profile_lock=replace(request.profile_lock, profile_id="other"),
    )
    source = try_lock_profile(Path(capsule.profiles_root.path), "alpha")
    assert source is not None
    try:
        with pytest.raises(ValueError, match="expected profile"):
            _duplicate(capsule, wrong_profile, source)
        assert source._acquisition is not None
        source._acquisition.root_path = tmp_path / "other-root"
        with pytest.raises(ValueError, match="profile lock path is unavailable or changed"):
            _duplicate(capsule, request, source)
    finally:
        if source._acquisition is not None:
            source._acquisition.root_path = Path(capsule.profiles_root.path)
        source.release()


def test_raw_unwitnessed_profile_lock_refuses(tmp_path: Path) -> None:
    capsule = _capsule(tmp_path)
    request = _request(capsule)
    fd = os.open(capsule.profiles[0].lock.path, os.O_RDWR)
    raw = ProfileLock(fd, "alpha", Path(capsule.profiles[0].lock.path))
    with pytest.raises(ValueError, match="acquisition capability"):
        _duplicate(capsule, request, raw)
    raw.release()


def test_unlock_with_competing_ofd_refuses(tmp_path: Path) -> None:
    capsule = _capsule(tmp_path)
    request = _request(capsule)
    source = try_lock_profile(Path(capsule.profiles_root.path), "alpha")
    assert source is not None
    competing_fd = os.open(capsule.profiles[0].lock.path, os.O_RDONLY)
    try:
        fcntl.flock(source.fd, fcntl.LOCK_UN)
        fcntl.flock(competing_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(ValueError, match="active exclusive ownership"):
            _duplicate(capsule, request, source)
    finally:
        os.close(competing_fd)
        source.release()


def test_stale_replaced_lock_path_refuses(tmp_path: Path) -> None:
    capsule = _capsule(tmp_path)
    request = _request(capsule)
    source = try_lock_profile(Path(capsule.profiles_root.path), "alpha")
    assert source is not None
    path = Path(capsule.profiles[0].lock.path)
    path.rename(path.with_name("profile.lock.old"))
    path.touch(mode=0o600)
    try:
        with pytest.raises(ValueError, match="physical path identity changed"):
            _duplicate(capsule, request, source)
    finally:
        source.release()


def test_unsupported_ofd_query_refuses_without_releasing_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_harness.providers.codex import launch

    capsule = _capsule(tmp_path)
    request = _request(capsule)
    source = try_lock_profile(Path(capsule.profiles_root.path), "alpha")
    assert source is not None
    monkeypatch.setattr(launch, "_same_open_file_description", lambda left, right: None)
    try:
        with pytest.raises(ValueError, match="descriptor no longer matches"):
            _duplicate(capsule, request, source)
        assert source.held
    finally:
        monkeypatch.undo()
        source.release()


def test_post_duplicate_exception_closes_only_helper_descriptors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agent_harness.runtime.product_process_use_lock as bridge

    capsule = _capsule(tmp_path)
    request = _request(capsule)
    source = try_lock_profile(Path(capsule.profiles_root.path), "alpha")
    assert source is not None
    verify: Callable[[RecoveryCapsuleV2], None] = getattr(
        bridge, "verify_capsule_physical_identities"
    )
    calls = 0

    def fail_after_duplicate(value: RecoveryCapsuleV2) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise ValueError("injected post-duplicate verification failure")
        verify(value)

    monkeypatch.setattr(bridge, "verify_capsule_physical_identities", fail_after_duplicate)
    try:
        with pytest.raises(ValueError, match="injected post-duplicate"):
            _duplicate(capsule, request, source)
        assert source.held
        source.validate_for_supervisor()
        assert calls == 2
    finally:
        source.release()


def test_unproven_duplicate_cleanup_remains_visible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agent_harness.runtime.product_process_use_lock as bridge
    from agent_harness.providers.codex import launch

    capsule = _capsule(tmp_path)
    request = _request(capsule)
    source = try_lock_profile(Path(capsule.profiles_root.path), "alpha")
    assert source is not None
    verify: Callable[[RecoveryCapsuleV2], None] = getattr(
        bridge, "verify_capsule_physical_identities"
    )
    calls = 0

    def fail_and_remove_ofd_proof(value: RecoveryCapsuleV2) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            monkeypatch.setattr(launch, "_same_open_file_description", lambda left, right: None)
            raise ValueError("injected post-duplicate verification failure")
        verify(value)

    monkeypatch.setattr(bridge, "verify_capsule_physical_identities", fail_and_remove_ofd_proof)
    retained: ProfileLockDuplicate | None = None
    try:
        with pytest.raises(ProfileLockDuplicateCleanupError) as error:
            _duplicate(capsule, request, source)
        retained = error.value.duplicate
        assert retained.held
        assert source.held
    finally:
        monkeypatch.undo()
        if retained is not None:
            retained.release()
        source.release()


def test_fd_replacement_refuses(tmp_path: Path) -> None:
    capsule = _capsule(tmp_path)
    request = _request(capsule)
    source = try_lock_profile(Path(capsule.profiles_root.path), "alpha")
    assert source is not None
    original_fd = source.fd
    replacement = os.open("/dev/null", os.O_RDONLY)
    os.dup2(replacement, original_fd)
    os.close(replacement)
    try:
        with pytest.raises(ValueError, match="descriptor no longer matches"):
            _duplicate(capsule, request, source)
    finally:
        os.close(original_fd)
        source._fd = None
        if source._acquisition is not None:
            source._acquisition.close()
