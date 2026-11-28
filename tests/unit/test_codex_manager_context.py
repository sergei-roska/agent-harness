"""Offline pinned manager-context observations and failure-path checks."""

from __future__ import annotations

import asyncio
import ctypes
import errno
import fcntl
import os
import stat
import sys
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_codex_process_use import _parent_v2, _typed_intent_v2
from test_codex_recovery_capsule import _make_capsule, _make_v2_capsule, _recapture

from agent_harness.providers.codex.manager_context import (
    _F_GET_SEALS,
    _SYSTEMCTL_SNAPSHOT_SEALS,
    MAX_SYSTEMCTL_OUTPUT_BYTES,
    ManagerAnchorSnapshot,
    ManagerAttestationError,
    ManagerContextUnavailableError,
    _NamespaceFacts,
    _open_namespace_fd,
    _open_pidfd,
    _open_pinned_systemctl,
    _parse_proc_cgroup,
    _parse_proc_stat,
    _parse_property_output,
    _recheck_pidfd,
    _run_systemctl_query,
    pinned_manager_anchor,
    prelaunch_manager_root,
    same_retained_manager_identity,
)
from agent_harness.providers.codex.process_use import (
    INITIAL_CGROUP_NAMESPACE_INODE,
    NSFS_MAGIC,
)
from agent_harness.providers.codex.recovery_capsule import (
    PhysicalIdentity,
    RecoveryCapsule,
)


def _manager_root(uid: int) -> str:
    return f"/user.slice/user-{uid}.slice/user@{uid}.service"


def test_open_pidfd_uses_c_runtime_when_python_wrapper_is_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    libc_opener = getattr(ctypes.CDLL(None, use_errno=True), "pidfd_open", None)
    if not callable(libc_opener):
        pytest.skip("the local C runtime has no pidfd_open wrapper")
    monkeypatch.setattr(os, "pidfd_open", None, raising=False)

    fd = _open_pidfd(os.getpid())
    try:
        assert os.get_inheritable(fd) is False
        _recheck_pidfd(fd)
    finally:
        os.close(fd)


@pytest.mark.parametrize("pid", (0, -1, 2**31))
def test_open_pidfd_rejects_out_of_range_pid_before_c_runtime_lookup(
    monkeypatch: pytest.MonkeyPatch,
    pid: int,
) -> None:
    monkeypatch.setattr(os, "pidfd_open", None, raising=False)
    monkeypatch.setattr(
        ctypes,
        "CDLL",
        lambda *args, **kwargs: pytest.fail("out-of-range PID reached C runtime lookup"),
    )

    with pytest.raises(ManagerContextUnavailableError):
        _open_pidfd(pid)


def test_open_pidfd_maps_c_runtime_errno_to_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def libc_opener(_pid: int, _flags: int) -> int:
        return -1

    monkeypatch.setattr(os, "pidfd_open", None, raising=False)
    monkeypatch.setattr(
        ctypes,
        "CDLL",
        lambda *args, **kwargs: SimpleNamespace(pidfd_open=libc_opener),
    )
    monkeypatch.setattr(ctypes, "get_errno", lambda: errno.EPERM)

    with pytest.raises(ManagerContextUnavailableError) as error:
        _open_pidfd(os.getpid())

    assert isinstance(error.value.__cause__, OSError)
    assert error.value.__cause__.errno == errno.EPERM


def _stat_bytes(pid: int, *, state: str = "S", start_time: int = 123456) -> bytes:
    tail = [state, *(["0"] * 18), str(start_time)]
    return f"{pid} (systemd) manager) {' '.join(tail)}\n".encode("ascii")


def _identity(path: Path) -> PhysicalIdentity:
    info = path.stat()
    return PhysicalIdentity(
        path=str(path),
        kind="directory",
        device=info.st_dev,
        inode=info.st_ino,
        owner_uid=info.st_uid,
        mode=stat.S_IMODE(info.st_mode),
    )


class _HarnessNamespaces:
    """Offline stand-in for the Harness's own namespace links; manager links do not exist here."""

    def __init__(self) -> None:
        self.kinds: dict[int, tuple[str, int]] = {}
        self.magic = NSFS_MAGIC
        self.inodes = {"cgroup": INITIAL_CGROUP_NAMESPACE_INODE, "mnt": 4026531840}
        self.opened: list[str] = []

    def open(self, name: str) -> int:
        self.opened.append(name)
        fd = os.eventfd(0, os.EFD_CLOEXEC | os.EFD_NONBLOCK)
        self.kinds[fd] = (name, self.inodes[name])
        return fd

    def probe(self, fd: int) -> _NamespaceFacts:
        _, inode = self.kinds[fd]
        return _NamespaceFacts(self.magic, 4, inode)


def _mountinfo(
    cgroup_root: str,
    *,
    extra_ids: tuple[int, ...] = (),
    cgroup2_root: str = "/",
    cgroup2_count: int = 1,
    cgroup2_mount_id: int = 36,
    nested: bool = False,
) -> bytes:
    lines = ["1 1 0:1 / / rw - rootfs rootfs rw"]
    for index in range(cgroup2_count):
        lines.append(
            f"{cgroup2_mount_id + index} 1 0:30 {cgroup2_root} {cgroup_root} rw,nosuid shared:8"
            " - cgroup2 cgroup2 rw"
        )
    lines.extend(f"{item} 1 0:{item} / /mnt/extra{item} rw - tmpfs tmpfs rw" for item in extra_ids)
    if nested:
        lines.append(f"900 36 0:900 / {cgroup_root}/nested rw - tmpfs tmpfs rw")
    return ("\n".join(lines) + "\n").encode("ascii")


class _QuerySource:
    def __init__(
        self,
        capsule: RecoveryCapsule,
        manager_root: str,
        pid: int,
        *,
        user_payload: bytes | None = None,
        service_payload: bytes | None = None,
        init_payload: bytes | None = None,
    ) -> None:
        self.capsule = capsule
        self.manager_root = manager_root
        self.pid = pid
        self.user_payload = user_payload
        self.service_payload = service_payload
        self.init_payload = init_payload
        self.calls: list[tuple[str, ...]] = []
        self.mutate: Callable[[str, int, str], bytes | None] | None = None

    async def __call__(
        self,
        argv: tuple[str, ...],
        env: dict[str, str] | Any,
        timeout: float,
        *,
        pass_fds: tuple[int, ...],
    ) -> bytes:
        self.calls.append(argv)
        assert argv[0].startswith("/proc/self/fd/")
        fd = int(argv[0].rsplit("/", 1)[1])
        assert pass_fds == (fd,)
        os.fstat(fd)
        assert "--all" in argv
        assert "--no-pager" in argv
        assert "--no-ask-password" in argv
        assert env == {
            "PATH": self.capsule.scope.launcher_path,
            "XDG_RUNTIME_DIR": self.capsule.runtime_dir.path,
        }
        assert timeout == self.capsule.scope.command_timeout
        if "--user" in argv:
            assert "--system" not in argv
            assert tuple(arg for arg in argv if arg.startswith("--property=")) == (
                "--property=ControlGroup",
            )
            kind = "init" if argv[-1] == "init.scope" else "user"
            if self.mutate is not None:
                value = self.mutate(kind, len(self.calls), self.manager_root)
                if value is not None:
                    return value
            if kind == "init":
                if self.init_payload is not None:
                    return self.init_payload
                return f"ControlGroup={self.manager_root}/init.scope\n".encode("ascii")
            if self.user_payload is not None:
                return self.user_payload
            return f"ControlGroup={self.manager_root}\n".encode("ascii")

        assert "--system" in argv
        assert "--user" not in argv
        service_unit = f"user@{self.capsule.runtime_uid}.service"
        assert argv[-1] == service_unit
        assert set(arg for arg in argv if arg.startswith("--property=")) == {
            "--property=Id",
            "--property=LoadState",
            "--property=ActiveState",
            "--property=ControlGroup",
            "--property=MainPID",
        }
        if self.mutate is not None:
            value = self.mutate("service", len(self.calls), self.manager_root)
            if value is not None:
                return value
        if self.service_payload is not None:
            return self.service_payload
        return (
            f"Id={service_unit}\n"
            f"LoadState=loaded\n"
            f"ActiveState=active\n"
            f"ControlGroup={self.manager_root}\n"
            f"MainPID={self.pid}\n"
        ).encode("ascii")


def _setup(
    tmp_path: Path,
    *,
    capsule: RecoveryCapsule | None = None,
    user_payload: bytes | None = None,
    service_payload: bytes | None = None,
    proc_reader: Any = None,
    namespaces: _HarnessNamespaces | None = None,
    pidfd_opener: Any = None,
    init_payload: bytes | None = None,
) -> tuple[
    RecoveryCapsule,
    Any,
    Any,
    Path,
    Path,
    _QuerySource,
    Path,
    dict[str, Any],
]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    capsule = capsule or _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    manager_root = intent.manager_control_group_root
    manager_path = Path(capsule.cgroup_root.path).joinpath(*manager_root.split("/")[1:])
    manager_path.mkdir(parents=True, mode=0o700)
    intent_data = intent.model_dump(mode="python")
    intent_data["manager_control_group_root_identity"] = _identity(manager_path)
    intent = type(intent).model_validate(intent_data)
    parent = _parent_v2(intent)

    pid = os.getpid()
    proc_root = tmp_path / "proc"
    process_dir = proc_root / str(pid)
    process_dir.mkdir(parents=True)
    stat_path = process_dir / "stat"
    cgroup_path = process_dir / "cgroup"
    stat_path.write_bytes(_stat_bytes(pid))
    cgroup_path.write_bytes(f"0::{manager_root}/init.scope\n".encode("ascii"))
    mountinfo = _mountinfo(capsule.cgroup_root.path, extra_ids=(40, 41))
    (process_dir / "mountinfo").write_bytes(mountinfo)
    (proc_root / "self").mkdir()
    (proc_root / "self" / "mountinfo").write_bytes(mountinfo)

    source = _QuerySource(
        capsule,
        manager_root,
        pid,
        user_payload=user_payload,
        service_payload=service_payload,
        init_payload=init_payload,
    )
    fake_namespaces = namespaces or _HarnessNamespaces()

    def read_proc(path: str, max_bytes: int) -> bytes:
        data = Path(path).read_bytes()
        assert len(data) <= max_bytes
        return data

    def open_live_pidfd(_: int) -> int:
        return os.eventfd(0, os.EFD_CLOEXEC | os.EFD_NONBLOCK)

    options: dict[str, Any] = {
        "_query_runner": source,
        "_proc_reader": proc_reader or read_proc,
        "_namespace_opener": fake_namespaces.open,
        "_namespace_probe": fake_namespaces.probe,
        "_pidfd_opener": pidfd_opener or open_live_pidfd,
        "_proc_root": proc_root,
    }
    return capsule, intent, parent, manager_path, process_dir, source, proc_root, options


def _context(setup: tuple[Any, ...]) -> Any:
    capsule, intent, parent, _, _, _, _, options = setup
    return pinned_manager_anchor(intent, parent, capsule, **options)


@pytest.mark.asyncio
async def test_anchor_holds_descriptors_and_revalidates_on_normal_exit(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    source = setup[5]
    anchor = None
    async with _context(setup) as pinned:
        anchor = pinned
        assert isinstance(pinned.before, ManagerAnchorSnapshot)
        assert pinned.after is None
        manager_root = setup[1].manager_control_group_root
        assert pinned.before.manager_control_group == manager_root
        assert pinned.before.user_service_control_group == manager_root
        assert pinned.before.proc_main_pid_cgroup == f"{manager_root}/init.scope"
        assert pinned.before.user_service_main_pid == os.getpid()
        assert pinned.before.attestation_version == 1
        assert pinned.before.user_manager_init_scope_control_group == f"{manager_root}/init.scope"
        assert pinned.before.observer_cgroup_namespace.inode == INITIAL_CGROUP_NAMESPACE_INODE
        assert pinned.before.cgroup2_mount_id == 36
        assert pinned.before.cgroup2_mount_point == setup[0].cgroup_root.path
        assert pinned.before.mount_count == 4
        assert pinned.before.mountinfo_attempts == 1
        assert pinned.held_descriptor_count >= 8
        for fd in pinned._held_fds:
            os.fstat(fd)
        current = await pinned.revalidate()
        assert current.main_pid_start_time == pinned.before.main_pid_start_time
    assert anchor is not None and anchor.after is not None
    assert len(source.calls) == 12
    for fd in anchor._held_fds:
        with pytest.raises(OSError):
            os.fstat(fd)


@pytest.mark.asyncio
async def test_anchor_closes_only_after_explicit_successful_revalidation(
    tmp_path: Path,
) -> None:
    setup = _setup(tmp_path)
    anchor = None
    async with _context(setup) as pinned:
        anchor = pinned
        with pytest.raises(ManagerContextUnavailableError, match="successful final revalidation"):
            pinned.close_after_revalidation()
        descriptors = pinned._held_fds
        await pinned.revalidate()
        pinned.close_after_revalidation()
        assert pinned._closed
        for fd in descriptors:
            with pytest.raises(OSError):
                os.fstat(fd)
    assert anchor is not None and anchor._closed


@pytest.mark.asyncio
async def test_prelaunch_manager_root_is_held_without_stop_capability(tmp_path: Path) -> None:
    capsule = _make_v2_capsule(tmp_path)
    setup = _setup(tmp_path, capsule=capsule)
    capture = None
    async with prelaunch_manager_root(capsule, **setup[7]) as held:
        capture = held
        assert held.control_group == setup[1].manager_control_group_root
        assert held.physical_identity == setup[1].manager_control_group_root_identity
        assert held.anchor._stop_capability is None
        assert await held.anchor.revalidate()
    assert capture is not None and capture.anchor.after is not None
    assert capture.anchor._closed
    with pytest.raises(ManagerContextUnavailableError):
        await capture.anchor.revalidate()


@pytest.mark.asyncio
async def test_prelaunch_manager_root_rejects_replaced_root(tmp_path: Path) -> None:
    capsule = _make_v2_capsule(tmp_path)
    setup = _setup(tmp_path, capsule=capsule)
    manager_path = setup[3]
    with pytest.raises(ManagerContextUnavailableError):
        async with prelaunch_manager_root(capsule, **setup[7]) as held:
            manager_path.rename(manager_path.with_name("manager.old"))
            manager_path.mkdir(mode=0o700)
            await held.anchor.revalidate()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"ControlGroup=/user.slice/root\nControlGroup=/user.slice/root\n",
        b"ControlGroup=/user.slice/root",
        b"ControlGroup=/user.slice/\xff\n",
        b"ControlGroup=relative\n",
    ],
)
async def test_bad_manager_properties_fail_closed(tmp_path: Path, payload: bytes) -> None:
    setup = _setup(tmp_path, user_payload=payload)
    with pytest.raises(ManagerContextUnavailableError):
        async with _context(setup):
            pytest.fail("invalid manager properties reached the context body")


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["identity", "load", "active", "pid", "overflow-pid"])
async def test_bad_service_identity_state_or_pid_fails_closed(tmp_path: Path, change: str) -> None:
    setup = _setup(tmp_path)
    capsule, _, _, _, _, source, _, _ = setup
    unit = f"user@{capsule.runtime_uid}.service"
    values = {
        "Id": unit,
        "LoadState": "loaded",
        "ActiveState": "active",
        "ControlGroup": source.manager_root,
        "MainPID": str(os.getpid()),
    }
    if change == "identity":
        values["Id"] = "wrong.service"
    elif change == "load":
        values["LoadState"] = "not-found"
    elif change == "active":
        values["ActiveState"] = "inactive"
    elif change == "overflow-pid":
        values["MainPID"] = str(2**31)
    else:
        values["MainPID"] = "0"
    source.service_payload = "".join(f"{key}={value}\n" for key, value in values.items()).encode(
        "ascii"
    )
    with pytest.raises(ManagerContextUnavailableError):
        async with _context(setup):
            pytest.fail("invalid service properties reached the context body")


@pytest.mark.asyncio
async def test_manager_roots_must_match_the_retained_locator(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    source = setup[5]
    source.manager_root = "/user.slice/other.service"
    with pytest.raises(ManagerAttestationError, match="do not match intent") as error:
        async with _context(setup):
            pytest.fail("mismatched manager root reached the context body")
    assert error.value.reason == "MANAGER_ROOT_MISMATCH"


@pytest.mark.asyncio
async def test_observer_uid_must_match_the_capsule_runtime_uid(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup = _setup(tmp_path)
    monkeypatch.setattr(os, "geteuid", lambda: os.getuid() + 1)
    with pytest.raises(ManagerContextUnavailableError, match="UID does not match"):
        async with _context(setup):
            pytest.fail("mismatched observer UID reached the context body")


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", ["start", "state", "cgroup"])
async def test_proc_identity_changes_during_context_are_rejected(
    tmp_path: Path, changed: str
) -> None:
    setup = _setup(tmp_path)
    process_dir = setup[4]
    stat_path = process_dir / "stat"
    cgroup_path = process_dir / "cgroup"
    anchor = None
    with pytest.raises(ManagerContextUnavailableError):
        async with _context(setup) as pinned:
            anchor = pinned
            if changed == "start":
                stat_path.write_bytes(_stat_bytes(os.getpid(), start_time=654321))
            elif changed == "state":
                stat_path.write_bytes(_stat_bytes(os.getpid(), state="Z"))
            else:
                cgroup_path.write_bytes(b"0::/user.slice/changed/init.scope\n")
    assert anchor is not None
    for fd in anchor._held_fds:
        with pytest.raises(OSError):
            os.fstat(fd)


@pytest.mark.asyncio
async def test_pidfd_exit_is_unresolved(tmp_path: Path) -> None:
    event_fds: list[int] = []

    def ended_pidfd(_: int) -> int:
        fd = os.eventfd(1, os.EFD_CLOEXEC | os.EFD_NONBLOCK)
        event_fds.append(fd)
        return fd

    setup = _setup(tmp_path, pidfd_opener=ended_pidfd)
    with pytest.raises(ManagerContextUnavailableError, match="has exited"):
        async with _context(setup):
            pytest.fail("an exited manager pidfd reached the context body")
    assert len(event_fds) == 1
    with pytest.raises(OSError):
        os.fstat(event_fds[0])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mutation",
    ["wrong-magic", "wrong-inode", "not-initial-at-revalidation", "replaced-mnt"],
)
async def test_harness_namespace_refusals_and_replacement(tmp_path: Path, mutation: str) -> None:
    namespaces = _HarnessNamespaces()
    if mutation == "wrong-magic":
        namespaces.magic = 0x12345678
    elif mutation == "wrong-inode":
        namespaces.inodes["cgroup"] = INITIAL_CGROUP_NAMESPACE_INODE + 2
    setup = _setup(tmp_path, namespaces=namespaces)
    if mutation in ("wrong-magic", "wrong-inode"):
        with pytest.raises(ManagerAttestationError) as error:
            async with _context(setup):
                pytest.fail("a non-initial cgroup namespace reached the context body")
        assert error.value.reason == "HARNESS_CGROUPNS_NOT_INITIAL"
        assert len(setup[5].calls) == 0, "no manager query before the step 1 check"
        return
    with pytest.raises(ManagerAttestationError) as error:
        async with _context(setup):
            if mutation == "replaced-mnt":
                namespaces.inodes["mnt"] += 1
            else:
                namespaces.inodes["cgroup"] += 2
    assert error.value.reason == (
        "NAMESPACE_CHANGED" if mutation == "replaced-mnt" else "HARNESS_CGROUPNS_NOT_INITIAL"
    )


def test_unreadable_harness_namespace_links_refuse(monkeypatch: pytest.MonkeyPatch) -> None:
    def denied(path: str, flags: int) -> int:
        raise PermissionError(errno.EACCES, "denied", path)

    monkeypatch.setattr(os, "open", denied)
    with pytest.raises(ManagerAttestationError) as cgroup_error:
        _open_namespace_fd("cgroup")
    assert cgroup_error.value.reason == "HARNESS_CGROUPNS_NOT_INITIAL"
    with pytest.raises(ManagerContextUnavailableError) as mount_error:
        _open_namespace_fd("mnt")
    assert not isinstance(mount_error.value, ManagerAttestationError)
    with pytest.raises(ManagerContextUnavailableError):
        _open_namespace_fd("net")


@pytest.mark.asyncio
@pytest.mark.parametrize("replace", ["root", "manager"])
async def test_directory_replacement_during_context_is_unresolved(
    tmp_path: Path, replace: str
) -> None:
    setup = _setup(tmp_path)
    capsule, _, _, manager_path, _, _, _, _ = setup
    path = Path(capsule.cgroup_root.path) if replace == "root" else manager_path
    with pytest.raises(ManagerContextUnavailableError, match="replaced|identity changed"):
        async with _context(setup):
            moved = path.with_name(f"old-{path.name}")
            path.rename(moved)
            path.mkdir(mode=0o700)


@pytest.mark.asyncio
@pytest.mark.parametrize("changed_endpoint", ["user", "service"])
async def test_manager_requery_mismatch_is_unresolved(
    tmp_path: Path,
    changed_endpoint: str,
) -> None:
    setup = _setup(tmp_path)
    source = setup[5]

    def change_on_exit(kind: str, call: int, root: str) -> bytes | None:
        if changed_endpoint == "user" and kind == "user" and call >= 7:
            return f"ControlGroup={root}/changed\n".encode("ascii")
        if changed_endpoint == "service" and kind == "service" and call >= 9:
            unit = f"user@{source.capsule.runtime_uid}.service"
            return (
                f"Id={unit}\n"
                "LoadState=loaded\n"
                "ActiveState=active\n"
                f"ControlGroup={root}\n"
                f"MainPID={os.getpid() + 1}\n"
            ).encode("ascii")
        return None

    source.mutate = change_on_exit
    with pytest.raises(ManagerContextUnavailableError):
        async with _context(setup):
            pass


@pytest.mark.asyncio
async def test_runtime_directory_replacement_during_user_query_is_unresolved(
    tmp_path: Path,
) -> None:
    setup = _setup(tmp_path)
    capsule, _, _, _, _, source, _, _ = setup
    runtime_dir = Path(capsule.runtime_dir.path)

    def replace_during_user_query(kind: str, call: int, _: str) -> bytes | None:
        if kind == "user" and call == 1:
            moved = runtime_dir.with_name("old-runtime")
            runtime_dir.rename(moved)
            runtime_dir.mkdir(mode=0o700)
        return None

    source.mutate = replace_during_user_query
    with pytest.raises(ManagerContextUnavailableError, match="replaced|changed"):
        async with _context(setup):
            pytest.fail("replaced runtime directory reached the context body")


@pytest.mark.asyncio
async def test_runtime_directory_replacement_during_service_query_is_unresolved(
    tmp_path: Path,
) -> None:
    setup = _setup(tmp_path)
    capsule, _, _, _, _, source, _, _ = setup
    runtime_dir = Path(capsule.runtime_dir.path)

    def replace_during_final_service_query(kind: str, call: int, _: str) -> bytes | None:
        if kind == "service" and call == 9:
            moved = runtime_dir.with_name("old-runtime")
            runtime_dir.rename(moved)
            runtime_dir.mkdir(mode=0o700)
        return None

    source.mutate = replace_during_final_service_query
    with pytest.raises(ManagerContextUnavailableError, match="replaced|changed"):
        async with _context(setup):
            pass


def test_strict_proc_parsers_reject_reuse_zombies_and_hybrid_cgroups() -> None:
    pid = os.getpid()
    assert _parse_proc_stat(_stat_bytes(pid), pid) == ("S", 123456)
    with pytest.raises(ManagerContextUnavailableError):
        _parse_proc_stat(_stat_bytes(pid + 1), pid)
    with pytest.raises(ManagerContextUnavailableError):
        _parse_proc_stat(_stat_bytes(pid, state="Z"), pid)
    with pytest.raises(ManagerContextUnavailableError):
        _parse_proc_stat(_stat_bytes(pid, start_time=0), pid)
    with pytest.raises(ManagerContextUnavailableError):
        _parse_proc_stat(_stat_bytes(pid) + b"extra\n", pid)
    with pytest.raises(ManagerContextUnavailableError):
        _parse_proc_stat(_stat_bytes(pid, start_time=2**63), pid)
    manager_root = _manager_root(os.getuid())
    assert _parse_proc_cgroup(f"0::{manager_root}/init.scope\n".encode(), manager_root)
    with pytest.raises(ManagerContextUnavailableError):
        _parse_proc_cgroup(
            f"0::{manager_root}/init.scope\n1:name=systemd:/system.slice\n".encode(),
            manager_root,
        )


def test_property_parser_rejects_missing_duplicate_and_extra_fields() -> None:
    expected = frozenset({"ControlGroup"})
    for payload in (
        b"",
        b"ControlGroup=/user.slice/root\nControlGroup=/user.slice/root\n",
        b"ControlGroup=/user.slice/root\nUnexpected=x\n",
        b"ControlGroup=/user.slice/root",
        b"ControlGroup=/user.slice/\xff\n",
    ):
        with pytest.raises(ManagerContextUnavailableError):
            _parse_property_output(payload, expected)


def _write_script(path: Path, body: str) -> None:
    path.write_text(f"#!{sys.executable}\n{body}\n", encoding="ascii")
    path.chmod(0o700)


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", ["stdout", "stderr"])
async def test_systemctl_runner_bounds_both_output_streams(tmp_path: Path, stream: str) -> None:
    path = tmp_path / "fake-systemctl"
    writer = "sys.stdout" if stream == "stdout" else "sys.stderr"
    _write_script(
        path,
        f"import sys\n{writer}.write('x' * {MAX_SYSTEMCTL_OUTPUT_BYTES + 1})\n",
    )
    with pytest.raises(ManagerContextUnavailableError, match="output exceeds"):
        await _run_systemctl_query((str(path),), {}, timeout=2.0)


@pytest.mark.asyncio
async def test_systemctl_runner_timeout_kills_and_reaps_only_its_child(tmp_path: Path) -> None:
    path = tmp_path / "fake-systemctl"
    pid_path = tmp_path / "child.pid"
    _write_script(
        path,
        "import os, time\n"
        f"open({str(pid_path)!r}, 'w', encoding='ascii').write(str(os.getpid()))\n"
        "time.sleep(30)\n",
    )
    with pytest.raises(ManagerContextUnavailableError, match="timed out"):
        await _run_systemctl_query((str(path),), {}, timeout=0.05)
    child_pid = int(pid_path.read_text(encoding="ascii"))
    with pytest.raises(ProcessLookupError):
        os.kill(child_pid, 0)


@pytest.mark.asyncio
async def test_systemctl_runner_cancellation_kills_and_reaps_only_its_child(
    tmp_path: Path,
) -> None:
    path = tmp_path / "fake-systemctl"
    pid_path = tmp_path / "child.pid"
    _write_script(
        path,
        "import os, time\n"
        f"open({str(pid_path)!r}, 'w', encoding='ascii').write(str(os.getpid()))\n"
        "time.sleep(30)\n",
    )
    task = asyncio.create_task(_run_systemctl_query((str(path),), {}, timeout=10.0))
    for _ in range(100):
        if pid_path.exists():
            break
        await asyncio.sleep(0.01)
    assert pid_path.exists()
    child_pid = int(pid_path.read_text(encoding="ascii"))
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    with pytest.raises(ProcessLookupError):
        os.kill(child_pid, 0)


@pytest.mark.asyncio
async def test_systemctl_fd_exec_survives_path_replacement(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    systemctl_path = Path(capsule.scope.systemctl)
    _write_script(systemctl_path, "print('original')")
    capsule = _recapture(capsule)
    with ExitStack() as stack:
        fd = _open_pinned_systemctl(capsule, stack)
        old = systemctl_path.with_name("systemctl-original")
        systemctl_path.rename(old)
        _write_script(systemctl_path, "print('replacement')")
        result = await _run_systemctl_query(
            (f"/proc/self/fd/{fd}",),
            {},
            timeout=2.0,
            pass_fds=(fd,),
        )
    assert result == b"original\n"


@pytest.mark.asyncio
async def test_systemctl_snapshot_exec_ignores_in_place_source_mutation(
    tmp_path: Path,
) -> None:
    capsule = _make_capsule(tmp_path)
    systemctl_path = Path(capsule.scope.systemctl)
    _write_script(systemctl_path, "print('original')")
    capsule = _recapture(capsule)
    with ExitStack() as stack:
        fd = _open_pinned_systemctl(capsule, stack)
        systemctl_path.write_text(
            f"#!{sys.executable}\nprint('unvalidated replacement')\n",
            encoding="ascii",
        )
        assert fcntl.fcntl(fd, _F_GET_SEALS) & _SYSTEMCTL_SNAPSHOT_SEALS == (
            _SYSTEMCTL_SNAPSHOT_SEALS
        )
        result = await _run_systemctl_query(
            (f"/proc/self/fd/{fd}",),
            {},
            timeout=2.0,
            pass_fds=(fd,),
        )
    assert result == b"original\n"


def test_systemctl_snapshot_rejects_write_before_sealing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    capsule = _make_capsule(tmp_path)
    systemctl_path = Path(capsule.scope.systemctl)
    _write_script(systemctl_path, "print('original')")
    capsule = _recapture(capsule)
    real_write = os.write
    tampered = f"#!{sys.executable}\nprint('tampered')\n".encode("ascii")
    mutation_done = False

    def write_and_mutate(fd: int, payload: bytes) -> int:
        nonlocal mutation_done
        written = real_write(fd, payload)
        if not mutation_done:
            mutation_done = True
            writer_fd = os.open(f"/proc/self/fd/{fd}", os.O_WRONLY | os.O_CLOEXEC)
            try:
                assert os.pwrite(writer_fd, tampered, 0) == len(tampered)
            finally:
                os.close(writer_fd)
        return written

    monkeypatch.setattr(os, "write", write_and_mutate)
    with ExitStack() as stack:
        with pytest.raises(ManagerContextUnavailableError, match="snapshot content"):
            _open_pinned_systemctl(capsule, stack)


def test_systemctl_replacement_before_open_fails_identity_validation(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    systemctl_path = Path(capsule.scope.systemctl)
    _write_script(systemctl_path, "print('original')")
    capsule = _recapture(capsule)
    old = systemctl_path.with_name("systemctl-original")
    systemctl_path.rename(old)
    _write_script(systemctl_path, "print('replacement')")

    with ExitStack() as stack:
        with pytest.raises(ManagerContextUnavailableError, match="physical identity changed"):
            _open_pinned_systemctl(capsule, stack)


async def _refusal_reason(setup: tuple[Any, ...]) -> str:
    with pytest.raises(ManagerAttestationError) as error:
        async with _context(setup):
            pytest.fail("a refused attestation reached the context body")
    return error.value.reason


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("option", "payload", "reason"),
    [
        ("user_payload", b"ControlGroup=/user.slice/other.service\n", "MANAGER_ROOT_MISMATCH"),
        ("service_payload", None, "MANAGER_ROOT_MISMATCH"),
        ("init_payload", b"ControlGroup=/user.slice/other/init.scope\n", "MANAGER_ROOT_MISMATCH"),
        ("init_payload", b"ControlGroup=\n", "MANAGER_QUERY_FAILED"),
        ("init_payload", b"", "MANAGER_QUERY_FAILED"),
        ("init_payload", b"ControlGroup=relative\n", "MANAGER_QUERY_FAILED"),
        ("user_payload", b"ControlGroup=/a/../b\n", "MANAGER_QUERY_FAILED"),
    ],
)
async def test_manager_path_equation_and_query_refusals(
    tmp_path: Path, option: str, payload: bytes | None, reason: str
) -> None:
    setup = _setup(tmp_path)
    source = setup[5]
    if option == "service_payload":
        unit = f"user@{source.capsule.runtime_uid}.service"
        prefix_only = source.manager_root.rsplit("/", 1)[0]
        payload = (
            f"Id={unit}\nLoadState=loaded\nActiveState=active\n"
            f"ControlGroup={prefix_only}\nMainPID={os.getpid()}\n"
        ).encode("ascii")
    setattr(source, option, payload)
    assert await _refusal_reason(setup) == reason


@pytest.mark.asyncio
async def test_manager_query_runner_failure_is_a_query_refusal(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    source = setup[5]
    original = source.__call__

    async def failing(*args: Any, **kwargs: Any) -> bytes:
        if len(source.calls) >= 1:
            raise ManagerContextUnavailableError("pinned systemctl query timed out")
        return await original(*args, **kwargs)

    setup[7]["_query_runner"] = failing
    assert await _refusal_reason(setup) == "MANAGER_QUERY_FAILED"


def _proc_cgroup_reason(payload: bytes, root: str) -> str:
    with pytest.raises(ManagerAttestationError) as error:
        _parse_proc_cgroup(payload, root)
    return error.value.reason


@pytest.mark.parametrize(
    "payload",
    [
        b"0::/user.slice/a/../init.scope\n",
        b"0::relative/init.scope\n",
        b"0::/user.slice/a/init.scope (deleted)\n",
        b"1:name=systemd:/user.slice/a/init.scope\n",
        b"0::/user.slice/a/init.scope\n0::/user.slice/a/init.scope\n",
        b"0::/user.slice/a/init.scope",
        b"0::/user.slice/a/init.scope\x00\n",
        b"0::/user.slice/\xc3\xa9/init.scope\n",
        b"0::/user.slice//a/init.scope\n",
        b"",
        b"0:cpu:/user.slice/a/init.scope\n",
    ],
)
def test_proc_cgroup_parser_rejects_malformed_lines(payload: bytes) -> None:
    assert _proc_cgroup_reason(payload, "/user.slice/a") == "PROC_CGROUP_MALFORMED"


def test_proc_cgroup_parser_separates_mismatch_from_malformed() -> None:
    assert _proc_cgroup_reason(b"0::/user.slice/b/init.scope\n", "/user.slice/a") == (
        "PROC_CGROUP_MISMATCH"
    )
    assert _proc_cgroup_reason(b"0::/user.slice/a\n", "/user.slice/a") == "PROC_CGROUP_MISMATCH"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b"0::/user.slice/x/../init.scope\n", "PROC_CGROUP_MALFORMED"),
        (b"0::/user.slice/other/init.scope\n", "PROC_CGROUP_MISMATCH"),
    ],
)
async def test_proc_cgroup_refusals_reach_the_attestation(
    tmp_path: Path, content: bytes, reason: str
) -> None:
    setup = _setup(tmp_path)
    (setup[4] / "cgroup").write_bytes(content)
    assert await _refusal_reason(setup) == reason


def _write_mountinfo(
    setup: tuple[Any, ...], *, manager: bytes | None, harness: bytes | None
) -> None:
    if manager is not None:
        (setup[4] / "mountinfo").write_bytes(manager)
    if harness is not None:
        (setup[6] / "self" / "mountinfo").write_bytes(harness)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("which", "kwargs", "reason"),
    [
        ("manager", {"extra_ids": (40, 41, 42)}, "MOUNT_VIEW_MISMATCH"),
        ("harness", {"extra_ids": (40,)}, "MOUNT_VIEW_MISMATCH"),
        ("manager", {"cgroup2_mount_id": 37}, "MOUNT_VIEW_MISMATCH"),
        ("both", {"cgroup2_count": 0}, "CGROUP2_MOUNT_INVALID"),
        ("both", {"cgroup2_count": 2}, "CGROUP2_MOUNT_INVALID"),
        ("manager", {"cgroup2_root": "/system.slice"}, "CGROUP2_MOUNT_INVALID"),
        ("harness", {"nested": True}, "CGROUP2_MOUNT_INVALID"),
        ("manager", {"nested": True}, "CGROUP2_MOUNT_INVALID"),
    ],
)
async def test_mount_view_refusals(
    tmp_path: Path, which: str, kwargs: dict[str, Any], reason: str
) -> None:
    setup = _setup(tmp_path)
    root = setup[0].cgroup_root.path
    variant = _mountinfo(root, **{"extra_ids": (40, 41), **kwargs})
    _write_mountinfo(
        setup,
        manager=variant if which in ("manager", "both") else None,
        harness=variant if which in ("harness", "both") else None,
    )
    assert await _refusal_reason(setup) == reason


@pytest.mark.asyncio
async def test_mount_view_requires_the_pinned_mount_point(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    other = _mountinfo("/sys/fs/cgroup", extra_ids=(40, 41))
    _write_mountinfo(setup, manager=other, harness=other)
    assert await _refusal_reason(setup) == "CGROUP2_MOUNT_INVALID"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"1 1 0:1 / / rw rootfs rootfs rw\n",
        b"1 1 0:1 / / rw - rootfs rootfs rw\n1 1 0:1 / /x rw - tmpfs tmpfs rw\n",
        b"x" * ((4 << 20) + 1),
        b"1 1 0:1 / /caf\xc3\xa9 rw - rootfs rootfs rw\n",
    ],
)
async def test_malformed_mountinfo_is_refused(tmp_path: Path, payload: bytes) -> None:
    setup = _setup(tmp_path)
    harness = _mountinfo(setup[0].cgroup_root.path, extra_ids=(40, 41))
    _write_mountinfo(setup, manager=payload, harness=harness)
    setup[7]["_proc_reader"] = lambda path, _max: Path(path).read_bytes()
    assert await _refusal_reason(setup) == "MOUNTINFO_MALFORMED"


def _scripted_proc_reader(
    setup: tuple[Any, ...],
    variants: list[bytes],
    on_pair: Any = None,
) -> Any:
    """Serve mountinfo reads as (manager, Harness) pairs from `variants`, then repeat the last."""
    reads = {"mountinfo": 0}

    def read(path: str, max_bytes: int) -> bytes:
        if path.endswith("/mountinfo"):
            index = min(reads["mountinfo"] // 2, len(variants) - 1)
            reads["mountinfo"] += 1
            if on_pair is not None:
                on_pair(reads["mountinfo"])
            return variants[index]
        return Path(path).read_bytes()

    return read


@pytest.mark.asyncio
async def test_mount_view_changing_between_reads_exhausts_attempts_as_unstable(
    tmp_path: Path,
) -> None:
    setup = _setup(tmp_path)
    root = setup[0].cgroup_root.path
    # Each pair is internally consistent, but every pair differs from the previous one.
    variants = [_mountinfo(root, extra_ids=(40 + index,)) for index in range(8)]
    setup[7]["_proc_reader"] = _scripted_proc_reader(setup, variants)
    assert await _refusal_reason(setup) == "MOUNT_VIEW_UNSTABLE"


@pytest.mark.asyncio
async def test_mount_view_mismatch_wins_when_the_last_attempt_differs_across_processes(
    tmp_path: Path,
) -> None:
    setup = _setup(tmp_path)
    root = setup[0].cgroup_root.path
    reads = {"count": 0}

    def read(path: str, max_bytes: int) -> bytes:
        if not path.endswith("/mountinfo"):
            return Path(path).read_bytes()
        reads["count"] += 1
        return _mountinfo(root, extra_ids=(reads["count"] + 100,))

    setup[7]["_proc_reader"] = read
    assert await _refusal_reason(setup) == "MOUNT_VIEW_MISMATCH"


@pytest.mark.asyncio
async def test_a_stable_later_attempt_passes_and_records_the_attempt_count(
    tmp_path: Path,
) -> None:
    setup = _setup(tmp_path)
    root = setup[0].cgroup_root.path
    variants = [
        _mountinfo(root, extra_ids=(40,)),
        _mountinfo(root, extra_ids=(41,)),
        _mountinfo(root, extra_ids=(42,)),
        _mountinfo(root, extra_ids=(42,)),
    ]
    setup[7]["_proc_reader"] = _scripted_proc_reader(setup, variants)
    async with _context(setup) as pinned:
        assert pinned.before.mountinfo_attempts == 2
        assert pinned.before.mount_count == 3


@pytest.mark.asyncio
async def test_manager_exit_during_mount_reads_is_unstable(tmp_path: Path) -> None:
    pidfds: list[int] = []

    def live_pidfd(_: int) -> int:
        fd = os.eventfd(0, os.EFD_CLOEXEC | os.EFD_NONBLOCK)
        pidfds.append(fd)
        return fd

    setup = _setup(tmp_path, pidfd_opener=live_pidfd)

    def exit_after_second_read(count: int) -> None:
        if count == 4:
            os.eventfd_write(pidfds[0], 1)

    root = setup[0].cgroup_root.path
    setup[7]["_proc_reader"] = _scripted_proc_reader(
        setup, [_mountinfo(root, extra_ids=(40,))], exit_after_second_read
    )
    with pytest.raises(ManagerAttestationError, match="has exited") as error:
        async with _context(setup):
            pytest.fail("an exited manager reached the context body")
    assert error.value.reason == "MANAGER_PROCESS_UNSTABLE"


@pytest.mark.asyncio
async def test_unreadable_manager_mountinfo_after_exit_is_unstable_not_malformed(
    tmp_path: Path,
) -> None:
    pidfds: list[int] = []

    def live_pidfd(_: int) -> int:
        fd = os.eventfd(0, os.EFD_CLOEXEC | os.EFD_NONBLOCK)
        pidfds.append(fd)
        return fd

    setup = _setup(tmp_path, pidfd_opener=live_pidfd)

    def read(path: str, max_bytes: int) -> bytes:
        if path.endswith(f"/{os.getpid()}/mountinfo"):
            os.eventfd_write(pidfds[0], 1)
            raise ManagerContextUnavailableError("cannot open the exact manager proc file")
        return Path(path).read_bytes()

    setup[7]["_proc_reader"] = read
    assert await _refusal_reason(setup) == "MANAGER_PROCESS_UNSTABLE"

    setup = _setup(tmp_path / "live")

    def unreadable(path: str, max_bytes: int) -> bytes:
        if path.endswith(f"/{os.getpid()}/mountinfo"):
            raise ManagerContextUnavailableError("cannot open the exact manager proc file")
        return Path(path).read_bytes()

    setup[7]["_proc_reader"] = unreadable
    assert await _refusal_reason(setup) == "MOUNTINFO_MALFORMED"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("change", "reason"),
    [("start", "MANAGER_PROCESS_UNSTABLE"), ("cgroup", "PROC_CGROUP_MISMATCH")],
)
async def test_process_identity_changing_during_the_mount_reads_is_refused(
    tmp_path: Path, change: str, reason: str
) -> None:
    setup = _setup(tmp_path)
    process_dir = setup[4]
    root = setup[0].cgroup_root.path

    def mutate(count: int) -> None:
        if count == 4:
            if change == "start":
                (process_dir / "stat").write_bytes(_stat_bytes(os.getpid(), start_time=777))
            else:
                (process_dir / "cgroup").write_bytes(b"0::/user.slice/other/init.scope\n")

    setup[7]["_proc_reader"] = _scripted_proc_reader(
        setup, [_mountinfo(root, extra_ids=(40, 41))], mutate
    )
    assert await _refusal_reason(setup) == reason


@pytest.mark.asyncio
async def test_attestation_never_opens_manager_namespace_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup = _setup(tmp_path)
    options = dict(setup[7])
    options["_namespace_opener"] = _open_namespace_fd
    options["_namespace_probe"] = lambda fd: _NamespaceFacts(
        NSFS_MAGIC, 4, INITIAL_CGROUP_NAMESPACE_INODE
    )
    opened: list[str] = []
    real_open = os.open

    def recording_open(path: Any, *args: Any, **kwargs: Any) -> int:
        opened.append(os.fspath(path))
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", recording_open)
    async with pinned_manager_anchor(setup[1], setup[2], setup[0], **options) as pinned:
        await pinned.revalidate()
    monkeypatch.undo()
    namespace_paths = [path for path in opened if "/ns/" in path]
    assert namespace_paths
    assert set(namespace_paths) <= {"/proc/self/ns/cgroup", "/proc/self/ns/mnt"}
    assert not [path for path in opened if f"/proc/{os.getpid()}/" in path and "/ns" in path]


@pytest.mark.asyncio
async def test_prelaunch_capture_applies_the_same_attestation(tmp_path: Path) -> None:
    capsule = _make_v2_capsule(tmp_path)
    namespaces = _HarnessNamespaces()
    namespaces.inodes["cgroup"] = INITIAL_CGROUP_NAMESPACE_INODE + 4
    setup = _setup(tmp_path, capsule=capsule, namespaces=namespaces)
    with pytest.raises(ManagerAttestationError) as error:
        async with prelaunch_manager_root(capsule, **setup[7]):
            pytest.fail("a non-initial cgroup namespace reached the prelaunch body")
    assert error.value.reason == "HARNESS_CGROUPNS_NOT_INITIAL"

    (tmp_path / "second").mkdir()
    second_capsule = _make_v2_capsule(tmp_path / "second")
    setup = _setup(tmp_path / "second", capsule=second_capsule)
    setup[5].init_payload = b"ControlGroup=/user.slice/other/init.scope\n"
    with pytest.raises(ManagerAttestationError) as mismatch:
        async with prelaunch_manager_root(second_capsule, **setup[7]):
            pytest.fail("a mismatched init.scope reached the prelaunch body")
    assert mismatch.value.reason == "MANAGER_ROOT_MISMATCH"


@pytest.mark.asyncio
@pytest.mark.parametrize("replace", ["root", "manager"])
async def test_manager_root_replacement_has_a_step_four_reason(
    tmp_path: Path, replace: str
) -> None:
    setup = _setup(tmp_path)
    path = Path(setup[0].cgroup_root.path) if replace == "root" else setup[3]
    with pytest.raises(ManagerAttestationError) as error:
        async with _context(setup):
            path.rename(path.with_name(f"old-{path.name}"))
            path.mkdir(mode=0o700)
    assert error.value.reason == "MANAGER_ROOT_IDENTITY_CHANGED"


_STORED_BOOT_ID = "01234567-89ab-cdef-0123-456789abcdef"
_CURRENT_BOOT_ID = "fedcba98-7654-3210-fedc-ba9876543210"


def _replace_control_group_directory(path: Path) -> None:
    """Recreate one ControlGroup directory so only its inode changes."""
    previous = _identity(path)
    replaced = path.with_name(f"old-{path.name}")
    path.rename(replaced)
    path.mkdir(mode=0o700)
    os.chmod(path, previous.mode)
    current = _identity(path)
    assert current.inode != previous.inode
    assert current.device == previous.device
    assert current.path == previous.path
    assert current.owner_uid == previous.owner_uid
    assert current.mode == previous.mode


@pytest.mark.asyncio
async def test_reboot_reattests_manager_root_when_device_and_path_match(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    manager_path = setup[3]
    stored = setup[1].manager_control_group_root_identity
    _replace_control_group_directory(manager_path)
    options = dict(setup[7])
    async with pinned_manager_anchor(
        setup[1],
        setup[2],
        setup[0],
        stored_boot_id=_STORED_BOOT_ID,
        current_boot_id=_CURRENT_BOOT_ID,
        **options,
    ) as pinned:
        attested = pinned.before.manager_control_group_root_identity
        assert attested.inode == manager_path.stat().st_ino
        assert attested.inode != stored.inode
        assert attested.device == stored.device
        assert attested.path == stored.path
        assert await pinned.revalidate()


@pytest.mark.asyncio
async def test_same_boot_control_group_inode_change_is_refused(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    _replace_control_group_directory(setup[3])
    options = dict(setup[7])
    with pytest.raises(ManagerAttestationError) as error:
        async with pinned_manager_anchor(
            setup[1],
            setup[2],
            setup[0],
            stored_boot_id=_STORED_BOOT_ID,
            current_boot_id=_STORED_BOOT_ID,
            **options,
        ):
            pytest.fail("a same-boot ControlGroup replacement reached the anchor body")
    assert error.value.reason == "MANAGER_ROOT_IDENTITY_CHANGED"


def _retained_snapshot(**updates: Any) -> ManagerAnchorSnapshot:
    root = "/user.slice/user-1000.slice/user@1000.service"
    identity = PhysicalIdentity(
        path=f"/sys/fs/cgroup{root}",
        kind="directory",
        device=44,
        inode=4,
        owner_uid=1000,
        mode=0o700,
    )
    data: dict[str, Any] = {
        "manager_control_group": root,
        "user_service_control_group": root,
        "user_manager_init_scope_control_group": f"{root}/init.scope",
        "user_service_unit_name": "user@1000.service",
        "user_service_main_pid": 1234,
        "main_pid_start_time": 98765,
        "proc_main_pid_cgroup": f"{root}/init.scope",
        "observer_cgroup_namespace": {"device": 4, "inode": INITIAL_CGROUP_NAMESPACE_INODE},
        "observer_mount_namespace": {"device": 4, "inode": 4026531840},
        "manager_control_group_root_identity": identity,
        "cgroup2_mount_id": 72,
        "cgroup2_mount_point": "/sys/fs/cgroup",
        "mount_id_set_sha256": "1" * 64,
        "mount_count": 10,
        "mountinfo_attempts": 1,
        "observed_at": "2026-11-12T10:00:00Z",
    }
    data.update(updates)
    return ManagerAnchorSnapshot.model_validate(data)


def test_retained_identity_ignores_audit_fields_and_detects_stable_fact_changes() -> None:
    base = _retained_snapshot()
    assert same_retained_manager_identity(base, base)
    audit_only = _retained_snapshot(
        mount_id_set_sha256="2" * 64,
        mount_count=11,
        mountinfo_attempts=3,
        observed_at="2026-11-12T11:00:00Z",
    )
    assert same_retained_manager_identity(base, audit_only)
    for update in (
        {"cgroup2_mount_id": 73},
        {"observer_mount_namespace": {"device": 4, "inode": 4026531841}},
        {"observer_cgroup_namespace": {"device": 5, "inode": INITIAL_CGROUP_NAMESPACE_INODE}},
        {"main_pid_start_time": 98766},
        {"user_service_main_pid": 1235},
        {"cgroup2_mount_point": "/sys/fs/cgroup2"},
    ):
        assert not same_retained_manager_identity(base, _retained_snapshot(**update)), update


def test_retained_identity_requires_exact_snapshot_instances() -> None:
    class Derived(ManagerAnchorSnapshot):
        pass

    base = _retained_snapshot()
    assert not same_retained_manager_identity(base, base.model_dump())
    assert not same_retained_manager_identity(None, base)
    assert not same_retained_manager_identity(base, Derived.model_validate(base.model_dump()))


def test_snapshot_rejects_a_non_initial_harness_cgroup_namespace_and_path_skew() -> None:
    with pytest.raises(ValueError, match="initial cgroup namespace"):
        _retained_snapshot(observer_cgroup_namespace={"device": 4, "inode": 4026531837})
    with pytest.raises(ValueError, match="equation"):
        _retained_snapshot(user_manager_init_scope_control_group="/user.slice/other/init.scope")


@pytest.mark.asyncio
async def test_revalidation_compares_retained_identity_but_not_the_mount_set(
    tmp_path: Path,
) -> None:
    setup = _setup(tmp_path)
    root = setup[0].cgroup_root.path

    def write_both(**kwargs: Any) -> None:
        variant = _mountinfo(root, **kwargs)
        _write_mountinfo(setup, manager=variant, harness=variant)

    async with _context(setup) as pinned:
        write_both(extra_ids=(40, 41, 42, 43))
        current = await pinned.revalidate()
        assert current.mount_count == 6
        assert current.mount_id_set_sha256 != pinned.before.mount_id_set_sha256
        assert same_retained_manager_identity(current, pinned.before)

    setup = _setup(tmp_path / "changed")
    with pytest.raises(ManagerContextUnavailableError, match="identity changed"):
        async with _context(setup):
            variant = _mountinfo(setup[0].cgroup_root.path, extra_ids=(40, 41), cgroup2_mount_id=37)
            _write_mountinfo(setup, manager=variant, harness=variant)


@pytest.mark.asyncio
async def test_a_busy_manager_changing_scheduler_state_is_not_an_identity_change(
    tmp_path: Path,
) -> None:
    setup = _setup(tmp_path)
    stat_path = setup[4] / "stat"
    reads = {"count": 0}
    root = setup[0].cgroup_root.path
    mountinfo = _mountinfo(root, extra_ids=(40, 41))

    def read(path: str, max_bytes: int) -> bytes:
        if path.endswith("/stat"):
            reads["count"] += 1
            state = "R" if reads["count"] % 2 else "D"
            stat_path.write_bytes(_stat_bytes(os.getpid(), state=state))
        if path.endswith("/mountinfo"):
            return mountinfo
        return Path(path).read_bytes()

    setup[7]["_proc_reader"] = read
    async with _context(setup) as pinned:
        await pinned.revalidate()
    assert reads["count"] >= 4
