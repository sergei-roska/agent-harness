"""Offline Codex recovery capsule contract and capture tests."""

from __future__ import annotations

import base64
import getpass
import hashlib
import json
import os
import stat
from pathlib import Path
from typing import Literal, cast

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
    RecoveryCapsuleV2,
    canonical_capsule_bytes,
    capsule_sha256,
    capture_recovery_capsule,
    capture_recovery_capsule_v2,
    decode_capsule,
    load_recovery_capsule,
    store_recovery_capsule,
    verify_capsule_digest,
    verify_capsule_physical_identities,
)

_PRE_V2_V1_FIXTURE_B64 = (
    "eyJhZGFwdGVyX2lkZW50aXR5IjoiYWdlbnQtaGFybmVzcy1jb2RleC12MSIsImNhbmRpZGF0ZV9nZW5lcmF0aW9uIjozLCJjZ3Jv"
    "dXBfcm9vdCI6eyJkZXZpY2UiOjUwLCJpbm9kZSI6MzAyMTEyNSwia2luZCI6ImRpcmVjdG9yeSIsIm1vZGUiOjQ0OCwib3duZXJf"
    "dWlkIjoxMDAwLCJwYXRoIjoiL3RtcC9jYXBzdWxlLXYxLWJhc2VsaW5lLTNoZG5hNmQ1L2Nncm91cCIsInNoYTI1NiI6bnVsbH0s"
    "ImNsaV9pZGVudGl0eSI6ImNvZGV4LWNsaS1maXh0dXJlLXYxIiwiY2xpZW50Ijp7ImNsb3NlX2dyYWNlIjo1LjAsImRlZmF1bHRf"
    "Y2FsbF90aW1lb3V0IjozMC4wLCJleGl0X2RyYWluIjowLjUsImhhbmRzaGFrZV90aW1lb3V0IjozMC4wLCJraWxsX3dhaXQiOjUu"
    "MCwibWF4X2FiYW5kb25lZF9jYWxscyI6MTAyNCwibWF4X2J1ZmZlcmVkX25vdGlmaWNhdGlvbnMiOjEwMjQsIm1heF9jb25jdXJy"
    "ZW50X3NlcnZlcl9yZXF1ZXN0cyI6MzIsIm1heF9saW5lX2J5dGVzIjo4Mzg4NjA4LCJtYXhfcGVuZGluZ19jYWxscyI6MjU2LCJz"
    "ZXJ2ZXJfcmVxdWVzdF90aW1lb3V0Ijo2MC4wLCJzdGRlcnJfcmluZ19ieXRlcyI6NjU1MzYsInRlcm1fd2FpdCI6NS4wfSwiZXhl"
    "Y3V0YWJsZXMiOlt7ImlkZW50aXR5Ijp7InBoeXNpY2FsIjp7ImRldmljZSI6NTAsImlub2RlIjozMDIxMTMxLCJraW5kIjoiZmls"
    "ZSIsIm1vZGUiOjQ0OCwib3duZXJfdWlkIjoxMDAwLCJwYXRoIjoiL3RtcC9jYXBzdWxlLXYxLWJhc2VsaW5lLTNoZG5hNmQ1L2Jp"
    "bi9jb2RleCIsInNoYTI1NiI6ImJmNTVjNTA3ODZkYjQzZmIyY2Y5NGQzZjM0YWNjZjc5ZjA4ZGQzZTlmNGExNTBiMTdlOWNiMDc5"
    "MmU1ZDA0YjEifSwic2hhMjU2IjoiYmY1NWM1MDc4NmRiNDNmYjJjZjk0ZDNmMzRhY2NmNzlmMDhkZDNlOWY0YTE1MGIxN2U5Y2Iw"
    "NzkyZTVkMDRiMSJ9LCJuYW1lIjoiY29kZXgifSx7ImlkZW50aXR5Ijp7InBoeXNpY2FsIjp7ImRldmljZSI6NTAsImlub2RlIjoz"
    "MDIxMTM0LCJraW5kIjoiZmlsZSIsIm1vZGUiOjQ0OCwib3duZXJfdWlkIjoxMDAwLCJwYXRoIjoiL3RtcC9jYXBzdWxlLXYxLWJh"
    "c2VsaW5lLTNoZG5hNmQ1L2Jpbi9lbnYiLCJzaGEyNTYiOiI5NjhhNzIxY2U0Njg1OTFkMmY2NjYxNGNlMmQxY2I2M2U4NjQ3YzA3"
    "MDZiNzZlNzgyOTZkNWY3N2U3ODM5MmM0In0sInNoYTI1NiI6Ijk2OGE3MjFjZTQ2ODU5MWQyZjY2NjE0Y2UyZDFjYjYzZTg2NDdj"
    "MDcwNmI3NmU3ODI5NmQ1Zjc3ZTc4MzkyYzQifSwibmFtZSI6ImVudiJ9LHsiaWRlbnRpdHkiOnsicGh5c2ljYWwiOnsiZGV2aWNl"
    "Ijo1MCwiaW5vZGUiOjMwMjExMzMsImtpbmQiOiJmaWxlIiwibW9kZSI6NDQ4LCJvd25lcl91aWQiOjEwMDAsInBhdGgiOiIvdG1w"
    "L2NhcHN1bGUtdjEtYmFzZWxpbmUtM2hkbmE2ZDUvYmluL3N5c3RlbWN0bCIsInNoYTI1NiI6IjM5NzZiZjk0MGIxOWQ2ZmJlYzA4"
    "ZGRhNzIzOGY1MTA1ODNlM2IzYTk5MmQ0MTY4MzBlOWViNDI3Yzc2ZmVjYWEifSwic2hhMjU2IjoiMzk3NmJmOTQwYjE5ZDZmYmVj"
    "MDhkZGE3MjM4ZjUxMDU4M2UzYjNhOTkyZDQxNjgzMGU5ZWI0MjdjNzZmZWNhYSJ9LCJuYW1lIjoic3lzdGVtY3RsIn0seyJpZGVu"
    "dGl0eSI6eyJwaHlzaWNhbCI6eyJkZXZpY2UiOjUwLCJpbm9kZSI6MzAyMTEzMiwia2luZCI6ImZpbGUiLCJtb2RlIjo0NDgsIm93"
    "bmVyX3VpZCI6MTAwMCwicGF0aCI6Ii90bXAvY2Fwc3VsZS12MS1iYXNlbGluZS0zaGRuYTZkNS9iaW4vc3lzdGVtZC1ydW4iLCJz"
    "aGEyNTYiOiIwNDFiODk3Y2FmZTI1NmUyY2JiZTg3ZjY4NzNjOTI5MTUwMTFmN2NiZDc2MDA5MTZmMzg1MDhiMTMyOWU3MDAxIn0s"
    "InNoYTI1NiI6IjA0MWI4OTdjYWZlMjU2ZTJjYmJlODdmNjg3M2M5MjkxNTAxMWY3Y2JkNzYwMDkxNmYzODUwOGIxMzI5ZTcwMDEi"
    "fSwibmFtZSI6InN5c3RlbWRfcnVuIn1dLCJmb3JtYXRfdmVyc2lvbiI6MSwicHJvZmlsZXMiOlt7ImNvZGV4X2hvbWUiOnsiZGV2"
    "aWNlIjo1MCwiaW5vZGUiOjMwMjExMjcsImtpbmQiOiJkaXJlY3RvcnkiLCJtb2RlIjo0NDgsIm93bmVyX3VpZCI6MTAwMCwicGF0"
    "aCI6Ii90bXAvY2Fwc3VsZS12MS1iYXNlbGluZS0zaGRuYTZkNS9wcm9maWxlcy9hbHBoYS9jb2RleCIsInNoYTI1NiI6bnVsbH0s"
    "ImhvbWUiOnsiZGV2aWNlIjo1MCwiaW5vZGUiOjMwMjExMjgsImtpbmQiOiJkaXJlY3RvcnkiLCJtb2RlIjo0NDgsIm93bmVyX3Vp"
    "ZCI6MTAwMCwicGF0aCI6Ii90bXAvY2Fwc3VsZS12MS1iYXNlbGluZS0zaGRuYTZkNS9wcm9maWxlcy9hbHBoYS9ob21lIiwic2hh"
    "MjU2IjpudWxsfSwibG9jayI6eyJkZXZpY2UiOjUwLCJpbm9kZSI6MzAyMTEyOSwia2luZCI6ImZpbGUiLCJtb2RlIjozODQsIm93"
    "bmVyX3VpZCI6MTAwMCwicGF0aCI6Ii90bXAvY2Fwc3VsZS12MS1iYXNlbGluZS0zaGRuYTZkNS9wcm9maWxlcy9hbHBoYS9wcm9m"
    "aWxlLmxvY2siLCJzaGEyNTYiOm51bGx9LCJwcm9maWxlX2lkIjoiYWxwaGEiLCJwcm9maWxlX3Jvb3QiOnsiZGV2aWNlIjo1MCwi"
    "aW5vZGUiOjMwMjExMjYsImtpbmQiOiJkaXJlY3RvcnkiLCJtb2RlIjo0NDgsIm93bmVyX3VpZCI6MTAwMCwicGF0aCI6Ii90bXAv"
    "Y2Fwc3VsZS12MS1iYXNlbGluZS0zaGRuYTZkNS9wcm9maWxlcy9hbHBoYSIsInNoYTI1NiI6bnVsbH19XSwicHJvZmlsZXNfcm9v"
    "dCI6eyJkZXZpY2UiOjUwLCJpbm9kZSI6MzAyMTEyMywia2luZCI6ImRpcmVjdG9yeSIsIm1vZGUiOjQ0OCwib3duZXJfdWlkIjox"
    "MDAwLCJwYXRoIjoiL3RtcC9jYXBzdWxlLXYxLWJhc2VsaW5lLTNoZG5hNmQ1L3Byb2ZpbGVzIiwic2hhMjU2IjpudWxsfSwicHJv"
    "amVjdF9wcm9maWxlcyI6W1sicHJvamVjdC5vbmUiLCJhbHBoYSJdXSwicHJvdmlkZXJfaWQiOiJjb2RleCIsInJ1bnRpbWVfZGly"
    "Ijp7ImRldmljZSI6NTAsImlub2RlIjozMDIxMTI0LCJraW5kIjoiZGlyZWN0b3J5IiwibW9kZSI6NDQ4LCJvd25lcl91aWQiOjEw"
    "MDAsInBhdGgiOiIvdG1wL2NhcHN1bGUtdjEtYmFzZWxpbmUtM2hkbmE2ZDUvcnVudGltZSIsInNoYTI1NiI6bnVsbH0sInJ1bnRp"
    "bWVfaWQiOiJydW50aW1lLmNhcHN1bGUiLCJydW50aW1lX3VpZCI6MTAwMCwicnVudGltZV91c2VybmFtZSI6InNyIiwic2NvcGUi"
    "OnsiY2dyb3VwX3Jvb3QiOiIvdG1wL2NhcHN1bGUtdjEtYmFzZWxpbmUtM2hkbmE2ZDUvY2dyb3VwIiwiY29tbWFuZF90aW1lb3V0"
    "IjoxMC4wLCJlbnZfYmluYXJ5IjoiL3RtcC9jYXBzdWxlLXYxLWJhc2VsaW5lLTNoZG5hNmQ1L2Jpbi9lbnYiLCJqb2luX3RpbWVv"
    "dXQiOjEwLjAsImtpbGxfd2FpdCI6NS4wLCJsYXVuY2hlcl9wYXRoIjoiL3Vzci9iaW46L2JpbiIsInBvbGxfaW50ZXJ2YWwiOjAu"
    "MDIsInJ1bnRpbWVfZGlyIjoiL3RtcC9jYXBzdWxlLXYxLWJhc2VsaW5lLTNoZG5hNmQ1L3J1bnRpbWUiLCJzdG9wX3RpbWVvdXQi"
    "OjEwLjAsInN5c3RlbWN0bCI6Ii90bXAvY2Fwc3VsZS12MS1iYXNlbGluZS0zaGRuYTZkNS9iaW4vc3lzdGVtY3RsIiwic3lzdGVt"
    "ZF9ydW4iOiIvdG1wL2NhcHN1bGUtdjEtYmFzZWxpbmUtM2hkbmE2ZDUvYmluL3N5c3RlbWQtcnVuIn0sInVzZXJfbWFuYWdlciI6"
    "InN5c3RlbWQtdXNlciJ9"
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


def _make_v2_capsule(tmp_path: Path) -> RecoveryCapsuleV2:
    v1 = _make_capsule(tmp_path)
    executables = {item.name: Path(item.identity.physical.path) for item in v1.executables}
    busctl = tmp_path / "bin" / "busctl"
    busctl.write_bytes(b"busctl fixture\n")
    busctl.chmod(0o700)
    return capture_recovery_capsule_v2(
        runtime_id=v1.runtime_id,
        candidate_generation=v1.candidate_generation,
        adapter_identity=v1.adapter_identity,
        cli_identity=v1.cli_identity,
        codex_executable=executables["codex"],
        profiles_root=Path(v1.profiles_root.path),
        profiles=tuple(
            ProfilePaths(
                item.profile_id,
                Path(item.profile_root.path),
                Path(item.codex_home.path),
                Path(item.home.path),
                Path(item.lock.path),
            )
            for item in v1.profiles
        ),
        project_profiles=v1.project_profiles,
        runtime_uid=v1.runtime_uid,
        runtime_username=v1.runtime_username,
        scope=ScopeSettings(
            systemd_run=executables["systemd_run"],
            systemctl=executables["systemctl"],
            env_binary=executables["env"],
            launcher_path=v1.scope.launcher_path,
            runtime_dir=Path(v1.scope.runtime_dir),
            cgroup_root=Path(v1.scope.cgroup_root),
            command_timeout=v1.scope.command_timeout,
            stop_timeout=v1.scope.stop_timeout,
            kill_wait=v1.scope.kill_wait,
            join_timeout=v1.scope.join_timeout,
            poll_interval=v1.scope.poll_interval,
        ),
        client=ClientLimits(**v1.client.model_dump()),
        busctl_executable=busctl,
    )


def _recapture_v2(
    capsule: RecoveryCapsuleV2,
    *,
    provider_runtime_digest: str | None = None,
    profile_scope_inventory_protocol: Literal["cgroup-v2-codex-slice-directory-inventory-v1"]
    | None = None,
) -> RecoveryCapsuleV2:
    executables = {item.name: Path(item.identity.physical.path) for item in capsule.executables}
    return capture_recovery_capsule_v2(
        runtime_id=capsule.runtime_id,
        candidate_generation=capsule.candidate_generation,
        adapter_identity=capsule.adapter_identity,
        cli_identity=capsule.cli_identity,
        codex_executable=executables["codex"],
        busctl_executable=executables["busctl"],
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
        provider_runtime_digest=provider_runtime_digest,
        profile_scope_inventory_protocol=profile_scope_inventory_protocol,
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


def test_v1_format_version_and_executable_bytes_are_pinned() -> None:
    fixture = base64.b64decode(_PRE_V2_V1_FIXTURE_B64)
    assert len(fixture) == 3540
    assert hashlib.sha256(fixture).hexdigest() == (
        "25d6c996e05b2781fb4ac93a1e305f3ce2ed38ff9cac4745928ea9f22ad7cd52"
    )
    capsule = decode_capsule(fixture)
    assert type(capsule) is RecoveryCapsule
    assert canonical_capsule_bytes(capsule) == fixture
    assert b'"busctl"' not in fixture


def test_v2_capture_pins_busctl_bytes_and_protocol(tmp_path: Path) -> None:
    capsule = _make_v2_capsule(tmp_path)
    payload = canonical_capsule_bytes(capsule)
    assert canonical_capsule_bytes(_recapture_v2(capsule)) == payload
    assert capsule.format_version == 2
    assert capsule.observer_protocol == "busctl-exact-user-unit-v1"
    assert capsule.busctl_path == next(
        item.identity.physical.path for item in capsule.executables if item.name == "busctl"
    )
    assert decode_capsule(payload) == capsule
    assert capsule_sha256(capsule) == hashlib.sha256(payload).hexdigest()
    verify_capsule_physical_identities(capsule)

    busctl = Path(capsule.busctl_path)
    busctl.write_bytes(b"changed busctl\n")
    with pytest.raises(ValueError, match="identity changed"):
        verify_capsule_physical_identities(capsule)


def test_v2_optional_inventory_capability_preserves_legacy_bytes_and_digest(
    tmp_path: Path,
) -> None:
    capsule = _make_v2_capsule(tmp_path)
    value = capsule.model_dump(mode="json")
    assert value["provider_runtime_digest"] is None
    value.pop("provider_runtime_digest")
    assert value["profile_scope_inventory_protocol"] is None
    value.pop("profile_scope_inventory_protocol")
    legacy_bytes = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("ascii")

    payload = canonical_capsule_bytes(capsule)
    assert payload == legacy_bytes
    assert capsule_sha256(capsule) == hashlib.sha256(legacy_bytes).hexdigest()
    assert decode_capsule(legacy_bytes) == capsule

    explicit_null = dict(value)
    explicit_null["profile_scope_inventory_protocol"] = None
    with pytest.raises(ValueError, match="not canonical"):
        decode_capsule(
            json.dumps(
                explicit_null, sort_keys=True, separators=(",", ":"), ensure_ascii=True
            ).encode("ascii")
        )


def test_v2_provider_runtime_digest_is_captured_and_bound_to_canonical_bytes(
    tmp_path: Path,
) -> None:
    legacy = _make_v2_capsule(tmp_path)
    digest = "a" * 64
    bound = _recapture_v2(legacy, provider_runtime_digest=digest)
    payload = canonical_capsule_bytes(bound)

    assert bound.provider_runtime_digest == digest
    assert json.loads(payload)["provider_runtime_digest"] == digest
    assert decode_capsule(payload) == bound
    assert capsule_sha256(bound) == hashlib.sha256(payload).hexdigest()
    assert canonical_capsule_bytes(_recapture_v2(bound, provider_runtime_digest=digest)) == payload

    changed = _recapture_v2(legacy, provider_runtime_digest="b" * 64)
    assert canonical_capsule_bytes(changed) != payload
    assert capsule_sha256(changed) != capsule_sha256(bound)

    without_digest = json.loads(payload)
    without_digest.pop("provider_runtime_digest")
    assert json.dumps(
        without_digest, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("ascii") == canonical_capsule_bytes(legacy)


def test_v2_provider_runtime_digest_rejects_invalid_values_and_null_json(
    tmp_path: Path,
) -> None:
    legacy = _make_v2_capsule(tmp_path)
    for invalid in ("A" * 64, "a" * 63, "g" * 64, 123):
        with pytest.raises(ValidationError):
            _recapture_v2(legacy, provider_runtime_digest=invalid)  # type: ignore[arg-type]

    explicit_null = json.loads(canonical_capsule_bytes(legacy))
    explicit_null["provider_runtime_digest"] = None
    with pytest.raises(ValueError, match="not canonical"):
        decode_capsule(
            json.dumps(
                explicit_null, sort_keys=True, separators=(",", ":"), ensure_ascii=True
            ).encode("ascii")
        )


def test_v2_inventory_capability_is_explicitly_captured_and_digest_bound(
    tmp_path: Path,
) -> None:
    protocol: Literal["cgroup-v2-codex-slice-directory-inventory-v1"] = (
        "cgroup-v2-codex-slice-directory-inventory-v1"
    )
    legacy = _make_v2_capsule(tmp_path)
    opted_in = _recapture_v2(legacy, profile_scope_inventory_protocol=protocol)

    payload = canonical_capsule_bytes(opted_in)
    assert opted_in.profile_scope_inventory_protocol == protocol
    assert json.loads(payload)["profile_scope_inventory_protocol"] == protocol
    assert decode_capsule(payload) == opted_in
    assert (
        canonical_capsule_bytes(_recapture_v2(opted_in, profile_scope_inventory_protocol=protocol))
        == payload
    )
    without_capability = json.loads(payload)
    without_capability.pop("profile_scope_inventory_protocol")
    assert json.dumps(
        without_capability, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("ascii") == canonical_capsule_bytes(legacy)
    assert capsule_sha256(opted_in) != capsule_sha256(legacy)
    assert capsule_sha256(opted_in) == hashlib.sha256(payload).hexdigest()
    assert verify_capsule_digest(payload, capsule_sha256(opted_in)) == opted_in
    with pytest.raises(ValueError, match="digest mismatch"):
        verify_capsule_digest(payload, capsule_sha256(legacy))


def test_v2_inventory_capability_rejects_unsupported_and_unknown_fields(
    tmp_path: Path,
) -> None:
    capsule = _make_v2_capsule(tmp_path)
    invalid_value = capsule.model_dump(mode="python")
    invalid_value["profile_scope_inventory_protocol"] = "busctl-best-effort"
    with pytest.raises(ValidationError):
        RecoveryCapsuleV2.model_validate(invalid_value)

    explicit_unknown = capsule.model_dump(mode="python")
    explicit_unknown["profile_scope_inventory_protocol_future"] = "future-v1"
    with pytest.raises(ValidationError):
        RecoveryCapsuleV2.model_validate(explicit_unknown)

    unsupported_protocol = cast(
        Literal["cgroup-v2-codex-slice-directory-inventory-v1"], "busctl-best-effort"
    )
    with pytest.raises(ValidationError):
        _recapture_v2(capsule, profile_scope_inventory_protocol=unsupported_protocol)

    explicit_field = capsule.model_dump(mode="json")
    explicit_field["future_inventory_protocol"] = "future-v1"
    with pytest.raises(ValueError, match="malformed"):
        decode_capsule(
            json.dumps(
                explicit_field, sort_keys=True, separators=(",", ":"), ensure_ascii=True
            ).encode("ascii")
        )


def test_v2_codec_and_storage_keep_subtype_and_reject_invalid_schema(tmp_path: Path) -> None:
    class OpaqueStore:
        payloads: dict[tuple[str, int], bytes]

        def __init__(self) -> None:
            self.payloads = {}

        def store_generation_capsule(self, runtime_id: str, generation: int, payload: bytes) -> str:
            self.payloads[(runtime_id, generation)] = payload
            return hashlib.sha256(payload).hexdigest()

        def get_generation_capsule(self, runtime_id: str, generation: int) -> bytes | None:
            return self.payloads.get((runtime_id, generation))

    capsule = _make_v2_capsule(tmp_path)
    store = OpaqueStore()
    digest = store_recovery_capsule(
        store, capsule.runtime_id, capsule.candidate_generation, capsule
    )
    assert (
        load_recovery_capsule(
            store, capsule.runtime_id, capsule.candidate_generation, expected_sha256=digest
        )
        == capsule
    )

    data = capsule.model_dump(mode="json")
    data["format_version"] = 3
    with pytest.raises(ValueError, match="version is unsupported"):
        decode_capsule(json.dumps(data, sort_keys=True, separators=(",", ":")).encode("ascii"))
    data = capsule.model_dump(mode="json")
    data["executables"] = data["executables"][1:]
    with pytest.raises(ValueError, match="malformed"):
        decode_capsule(json.dumps(data, sort_keys=True, separators=(",", ":")).encode("ascii"))
    data = capsule.model_dump(mode="json")
    data["busctl_path"] = "/usr/bin/busctl"
    with pytest.raises(ValueError, match="malformed"):
        decode_capsule(json.dumps(data, sort_keys=True, separators=(",", ":")).encode("ascii"))
    data = capsule.model_dump(mode="json")
    data.pop("observer_protocol")
    with pytest.raises(ValueError, match="malformed"):
        decode_capsule(json.dumps(data, sort_keys=True, separators=(",", ":")).encode("ascii"))


def test_v2_rejects_wrong_protocol_extra_fields_executables_and_digest(
    tmp_path: Path,
) -> None:
    capsule = _make_v2_capsule(tmp_path)
    invalid_records = []

    data = capsule.model_dump(mode="json")
    data["observer_protocol"] = "busctl-best-effort"
    invalid_records.append(data)

    data = capsule.model_dump(mode="json")
    data["unexpected"] = "value"
    invalid_records.append(data)

    data = capsule.model_dump(mode="json")
    data["executables"].append(data["executables"][0])
    invalid_records.append(data)

    data = capsule.model_dump(mode="json")
    data["executables"][0]["identity"]["sha256"] = "0" * 64
    invalid_records.append(data)

    for record in invalid_records:
        payload = json.dumps(record, sort_keys=True, separators=(",", ":")).encode("ascii")
        with pytest.raises(ValueError, match="malformed"):
            decode_capsule(payload)


def test_v2_rejects_noncanonical_whitespace(tmp_path: Path) -> None:
    capsule = _make_v2_capsule(tmp_path)
    payload = json.dumps(capsule.model_dump(mode="json"), sort_keys=True).encode("ascii")
    with pytest.raises(ValueError, match="not canonical"):
        decode_capsule(payload)


def test_v2_busctl_rejects_unsafe_mode_during_capture_and_verification(
    tmp_path: Path,
) -> None:
    capsule = _make_v2_capsule(tmp_path)
    Path(capsule.busctl_path).chmod(0o720)
    with pytest.raises(ValueError, match="permissions are unsafe"):
        _recapture_v2(capsule)
    with pytest.raises(ValueError, match="permissions are unsafe"):
        verify_capsule_physical_identities(capsule)


def test_v2_busctl_rejects_hard_links_during_capture_and_verification(
    tmp_path: Path,
) -> None:
    capsule = _make_v2_capsule(tmp_path)
    busctl = Path(capsule.busctl_path)
    busctl.with_name("busctl.link").hardlink_to(busctl)
    with pytest.raises(ValueError, match="unsupported type or link count"):
        _recapture_v2(capsule)
    with pytest.raises(ValueError, match="unsupported type or link count"):
        verify_capsule_physical_identities(capsule)


def test_physical_capture_rejects_changed_executable_content(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    verify_capsule_physical_identities(capsule)
    executable = Path(capsule.executables[0].identity.physical.path)
    executable.write_bytes(b"changed\n")
    with pytest.raises(ValueError, match="identity changed"):
        verify_capsule_physical_identities(capsule)


def test_runtime_directory_device_change_is_not_a_copied_state_root(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    remounted = capsule.model_copy(
        update={
            "runtime_dir": capsule.runtime_dir.model_copy(
                update={"device": capsule.runtime_dir.device + 1}
            )
        }
    )
    stored = "01234567-89ab-cdef-0123-456789abcdef"
    current = "fedcba98-7654-3210-fedc-ba9876543210"
    verify_capsule_physical_identities(remounted, stored_boot_id=stored, current_boot_id=current)
    for boot in (None, stored):
        with pytest.raises(ValueError, match="physical path identity changed"):
            verify_capsule_physical_identities(
                remounted, stored_boot_id=stored, current_boot_id=boot
            )
    moved_root = capsule.model_copy(
        update={
            "profiles_root": capsule.profiles_root.model_copy(
                update={"device": capsule.profiles_root.device + 1}
            )
        }
    )
    with pytest.raises(ValueError, match="physical path identity changed"):
        verify_capsule_physical_identities(moved_root)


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
