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
    ManagerContextUnavailableError,
    _open_pidfd,
    _open_pinned_systemctl,
    _parse_proc_cgroup,
    _parse_proc_stat,
    _parse_property_output,
    _recheck_pidfd,
    _run_systemctl_query,
    pinned_manager_anchor,
    prelaunch_manager_root,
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


class _QuerySource:
    def __init__(
        self,
        capsule: RecoveryCapsule,
        manager_root: str,
        pid: int,
        *,
        user_payload: bytes | None = None,
        service_payload: bytes | None = None,
    ) -> None:
        self.capsule = capsule
        self.manager_root = manager_root
        self.pid = pid
        self.user_payload = user_payload
        self.service_payload = service_payload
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
            if self.mutate is not None:
                value = self.mutate("user", len(self.calls), self.manager_root)
                if value is not None:
                    return value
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
    namespace_opener: Any = None,
    pidfd_opener: Any = None,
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

    source = _QuerySource(
        capsule,
        manager_root,
        pid,
        user_payload=user_payload,
        service_payload=service_payload,
    )

    def read_proc(path: str, max_bytes: int) -> bytes:
        data = Path(path).read_bytes()
        assert len(data) <= max_bytes
        return data

    def open_namespace(process_pid: int | None, name: str) -> int:
        assert process_pid in (None, pid)
        return os.open(f"/proc/self/ns/{name}", os.O_RDONLY | os.O_CLOEXEC)

    def open_live_pidfd(_: int) -> int:
        return os.eventfd(0, os.EFD_CLOEXEC | os.EFD_NONBLOCK)

    options: dict[str, Any] = {
        "_query_runner": source,
        "_proc_reader": proc_reader or read_proc,
        "_namespace_opener": namespace_opener or open_namespace,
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
        assert pinned.before.manager_cgroup_namespace == pinned.before.observer_cgroup_namespace
        assert pinned.before.manager_mount_namespace == pinned.before.observer_mount_namespace
        assert pinned.held_descriptor_count >= 8
        for fd in pinned._held_fds:
            os.fstat(fd)
        current = await pinned.revalidate()
        assert current.main_pid_start_time == pinned.before.main_pid_start_time
    assert anchor is not None and anchor.after is not None
    assert len(source.calls) == 8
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
    with pytest.raises(ManagerContextUnavailableError, match="do not match intent"):
        async with _context(setup):
            pytest.fail("mismatched manager root reached the context body")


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
async def test_namespace_mismatch_and_replacement_are_unresolved(tmp_path: Path) -> None:
    calls = 0

    def mismatched(_: int | None, name: str) -> int:
        nonlocal calls
        calls += 1
        fd = os.open(f"/proc/self/ns/{name}", os.O_RDONLY | os.O_CLOEXEC)
        if calls == 2:
            os.close(fd)
            return os.eventfd(0, os.EFD_CLOEXEC | os.EFD_NONBLOCK)
        return fd

    setup = _setup(tmp_path, namespace_opener=mismatched)
    with pytest.raises(ManagerContextUnavailableError, match="namespaces do not match"):
        async with _context(setup):
            pytest.fail("mismatched namespaces reached the context body")

    calls = 0

    def replacing(_: int | None, name: str) -> int:
        nonlocal calls
        calls += 1
        if calls <= 8:
            return os.open(f"/proc/self/ns/{name}", os.O_RDONLY | os.O_CLOEXEC)
        return os.eventfd(0, os.EFD_CLOEXEC | os.EFD_NONBLOCK)

    setup = _setup(tmp_path / "replacement", namespace_opener=replacing)
    with pytest.raises(ManagerContextUnavailableError, match="namespace path changed"):
        async with _context(setup):
            pass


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
        if changed_endpoint == "user" and kind == "user" and call >= 5:
            return f"ControlGroup={root}/changed\n".encode("ascii")
        if changed_endpoint == "service" and kind == "service" and call >= 6:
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
        if kind == "service" and call == 6:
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
