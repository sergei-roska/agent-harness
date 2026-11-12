"""Offline descriptor-based cgroup v2 observation tests."""

from __future__ import annotations

import os
import stat
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError
from test_codex_process_use import _empty_evidence, _parent_v2, _typed_intent_v2
from test_codex_recovery_capsule import _make_capsule

from agent_harness.providers.codex.cgroup_v2 import (
    CgroupSubtreePopulatedNonempty,
    CgroupV2ObservationError,
    CgroupV2ProfileScopeInventory,
    CgroupV2SubtreeSnapshot,
    _parse_mountinfo,
    observe_cgroup_v2_profile_scope_inventory,
    observe_cgroup_v2_subtree,
    observe_cgroup_v2_subtree_snapshot,
)
from agent_harness.providers.codex.launch import unit_name
from agent_harness.providers.codex.process_use import (
    CgroupSubtreeAbsent,
    CgroupSubtreePopulatedEmpty,
    validate_proven_empty_process_use,
)
from agent_harness.providers.codex.recovery_capsule import (
    PhysicalIdentity,
    RecoveryCapsule,
    RecoveryCapsuleV2,
)
from agent_harness.state.invocations import ProviderProcessUseIntent


def _physical_identity(path: Path) -> PhysicalIdentity:
    info = path.stat()
    return PhysicalIdentity(
        path=str(path),
        kind="directory",
        device=info.st_dev,
        inode=info.st_ino,
        owner_uid=info.st_uid,
        mode=stat.S_IMODE(info.st_mode),
    )


def _escape_mount_path(value: str) -> str:
    return value.replace("\\", "\\134").replace(" ", "\\040").replace("\t", "\\011")


def _mountinfo_line(
    root: Path,
    *,
    mount_id: int = 41,
    filesystem: str = "cgroup2",
    mount_root: str = "/",
    mount_point: str | None = None,
    device: tuple[int, int] | None = None,
) -> str:
    info = root.stat()
    major, minor = device or (os.major(info.st_dev), os.minor(info.st_dev))
    point = mount_point or str(root)
    return (
        f"{mount_id} 1 {major}:{minor} {_escape_mount_path(mount_root)} "
        f"{_escape_mount_path(point)} rw - {filesystem} cgroup rw\n"
    )


def _context(
    tmp_path: Path,
    *,
    manager_exists: bool = True,
    slice_exists: bool = True,
    unit_exists: bool = True,
    events: bytes | None = b"populated 0\nfrozen 0\n",
) -> tuple[
    RecoveryCapsule,
    Any,
    ProviderProcessUseIntent,
    Path,
    Path,
    Path,
    Path,
]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    root = Path(capsule.cgroup_root.path)
    manager_path = root.joinpath(*intent.manager_control_group_root.split("/")[1:])
    slice_path = manager_path / "codex.slice"
    unit_path = slice_path / intent.unit_component
    if manager_exists:
        manager_path.mkdir(parents=True, mode=0o700)
        actual_identity = _physical_identity(manager_path)
        intent = intent.model_copy(update={"manager_control_group_root_identity": actual_identity})
        if slice_exists:
            slice_path.mkdir(mode=0o700)
            if unit_exists:
                unit_path.mkdir(mode=0o700)
                if events is not None:
                    (unit_path / "cgroup.events").write_bytes(events)
    parent = _parent_v2(intent)
    return capsule, intent, parent, root, manager_path, slice_path, unit_path


def _source(root: Path, lines: str | None = None) -> Callable[[], bytes | str]:
    mountinfo = _mountinfo_line(root) if lines is None else lines
    return lambda: mountinfo


def _inventory_context(
    tmp_path: Path, *, slice_exists: bool = True
) -> tuple[RecoveryCapsuleV2, Any, ProviderProcessUseIntent, Path, Path, Path]:
    from test_codex_recovery_capsule import _make_v2_capsule, _recapture_v2

    tmp_path.mkdir(parents=True, exist_ok=True)
    capsule = _recapture_v2(
        _make_v2_capsule(tmp_path),
        profile_scope_inventory_protocol="cgroup-v2-codex-slice-directory-inventory-v1",
    )
    intent = _typed_intent_v2(capsule)
    root = Path(capsule.cgroup_root.path)
    manager_path = root.joinpath(*intent.manager_control_group_root.split("/")[1:])
    manager_path.mkdir(parents=True, mode=0o700)
    intent = intent.model_copy(
        update={"manager_control_group_root_identity": _physical_identity(manager_path)}
    )
    slice_path = manager_path / "codex.slice"
    if slice_exists:
        slice_path.mkdir(mode=0o700)
    return capsule, intent, _parent_v2(intent), root, manager_path, slice_path


def _observe(
    context: tuple[
        RecoveryCapsule,
        Any,
        ProviderProcessUseIntent,
        Path,
        Path,
        Path,
        Path,
    ],
    *,
    source: Callable[[], bytes | str] | None = None,
) -> object:
    capsule, intent, parent, root, _, _, _ = context
    return observe_cgroup_v2_subtree(
        intent,
        parent,
        capsule,
        _mountinfo_source=source or _source(root),
    )


def test_observer_returns_exact_populated_zero_and_nonempty_observations(
    tmp_path: Path,
) -> None:
    context = _context(tmp_path)
    capsule, intent, parent, root, _, _, unit_path = context
    empty = _observe(context)
    assert isinstance(empty, CgroupSubtreePopulatedEmpty)
    assert empty.control_group == intent.expected_control_group

    (unit_path / "cgroup.events").write_bytes(b"populated 1\nfrozen 0\n")
    nonempty = _observe(context)
    assert isinstance(nonempty, CgroupSubtreePopulatedNonempty)
    assert nonempty.control_group == intent.expected_control_group
    assert nonempty.populated == 1

    proof = _empty_evidence(intent, capsule).model_copy(update={"subtree_result": nonempty})
    with pytest.raises((ValueError, ValidationError)):
        validate_proven_empty_process_use(proof, parent, intent, capsule, None)
    assert root.is_dir()


@pytest.mark.parametrize("status", ["ABSENT", "EMPTY", "NONEMPTY"])
def test_snapshot_retains_one_observation_mount_and_time_bracket(
    tmp_path: Path, status: str
) -> None:
    context = _context(
        tmp_path,
        slice_exists=status != "ABSENT",
        unit_exists=status != "ABSENT",
        events=b"populated 1\nfrozen 0\n" if status == "NONEMPTY" else b"populated 0\nfrozen 0\n",
    )
    capsule, intent, parent, root, _, _, _ = context
    start = datetime(2026, 11, 7, 10, 0, tzinfo=UTC)
    finish = start + timedelta(milliseconds=2)
    clock_values = iter((start, finish))
    source_calls = 0

    def source() -> str:
        nonlocal source_calls
        source_calls += 1
        return _mountinfo_line(root)

    snapshot = observe_cgroup_v2_subtree_snapshot(
        intent,
        parent,
        capsule,
        _mountinfo_source=source,
        _clock=lambda: next(clock_values),
    )

    assert isinstance(snapshot, CgroupV2SubtreeSnapshot)
    assert snapshot.observation.control_group == intent.expected_control_group
    assert (
        snapshot.observation.status
        == {
            "ABSENT": "ABSENT",
            "EMPTY": "POPULATED",
            "NONEMPTY": "POPULATED_NONEMPTY",
        }[status]
    )
    assert snapshot.cgroup2_mount_id == 41
    assert snapshot.cgroup2_mount_point_identity == capsule.cgroup_root
    assert snapshot.started_at == start
    assert snapshot.completed_at == finish
    assert source_calls == 2


def test_snapshot_rejects_intent_capsule_and_mount_replacement(
    tmp_path: Path,
) -> None:
    context = _context(tmp_path)
    capsule, intent, parent, root, _, _, _ = context
    other_root = tmp_path / "other"
    other_root.mkdir()
    other_capsule = _make_capsule(other_root)
    with pytest.raises((ValueError, ValidationError)):
        observe_cgroup_v2_subtree_snapshot(intent, parent, other_capsule)

    other_intent = _typed_intent_v2(capsule)
    with pytest.raises((ValueError, ValidationError)):
        observe_cgroup_v2_subtree_snapshot(intent, _parent_v2(other_intent), capsule)

    lines = iter((_mountinfo_line(root, mount_id=41), _mountinfo_line(root, mount_id=42)))
    with pytest.raises(CgroupV2ObservationError):
        observe_cgroup_v2_subtree_snapshot(
            intent,
            parent,
            capsule,
            _mountinfo_source=lambda: next(lines),
        )


def test_snapshot_model_requires_ordered_utc_bracket(tmp_path: Path) -> None:
    context = _context(tmp_path)
    capsule, intent, _, root, _, _, _ = context
    snapshot = observe_cgroup_v2_subtree_snapshot(
        intent,
        context[2],
        capsule,
        _mountinfo_source=_source(root),
    )
    reversed_bracket = snapshot.model_dump(mode="python")
    reversed_bracket["completed_at"] = snapshot.started_at - timedelta(seconds=1)
    with pytest.raises((ValueError, ValidationError)):
        CgroupV2SubtreeSnapshot.model_validate(reversed_bracket)
    with pytest.raises((ValueError, ValidationError)):
        CgroupV2SubtreeSnapshot.model_validate(
            {
                **snapshot.model_dump(mode="python"),
                "started_at": "2026-11-07T10:00:01",
            }
        )


@pytest.mark.parametrize("missing", ["slice", "unit"])
def test_absent_slice_or_exact_unit_is_a_typed_absence(tmp_path: Path, missing: str) -> None:
    context = _context(
        tmp_path,
        slice_exists=missing != "slice",
        unit_exists=missing != "unit",
    )
    result = _observe(context)
    assert isinstance(result, CgroupSubtreeAbsent)
    assert result.control_group == context[1].expected_control_group


def test_missing_manager_root_is_unresolved(tmp_path: Path) -> None:
    context = _context(tmp_path, manager_exists=False)
    with pytest.raises(CgroupV2ObservationError):
        _observe(context)


def test_profile_scope_inventory_filters_profiles_and_retains_mount_and_time(
    tmp_path: Path,
) -> None:
    capsule, intent, parent, root, _, slice_path = _inventory_context(tmp_path)
    own_name = f"{intent.unit_name}.scope"
    other_name = f"{unit_name('other-profile', 'launch-1')}.scope"
    (slice_path / own_name).mkdir()
    (slice_path / other_name).mkdir()
    (slice_path / "cgroup.procs").write_text("", encoding="ascii")
    start = datetime(2026, 11, 7, 10, 0, tzinfo=UTC)
    end = start + timedelta(milliseconds=4)
    times = iter((start, end))
    snapshot = observe_cgroup_v2_profile_scope_inventory(
        intent,
        parent,
        capsule,
        _mountinfo_source=_source(root),
        _clock=lambda: next(times),
    )
    assert isinstance(snapshot, CgroupV2ProfileScopeInventory)
    assert snapshot.profile_id == intent.profile_id
    assert tuple(item.unit_name for item in snapshot.entries) == (own_name,)
    assert snapshot.entries[0].identity == _physical_identity(slice_path / own_name)
    assert snapshot.codex_slice_identity == _physical_identity(slice_path)
    assert snapshot.cgroup2_mount_id == 41
    assert snapshot.cgroup2_mount_point_identity == capsule.cgroup_root
    assert (snapshot.started_at, snapshot.completed_at) == (start, end)


def test_profile_scope_inventory_absent_slice_and_absent_capability(
    tmp_path: Path,
) -> None:
    capsule, intent, parent, root, manager_path, _ = _inventory_context(
        tmp_path, slice_exists=False
    )
    snapshot = observe_cgroup_v2_profile_scope_inventory(
        intent, parent, capsule, _mountinfo_source=_source(root)
    )
    assert snapshot.entries == ()
    assert snapshot.codex_slice_identity is None

    calls = 0

    def slice_appears_on_recheck() -> str:
        nonlocal calls
        calls += 1
        if calls == 2:
            (manager_path / "codex.slice").mkdir()
        return _mountinfo_line(root)

    with pytest.raises(CgroupV2ObservationError, match="appeared"):
        observe_cgroup_v2_profile_scope_inventory(
            intent, parent, capsule, _mountinfo_source=slice_appears_on_recheck
        )

    (tmp_path / "legacy").mkdir()
    legacy = _make_capsule(tmp_path / "legacy")
    legacy_intent = _typed_intent_v2(legacy)
    with pytest.raises(ValueError, match="capability"):
        observe_cgroup_v2_profile_scope_inventory(
            legacy_intent,
            _parent_v2(legacy_intent),
            legacy,  # type: ignore[arg-type]
            _mountinfo_source=_source(Path(legacy.cgroup_root.path)),
        )


@pytest.mark.parametrize("bad_name", ["unknown.scope", "codex-nested.slice"])
def test_profile_scope_inventory_rejects_unknown_directories(tmp_path: Path, bad_name: str) -> None:
    capsule, intent, parent, root, _, slice_path = _inventory_context(tmp_path)
    (slice_path / bad_name).mkdir()
    with pytest.raises(CgroupV2ObservationError):
        observe_cgroup_v2_profile_scope_inventory(
            intent, parent, capsule, _mountinfo_source=_source(root)
        )


def test_profile_scope_inventory_rejects_symlinks_replacement_and_listing_race(
    tmp_path: Path,
) -> None:
    capsule, intent, parent, root, _, slice_path = _inventory_context(tmp_path)
    own_name = f"{intent.unit_name}.scope"
    target = slice_path / own_name
    target.mkdir()
    link_context = _inventory_context(tmp_path / "link")
    link_capsule, link_intent, link_parent, link_root, _, link_slice = link_context
    (link_slice / f"{link_intent.unit_name}.scope").symlink_to(target, target_is_directory=True)
    with pytest.raises(CgroupV2ObservationError):
        observe_cgroup_v2_profile_scope_inventory(
            link_intent, link_parent, link_capsule, _mountinfo_source=_source(link_root)
        )

    calls = 0

    def replacing_list(fd: int) -> list[str]:
        nonlocal calls
        calls += 1
        names = os.listdir(fd)
        if calls == 1:
            target.rename(slice_path / "moved.scope")
            target.mkdir()
        return names

    with pytest.raises(CgroupV2ObservationError):
        observe_cgroup_v2_profile_scope_inventory(
            intent,
            parent,
            capsule,
            _mountinfo_source=_source(root),
            _directory_lister=replacing_list,
        )

    race_context = _inventory_context(tmp_path / "race")
    race_capsule, race_intent, race_parent, race_root, _, race_slice = race_context
    race_calls = 0

    def changing_list(fd: int) -> list[str]:
        nonlocal race_calls
        race_calls += 1
        if race_calls == 2:
            (race_slice / "agent-harness-other-profile-launch_2.scope").mkdir()
        return os.listdir(fd)

    with pytest.raises(CgroupV2ObservationError, match="listing changed"):
        observe_cgroup_v2_profile_scope_inventory(
            race_intent,
            race_parent,
            race_capsule,
            _mountinfo_source=_source(race_root),
            _directory_lister=changing_list,
        )

    duplicate_context = _inventory_context(tmp_path / "duplicate")
    duplicate_capsule, duplicate_intent, duplicate_parent, duplicate_root, _, duplicate_slice = (
        duplicate_context
    )
    duplicate_name = f"{duplicate_intent.unit_name}.scope"
    (duplicate_slice / duplicate_name).mkdir()
    with pytest.raises(CgroupV2ObservationError, match="duplicate"):
        observe_cgroup_v2_profile_scope_inventory(
            duplicate_intent,
            duplicate_parent,
            duplicate_capsule,
            _mountinfo_source=_source(duplicate_root),
            _directory_lister=lambda fd: [duplicate_name, duplicate_name],
        )


def test_profile_scope_inventory_rejects_foreign_device_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    capsule, intent, parent, root, _, slice_path = _inventory_context(tmp_path)
    name = f"{intent.unit_name}.scope"
    (slice_path / name).mkdir()
    real_stat = os.stat

    def foreign_device(path: str, *args: Any, **kwargs: Any) -> os.stat_result | Any:
        result = real_stat(path, *args, **kwargs)
        if path == name and kwargs.get("dir_fd") is not None:
            return SimpleNamespace(
                st_mode=result.st_mode,
                st_dev=result.st_dev + 1,
                st_ino=result.st_ino,
                st_uid=result.st_uid,
            )
        return result

    monkeypatch.setattr(os, "stat", foreign_device)
    with pytest.raises(CgroupV2ObservationError, match="different device"):
        observe_cgroup_v2_profile_scope_inventory(
            intent, parent, capsule, _mountinfo_source=_source(root)
        )


def test_profile_scope_inventory_rechecks_skipped_interface_entry_type(
    tmp_path: Path,
) -> None:
    capsule, intent, parent, root, _, slice_path = _inventory_context(tmp_path)
    interface = slice_path / "cgroup.procs"
    interface.write_text("", encoding="ascii")
    calls = 0

    def replacing_list(fd: int) -> list[str]:
        nonlocal calls
        calls += 1
        if calls == 2:
            interface.unlink()
            interface.mkdir()
        return os.listdir(fd)

    with pytest.raises(CgroupV2ObservationError, match="entry changed"):
        observe_cgroup_v2_profile_scope_inventory(
            intent,
            parent,
            capsule,
            _mountinfo_source=_source(root),
            _directory_lister=replacing_list,
        )


def test_root_path_symlink_and_physical_identity_mismatch_are_unresolved(
    tmp_path: Path,
) -> None:
    context = _context(tmp_path)
    capsule, _, _, root, _, _, _ = context
    moved = root.with_name("cgroup-original")
    root.rename(moved)
    root.symlink_to(moved, target_is_directory=True)
    with pytest.raises(CgroupV2ObservationError):
        _observe(context)

    context = _context(tmp_path / "second")
    capsule, _, _, root, _, _, _ = context
    root.chmod(0o755)
    with pytest.raises(CgroupV2ObservationError):
        _observe(context)
    assert capsule.cgroup_root.mode != stat.S_IMODE(root.stat().st_mode)


def test_manager_root_identity_mismatch_and_symlink_are_unresolved(tmp_path: Path) -> None:
    context = _context(tmp_path)
    _, _, _, _, manager_path, _, _ = context
    manager_path.chmod(0o755)
    with pytest.raises(CgroupV2ObservationError):
        _observe(context)

    context = _context(tmp_path / "second")
    _, _, _, _, manager_path, _, _ = context
    moved = manager_path.with_name("manager-original")
    manager_path.rename(moved)
    manager_path.symlink_to(moved, target_is_directory=True)
    with pytest.raises(CgroupV2ObservationError):
        _observe(context)


def test_wrong_mount_root_filesystem_device_or_mountpoint_is_unresolved(tmp_path: Path) -> None:
    context = _context(tmp_path)
    root = context[3]
    root_info = root.stat()
    wrong_device = (os.major(root_info.st_dev) + 1, os.minor(root_info.st_dev) + 1)
    cases = (
        (_mountinfo_line(root, mount_root="/not-the-root"), "full-root"),
        (_mountinfo_line(root, filesystem="tmpfs"), "full-root"),
        (_mountinfo_line(root, device=wrong_device), "device does not match"),
        (
            _mountinfo_line(root, mount_point=str(root.parent / "other-cgroup")),
            "missing or ambiguous",
        ),
    )
    for entry, message in cases:

        def source() -> bytes | str:
            return entry

        with pytest.raises(CgroupV2ObservationError, match=message):
            _observe(context, source=source)


def test_ambiguous_and_duplicate_mountinfo_entries_are_unresolved(tmp_path: Path) -> None:
    context = _context(tmp_path)
    root = context[3]
    entry = _mountinfo_line(root, mount_id=41)
    with pytest.raises(CgroupV2ObservationError, match="ambiguous"):
        _observe(context, source=lambda: entry + _mountinfo_line(root, mount_id=42))
    with pytest.raises(CgroupV2ObservationError, match="duplicate"):
        _observe(context, source=lambda: entry + entry)


def test_nested_mount_below_pinned_cgroup_root_is_unresolved(tmp_path: Path) -> None:
    context = _context(tmp_path)
    root = context[3]
    entries = _mountinfo_line(root) + _mountinfo_line(
        root,
        mount_id=42,
        mount_point=str(root / "codex.slice"),
    )
    with pytest.raises(CgroupV2ObservationError, match="nested mount"):
        _observe(context, source=lambda: entries)


def test_nested_mount_appearing_in_second_snapshot_is_unresolved(tmp_path: Path) -> None:
    context = _context(tmp_path)
    root = context[3]
    calls = 0

    def changing_mounts() -> str:
        nonlocal calls
        calls += 1
        current = _mountinfo_line(root)
        if calls == 1:
            return current
        return current + _mountinfo_line(
            root,
            mount_id=42,
            mount_point=str(root / "codex.slice"),
        )

    with pytest.raises(CgroupV2ObservationError, match="nested mount"):
        _observe(context, source=changing_mounts)
    assert calls == 2


@pytest.mark.parametrize(
    "mountinfo",
    [
        b"",
        b"not mountinfo\n",
        b"41 1 8:1 / /tmp rw - cgroup2 cgroup rw\n41 1 8:1 / /tmp rw - cgroup2 cgroup rw\n",
        b"41 1 8:1 / /tmp\\777root rw - cgroup2 cgroup rw\n",
        b"41 1 8:1 / /tmp\xff rw - cgroup2 cgroup rw\n",
        b"41 1 8:1 / /tmp rw - cgroup2 cgroup rw - extra\n",
    ],
)
def test_malformed_mountinfo_is_rejected(tmp_path: Path, mountinfo: bytes) -> None:
    with pytest.raises(CgroupV2ObservationError):
        _parse_mountinfo(mountinfo)


def test_mountinfo_decodes_escaped_path_fields() -> None:
    parsed = _parse_mountinfo(
        b"41 1 8:1 /root\\040directory /mnt\\040space rw - cgroup2 cgroup rw\n"
    )
    assert parsed[0].root == "/root directory"
    assert parsed[0].mount_point == "/mnt space"


def test_mount_identity_change_during_bracket_is_unresolved(tmp_path: Path) -> None:
    context = _context(tmp_path)
    root = context[3]
    calls = 0

    def changing_mount() -> str:
        nonlocal calls
        calls += 1
        return _mountinfo_line(root, mount_id=41 if calls == 1 else 42)

    with pytest.raises(CgroupV2ObservationError, match="mount identity changed"):
        _observe(context, source=changing_mount)
    assert calls == 2


def test_root_and_manager_replacement_during_bracket_are_unresolved(tmp_path: Path) -> None:
    context = _context(tmp_path)
    root = context[3]
    calls = 0

    def replace_root() -> str:
        nonlocal calls
        calls += 1
        if calls == 2:
            moved = root.with_name("old-cgroup")
            root.rename(moved)
            root.mkdir()
        return _mountinfo_line(root)

    with pytest.raises(CgroupV2ObservationError):
        _observe(context, source=replace_root)

    context = _context(tmp_path / "second")
    manager = context[4]
    calls = 0

    def replace_manager() -> str:
        nonlocal calls
        calls += 1
        if calls == 2:
            moved = manager.with_name("old-manager")
            manager.rename(moved)
            manager.mkdir()
        return _mountinfo_line(context[3])

    with pytest.raises(CgroupV2ObservationError):
        _observe(context, source=replace_manager)


@pytest.mark.parametrize(
    "contents",
    [
        None,
        b"x" * 4097,
        b"populated \xff\n",
        b"populated 2\n",
        b"populated\n",
        b"populated 0",
        b"populated 0\n\n",
        b"populated 0\npopulated 1\n",
        b"frozen 0\n",
    ],
)
def test_cgroup_events_missing_oversized_or_malformed_is_unresolved(
    tmp_path: Path, contents: bytes | None
) -> None:
    context = _context(tmp_path, events=contents)
    with pytest.raises(CgroupV2ObservationError):
        _observe(context)


def test_unreadable_or_symlinked_cgroup_events_is_unresolved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    context = _context(tmp_path)
    real_open = os.open

    def reject_events(
        path: str | bytes,
        flags: int,
        mode: int = 0o777,
        *,
        dir_fd: int | None = None,
    ) -> int:
        if path == "cgroup.events":
            raise PermissionError("injected unreadable cgroup.events")
        if dir_fd is None:
            return real_open(path, flags, mode)
        return real_open(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "open", reject_events)
    with pytest.raises(CgroupV2ObservationError):
        _observe(context)
    monkeypatch.setattr(os, "open", real_open)

    context = _context(tmp_path / "second")
    unit_path = context[6]
    (unit_path / "cgroup.events").unlink()
    (unit_path / "cgroup.events").symlink_to("/dev/null")
    with pytest.raises(CgroupV2ObservationError):
        _observe(context)


def test_events_path_replacement_during_bracket_is_unresolved(tmp_path: Path) -> None:
    context = _context(tmp_path)
    root = context[3]
    events_path = context[6] / "cgroup.events"
    calls = 0

    def replace_events() -> str:
        nonlocal calls
        calls += 1
        if calls == 2:
            events_path.unlink()
            events_path.write_bytes(b"populated 1\n")
        return _mountinfo_line(root)

    with pytest.raises(CgroupV2ObservationError):
        _observe(context, source=replace_events)


def test_mountinfo_accepts_nsfs_pseudo_roots_but_not_other_noncanonical_roots() -> None:
    from agent_harness.providers.codex.cgroup_v2 import (
        CgroupV2ObservationError,
        _parse_mountinfo,
    )

    base = "36 28 0:30 / /sys/fs/cgroup rw - cgroup2 cgroup2 rw\n"
    nsfs = "3019 578 0:5 mnt:[4026533445] /run/snapd/ns/cups.mnt rw - nsfs nsfs rw\n"
    entries = _parse_mountinfo((base + nsfs).encode("ascii"))
    assert [entry.root for entry in entries] == ["/", "mnt:[4026533445]"]
    for bad_root in ("mnt:[x]", "relative", "mnt:[1]/x", "MNT:[1]", "mnt:1"):
        bad = f"3019 578 0:5 {bad_root} /run/x rw - nsfs nsfs rw\n"
        with pytest.raises(CgroupV2ObservationError):
            _parse_mountinfo((base + bad).encode("ascii"))
