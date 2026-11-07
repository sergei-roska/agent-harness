"""Offline Codex recovery capsule contract and capture tests."""

from __future__ import annotations

import getpass
import hashlib
import json
import os
import stat
from pathlib import Path

import pytest
from pydantic import ValidationError

from agent_harness.providers.codex import recovery_capsule as capsule_module
from agent_harness.providers.codex.client import ClientLimits
from agent_harness.providers.codex.launch import ScopeSettings
from agent_harness.providers.codex.recovery_capsule import (
    MAX_RECOVERY_CAPSULE_BYTES,
    MAX_RECOVERY_PATH_BYTES,
    MAX_RECOVERY_PROFILES,
    PhysicalIdentity,
    ProfilePaths,
    RecoveryCapsule,
    canonical_capsule_bytes,
    capsule_sha256,
    capture_recovery_capsule,
    decode_capsule,
    load_recovery_capsule,
    store_recovery_capsule,
    verify_capsule_digest,
    verify_capsule_physical_identities,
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
    lock.touch(mode=0o600)
    executable_paths: dict[str, Path] = {}
    for name in ("codex", "systemd-run", "systemctl", "env"):
        executable = tmp_path / "bin" / name
        executable.parent.mkdir(exist_ok=True)
        executable.write_bytes(f"fixture-{name}\n".encode("ascii"))
        executable.chmod(0o700)
        executable_paths[name] = executable
    return capture_recovery_capsule(
        runtime_id="runtime.capsule",
        candidate_generation=3,
        adapter_identity="agent-harness-codex-v1",
        cli_identity="codex-cli-fixture-v1",
        codex_executable=executable_paths["codex"],
        profiles_root=profiles_root,
        profiles=(ProfilePaths("alpha", profile_root, codex_home, home, lock),),
        project_profiles=(("project.one", "alpha"),),
        runtime_uid=uid,
        runtime_username=getpass.getuser(),
        scope=ScopeSettings(
            systemd_run=executable_paths["systemd-run"],
            systemctl=executable_paths["systemctl"],
            env_binary=executable_paths["env"],
            runtime_dir=runtime_dir,
            cgroup_root=cgroup_root,
        ),
        client=ClientLimits(),
    )


def _recapture(capsule: RecoveryCapsule) -> RecoveryCapsule:
    executables = {item.name: Path(item.identity.physical.path) for item in capsule.executables}
    return capture_recovery_capsule(
        runtime_id=capsule.runtime_id,
        candidate_generation=capsule.candidate_generation,
        adapter_identity=capsule.adapter_identity,
        cli_identity=capsule.cli_identity,
        codex_executable=executables["codex"],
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
            systemd_run=executables["systemd_run"],
            systemctl=executables["systemctl"],
            env_binary=executables["env"],
            launcher_path=capsule.scope.launcher_path,
            runtime_dir=Path(capsule.scope.runtime_dir),
            cgroup_root=Path(capsule.scope.cgroup_root),
            command_timeout=capsule.scope.command_timeout,
            stop_timeout=capsule.scope.stop_timeout,
            kill_wait=capsule.scope.kill_wait,
            join_timeout=capsule.scope.join_timeout,
            poll_interval=capsule.scope.poll_interval,
        ),
        client=ClientLimits(**capsule.client.model_dump()),
    )


def test_capture_is_deterministic_canonical_and_secret_free(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    first = canonical_capsule_bytes(capsule)
    rebuilt = _recapture(capsule)
    second = canonical_capsule_bytes(rebuilt)
    assert first == second
    assert capsule_sha256(capsule) == capsule_sha256(rebuilt)
    assert first.isascii()
    assert hashlib.sha256(first).hexdigest() == capsule_sha256(capsule)
    assert verify_capsule_digest(first, capsule_sha256(capsule)) == capsule
    assert b"secret" not in first.lower()
    assert b"authentication" not in first.lower()
    assert decode_capsule(first) == capsule


def test_physical_capture_rejects_changed_executable_content(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    verify_capsule_physical_identities(capsule)
    executable = Path(capsule.executables[0].identity.physical.path)
    executable.write_bytes(b"changed\n")
    with pytest.raises(ValueError, match="identity changed"):
        verify_capsule_physical_identities(capsule)


def test_executable_mutation_before_named_reopen_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    capsule = _make_capsule(tmp_path)
    executable = Path(capsule.executables[0].identity.physical.path)
    original_open = capsule_module._open_existing
    opens = 0

    def mutate_before_reopen(path: Path, *, directory: bool) -> int:
        nonlocal opens
        opens += 1
        if opens == 2:
            executable.write_bytes(b"mutated!\n")
            executable.chmod(0o500)
        return original_open(path, directory=directory)

    monkeypatch.setattr(capsule_module, "_open_existing", mutate_before_reopen)
    with pytest.raises(ValueError, match="replaced while it was inspected"):
        capsule_module._capture_identity(executable, directory=False, digest=True)


def test_executable_growth_during_hash_hits_cumulative_byte_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    executable = tmp_path / "growing-executable"
    executable.write_bytes(b"four")
    executable.chmod(0o700)
    monkeypatch.setattr(capsule_module, "MAX_EXECUTABLE_BYTES", 8)
    original_read = os.read
    bytes_read = 0
    read_calls = 0

    def grow_after_first_read(fd: int, count: int) -> bytes:
        nonlocal bytes_read, read_calls
        data = original_read(fd, count)
        bytes_read += len(data)
        read_calls += 1
        if read_calls == 1:
            with executable.open("ab") as stream:
                stream.write(b"123456")
        return data

    monkeypatch.setattr(os, "read", grow_after_first_read)
    with pytest.raises(ValueError, match="supported digest bound"):
        capsule_module._capture_identity(executable, directory=False, digest=True)
    assert read_calls == 2
    assert bytes_read == 9


def test_physical_capture_rejects_symlink_replacement(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    identity = capsule.profiles[0].home
    home = Path(identity.path)
    moved = home.with_name("home.old")
    home.rename(moved)
    home.symlink_to(moved, target_is_directory=True)
    with pytest.raises(ValueError, match="missing or unsafe"):
        verify_capsule_physical_identities(capsule)


def test_physical_capture_rejects_fifo_replacement_without_blocking(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    lock = Path(capsule.profiles[0].lock.path)
    lock.unlink()
    os.mkfifo(lock, 0o600)
    with pytest.raises(ValueError, match="unsupported type"):
        verify_capsule_physical_identities(capsule)


def test_codec_rejects_duplicate_noncanonical_and_wrong_digest(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    payload = canonical_capsule_bytes(capsule)
    with pytest.raises(ValueError, match="duplicate key"):
        decode_capsule(b'{"format_version":1,"format_version":1}')
    with pytest.raises(ValueError, match="not canonical"):
        decode_capsule(json.dumps(capsule.model_dump(mode="json")).encode("ascii"))
    with pytest.raises(ValueError, match="digest mismatch"):
        verify_capsule_digest(payload, "0" * 64)
    with pytest.raises(ValueError, match="supported size"):
        decode_capsule(b" " * (MAX_RECOVERY_CAPSULE_BYTES + 1))


def test_model_rejects_invalid_membership_and_profile_count(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    data = capsule.model_dump(mode="json")
    data["candidate_generation"] = True
    with pytest.raises(ValidationError):
        RecoveryCapsule.model_validate(data)
    data = capsule.model_dump(mode="json")
    data["executables"] = tuple(data["executables"])
    data["profiles"] = tuple(data["profiles"])
    data["project_profiles"] = (("project.one", "missing"),)
    with pytest.raises(ValidationError, match="unselected profile"):
        RecoveryCapsule.model_validate(data)
    data = capsule.model_dump(mode="json")
    data["executables"] = tuple(data["executables"])
    data["profiles"] = tuple(data["profiles"])
    data["project_profiles"] = (("project.one", "alpha"),)
    data["profiles"] = (data["profiles"][0],) * (MAX_RECOVERY_PROFILES + 1)
    with pytest.raises(ValidationError, match="profile count"):
        RecoveryCapsule.model_validate(data)


def test_path_length_and_mode_replacements_fail_closed(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    identity = capsule.profiles_root.model_dump()
    identity["path"] = "/" + "x" * MAX_RECOVERY_PATH_BYTES
    with pytest.raises(ValidationError):
        PhysicalIdentity.model_validate(identity)
    home = Path(capsule.profiles[0].home.path)
    home.chmod(stat.S_IMODE(home.stat().st_mode) ^ stat.S_IXUSR)
    with pytest.raises(ValueError, match="identity changed"):
        verify_capsule_physical_identities(capsule)


def test_verifier_rejects_wrong_owner_and_codec_rejects_unknown_fields(
    tmp_path: Path,
) -> None:
    capsule = _make_capsule(tmp_path)
    uid = os.getuid()
    wrong_uid = 1 if uid != 1 else 2
    wrong_root = capsule.profiles_root.model_copy(update={"owner_uid": wrong_uid})
    wrong_capsule = capsule.model_copy(update={"profiles_root": wrong_root})
    with pytest.raises(ValueError, match="identity changed"):
        verify_capsule_physical_identities(wrong_capsule)
    data = capsule.model_dump(mode="json")
    data["unrecognized"] = "value"
    malformed = json.dumps(data, sort_keys=True, separators=(",", ":")).encode("ascii")
    with pytest.raises(ValueError, match="malformed"):
        decode_capsule(malformed)


def test_codex_storage_wrapper_validates_capsule_identity_on_write_and_read(
    tmp_path: Path,
) -> None:
    class OpaqueStore:
        payloads: dict[tuple[str, int], bytes]

        def __init__(self) -> None:
            self.payloads = {}

        def store_generation_capsule(self, runtime_id: str, generation: int, payload: bytes) -> str:
            self.payloads[(runtime_id, generation)] = payload
            return hashlib.sha256(payload).hexdigest()

        def get_generation_capsule(self, runtime_id: str, generation: int) -> bytes | None:
            return self.payloads.get((runtime_id, generation))

    capsule = _make_capsule(tmp_path)
    store = OpaqueStore()
    digest = store_recovery_capsule(
        store, capsule.runtime_id, capsule.candidate_generation, capsule
    )
    assert digest == capsule_sha256(capsule)
    assert (
        load_recovery_capsule(
            store,
            capsule.runtime_id,
            capsule.candidate_generation,
            expected_sha256=digest,
        )
        == capsule
    )
    with pytest.raises(ValueError, match="identity does not match"):
        store_recovery_capsule(store, "runtime.other", capsule.candidate_generation, capsule)
    with pytest.raises(ValueError, match="identity does not match"):
        store_recovery_capsule(store, capsule.runtime_id, capsule.candidate_generation + 1, capsule)

    altered = capsule.model_copy(update={"runtime_id": "runtime.other"})
    store.payloads[(capsule.runtime_id, capsule.candidate_generation)] = canonical_capsule_bytes(
        altered
    )
    with pytest.raises(ValueError, match="identity does not match"):
        load_recovery_capsule(store, capsule.runtime_id, capsule.candidate_generation)

    store.payloads[(capsule.runtime_id, capsule.candidate_generation)] = canonical_capsule_bytes(
        capsule
    )
    with pytest.raises(ValueError, match="digest mismatch"):
        load_recovery_capsule(
            store,
            capsule.runtime_id,
            capsule.candidate_generation,
            expected_sha256="0" * 64,
        )


def test_codex_storage_wrapper_revalidates_copied_models_before_storage(
    tmp_path: Path,
) -> None:
    class OpaqueStore:
        payloads: dict[tuple[str, int], bytes]

        def __init__(self) -> None:
            self.payloads = {}

        def store_generation_capsule(self, runtime_id: str, generation: int, payload: bytes) -> str:
            self.payloads[(runtime_id, generation)] = payload
            return hashlib.sha256(payload).hexdigest()

        def get_generation_capsule(self, runtime_id: str, generation: int) -> bytes | None:
            return self.payloads.get((runtime_id, generation))

    capsule = _make_capsule(tmp_path)
    invalid = capsule.model_copy(update={"format_version": 999})
    store = OpaqueStore()
    with pytest.raises(ValueError):
        canonical_capsule_bytes(invalid)
    with pytest.raises(ValueError):
        store_recovery_capsule(store, capsule.runtime_id, capsule.candidate_generation, invalid)
    assert store.payloads == {}
