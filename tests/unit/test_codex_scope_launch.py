"""Profile lock and systemd user scope launcher (docs/CODEX_SCOPE_LAUNCH.md).

Pure tests use fake `systemctl` and `systemd-run` scripts supplied through explicit settings.
Tests marked `requires_user_manager` create real transient scopes in the user manager (with the
fake app-server or a small helper, never the real codex) and skip when none is reachable.
"""

from __future__ import annotations

import asyncio
import fcntl
import json
import os
import signal
import stat
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from scope_support import (
    new_profile_id,
    profile_units_cleanup,
    requires_user_manager,
    stop_units,
    unit_loaded,
)

from agent_harness.providers.codex import launch as launch_module
from agent_harness.providers.codex.client import (
    AppServerClient,
    AppServerError,
    ClientLimits,
    LaunchBoundaryError,
    LaunchError,
    LaunchSpec,
    OutgoingVerdict,
    TerminationReport,
)
from agent_harness.providers.codex.launch import (
    LOCK_NAME,
    LaunchBoundaryUnavailableError,
    LeftoverUnitError,
    ProfileBusy,
    ProfileLock,
    ProfileLockPathError,
    ScopeLaunch,
    ScopeSettings,
    acquire_profile,
    build_scope_argv,
    list_profile_units,
    scope_cgroup_empty,
    spawn_scoped,
    split_unit_name,
    stop_unit_and_prove_empty,
    try_lock_profile,
    unit_name,
)
from agent_harness.providers.codex.profile_home import (
    CodexProfileHomePathError,
    build_child_environment,
    prepare_profile_home,
)

FAKE_SERVER = Path(__file__).resolve().parents[1] / "codex_fake_app_server.py"
RUNNER = Path(__file__).resolve().parents[1] / "scope_runner_process.py"
FAST = ClientLimits(
    default_call_timeout=5.0,
    handshake_timeout=5.0,
    close_grace=0.3,
    term_wait=0.5,
    kill_wait=3.0,
    exit_drain=0.1,
)
RUNTIME_DIR = Path(f"/run/user/{os.getuid()}")


@pytest.fixture
def profile() -> Iterator[str]:
    yield from profile_units_cleanup()


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "profiles"
    path.mkdir()
    return path


def alive(pid: int) -> bool:
    try:
        stat_text = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return False
    return stat_text[stat_text.rfind(")") + 2] != "Z"


async def wait_gone(pid: int, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while alive(pid) and time.monotonic() < deadline:
        await asyncio.sleep(0.02)
    return not alive(pid)


def wait_for(path: Path, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while not path.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    return path.exists()


# ---- fake systemctl / systemd-run (no user manager needed) ---------------------------------

_FAKE_SYSTEMCTL = """#!{python}
import fcntl, fnmatch, json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
state_path = os.path.join(here, "state.json")
state = json.load(open(state_path))
args = sys.argv[1:]
assert args[0] == "--user", args
args = args[1:]
busy = False
try:
    fd = os.open(state["lock"], os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        busy = True
    os.close(fd)
except OSError:
    busy = None
with open(os.path.join(here, "calls.log"), "a") as log:
    env = sorted(k for k in os.environ if k != "LC_CTYPE")
    log.write(json.dumps({{"args": args, "lock_busy": busy, "env": env}}) + "\\n")
if args[0] == "list-units":
    for unit in state["units"]:
        if fnmatch.fnmatch(unit, args[-1]):
            print(unit, "loaded", "active", "running", "desc")
elif args[0] == "show":
    unit = args[1]
    cgroup = state["cgroups"].get(unit)
    shows = sum(1 for _ in open(os.path.join(here, "calls.log")) if '"show"' in _)
    if cgroup is None or (state.get("first_show_not_found") and shows <= 1):
        print("LoadState=not-found\\nActiveState=inactive\\nControlGroup=")
    else:
        print("LoadState=loaded\\nActiveState=active\\nControlGroup=" + cgroup)
elif args[0] in ("stop", "kill"):
    unit = args[-1]
    if state["effective"] and unit in state["cgroups"]:
        rel = state["cgroups"][unit].lstrip("/")
        open(os.path.join(state["cgroup_root"], rel, "cgroup.events"), "w").write("populated 0\\n")
"""


class FakeSystemctl:
    def __init__(self, directory: Path, lock_path: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self.dir = directory
        self.script = directory / "systemctl"
        self.script.write_text(_FAKE_SYSTEMCTL.format(python=sys.executable))
        self.script.chmod(0o755)
        self.cgroup_root = directory / "cgroup"
        self.cgroup_root.mkdir()
        self.state: dict[str, Any] = {
            "units": [],
            "cgroups": {},
            "effective": True,
            "lock": str(lock_path),
            "cgroup_root": str(self.cgroup_root),
        }
        self.save()

    def add_unit(self, unit: str, *, populated: bool, listed: bool = True) -> None:
        path = f"/fake/{unit}"
        events = self.cgroup_root / path.lstrip("/") / "cgroup.events"
        events.parent.mkdir(parents=True)
        events.write_text(f"populated {int(populated)}\nfrozen 0\n")
        self.state["cgroups"][unit] = path
        if listed:
            self.state["units"].append(unit)
        self.save()

    def save(self) -> None:
        (self.dir / "state.json").write_text(json.dumps(self.state))

    def calls(self) -> list[dict[str, Any]]:
        log = self.dir / "calls.log"
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text().splitlines()]

    def settings(self, **over: Any) -> ScopeSettings:
        return ScopeSettings(
            systemctl=self.script,
            cgroup_root=self.cgroup_root,
            runtime_dir=RUNTIME_DIR,
            poll_interval=0.01,
            kill_wait=0.3,
            **over,
        )


def write_script(path: Path, body: str) -> Path:
    # The fakes are Python scripts: the interpreter itself adds LC_CTYPE (PEP 538) when LANG is
    # unset, so recorded environments exclude it.
    path.write_text(f"#!{sys.executable}\n{body}")
    path.chmod(0o755)
    return path


# ---- unit names -----------------------------------------------------------------------------


def test_unit_name_shape_and_normalization() -> None:
    assert unit_name("p1", "attempt-1") == "agent-harness-p1-attempt_1"
    assert unit_name("home-a", "q7") == "agent-harness-home-a-q7"
    for bad_profile, bad_launch in (("P1", "a"), ("p1", "A"), ("../x", "a"), ("p1", ""), ("", "a")):
        with pytest.raises(ValueError):
            unit_name(bad_profile, bad_launch)


def test_split_unit_name_uses_the_last_hyphen() -> None:
    assert split_unit_name("agent-harness-home-a-q7.scope") == ("home-a", "q7")
    assert split_unit_name("agent-harness-p1-attempt_1") == ("p1", "attempt_1")
    for other in ("other-p1-a.scope", "agent-harness-.scope", "agent-harness-p1.scope"):
        assert split_unit_name(other) is None


def test_scope_settings_validation() -> None:
    with pytest.raises(ValueError):
        ScopeSettings(systemctl=Path("systemctl"))
    with pytest.raises(ValueError):
        ScopeSettings(runtime_dir=Path("/run/../etc"))
    with pytest.raises(ValueError):
        ScopeSettings(join_timeout=0)
    with pytest.raises(ValueError):
        ScopeSettings(launcher_path="")


# ---- profile lock (kernel flock, no systemd) -----------------------------------------------


def test_lock_file_is_next_to_codex_home_with_mode_0600(root: Path) -> None:
    lock = try_lock_profile(root, "p1")
    assert lock is not None
    try:
        assert lock.path == root / "p1" / LOCK_NAME
        assert not str(lock.path).startswith(str(root / "p1" / "codex") + os.sep)
        info = os.stat(lock.path)
        assert stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
    finally:
        lock.release()


def test_busy_lock_returns_none_and_release_frees_it(root: Path) -> None:
    first = try_lock_profile(root, "p1")
    assert first is not None
    assert try_lock_profile(root, "p1") is None
    other = try_lock_profile(root, "p2")  # profiles lock independently
    assert other is not None
    other.release()
    first.release()
    first.release()  # idempotent
    assert not first.held
    with pytest.raises(ValueError):
        first.fd
    again = try_lock_profile(root, "p1")
    assert again is not None
    again.release()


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
        os.fstat(reused_fd)  # release must not close the unrelated replacement descriptor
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


def test_lock_repairs_a_loose_mode(root: Path) -> None:
    prepare_profile_home(root, "p1")
    (root / "p1" / LOCK_NAME).touch(mode=0o666)
    os.chmod(root / "p1" / LOCK_NAME, 0o666)
    lock = try_lock_profile(root, "p1")
    assert lock is not None
    assert stat.S_IMODE(os.stat(lock.path).st_mode) == 0o600
    lock.release()


def test_lock_refuses_a_symlinked_lock_file_and_profile_dir(root: Path, tmp_path: Path) -> None:
    prepare_profile_home(root, "p1")
    target = tmp_path / "elsewhere"
    target.write_text("x")
    (root / "p1" / LOCK_NAME).symlink_to(target)
    with pytest.raises(ProfileLockPathError):
        try_lock_profile(root, "p1")
    assert target.read_text() == "x"
    assert isinstance(ProfileLockPathError("x"), CodexProfileHomePathError)
    (root / "p3").symlink_to(tmp_path)
    with pytest.raises(CodexProfileHomePathError):
        try_lock_profile(root, "p3")
    assert not (tmp_path / LOCK_NAME).exists()


def test_lock_refuses_invalid_profile_id(root: Path) -> None:
    with pytest.raises(Exception):  # noqa: B017 - CodexProfileHomeInvalidInput
        try_lock_profile(root, "../escape")


# ---- runtime directory and launcher environment -------------------------------------------


def test_runtime_dir_must_exist_and_be_an_owned_directory(tmp_path: Path) -> None:
    for bad in (tmp_path / "missing", tmp_path / "file"):
        if bad.name == "file":
            bad.write_text("x")
        with pytest.raises(LaunchBoundaryUnavailableError) as info:
            ScopeSettings(runtime_dir=bad).resolved_runtime_dir()
        assert info.value.code == "LAUNCH_BOUNDARY_UNAVAILABLE"
    good = ScopeSettings(runtime_dir=tmp_path)
    assert good.launcher_environment() == {
        "PATH": "/usr/bin:/bin",
        "XDG_RUNTIME_DIR": str(tmp_path),
    }


def test_launcher_environment_ignores_the_process_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/nonexistent")
    monkeypatch.setenv("PATH", "/poisoned")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/poisoned")
    env = ScopeSettings(runtime_dir=tmp_path).launcher_environment()
    assert env == {"PATH": "/usr/bin:/bin", "XDG_RUNTIME_DIR": str(tmp_path)}


def test_build_scope_argv_is_exact(root: Path) -> None:
    lock = try_lock_profile(root, "p1")
    assert lock is not None
    with lock:
        scope = ScopeLaunch(ScopeSettings(), lock, "attempt-9")
        assert scope.unit == "agent-harness-p1-attempt_9"
        assert scope.unit_full == "agent-harness-p1-attempt_9.scope"
        argv = build_scope_argv(scope, ("/opt/codex", "app-server", "--x"), {"B": "2", "A": "1"})
        assert argv == (
            "/usr/bin/systemd-run",
            "--user",
            "--scope",
            "--quiet",
            "--collect",
            "--unit=agent-harness-p1-attempt_9",
            "--",
            "/usr/bin/env",
            "-i",
            "A=1",
            "B=2",
            "/opt/codex",
            "app-server",
            "--x",
        )
    with pytest.raises(ValueError):
        ScopeLaunch(ScopeSettings(), lock, "a")  # released lock


# ---- scope creation failures (fake systemd-run, no user manager needed) --------------------


async def test_systemd_run_receives_only_path_and_runtime_dir(root: Path, tmp_path: Path) -> None:
    record = tmp_path / "record.json"
    fake = write_script(
        tmp_path / "fake-systemd-run",
        "import json, os, sys, time\n"
        "env = {k: v for k, v in os.environ.items() if k != 'LC_CTYPE'}\n"
        "seen = {'env': env, 'argv': sys.argv[1:], 'cwd': os.getcwd(), 'pid': os.getpid(),\n"
        "        'fds': sorted(os.listdir('/proc/self/fd'))}\n"
        f"open({str(record)!r}, 'w').write(json.dumps(seen))\n"
        "time.sleep(30)\n",
    )
    systemctl = FakeSystemctl(tmp_path / "fs", root / "p1" / LOCK_NAME)
    settings = systemctl.settings(systemd_run=fake, join_timeout=0.6)
    lock = try_lock_profile(root, "p1")
    assert lock is not None
    lock_fd = lock.fd
    with lock:
        scope = ScopeLaunch(settings, lock, "a1")
        with pytest.raises(LaunchBoundaryUnavailableError) as info:
            await spawn_scoped(scope, ("/opt/codex", "app-server"), {"K": "v"}, str(tmp_path))
    assert info.value.contained is True  # fake systemctl: the unit does not exist
    seen = json.loads(record.read_text())
    assert seen["env"] == {"PATH": "/usr/bin:/bin", "XDG_RUNTIME_DIR": str(RUNTIME_DIR)}
    assert seen["argv"][:6] == [
        "--user",
        "--scope",
        "--quiet",
        "--collect",
        "--unit=agent-harness-p1-a1",
        "--",
    ]
    assert seen["argv"][6:] == ["/usr/bin/env", "-i", "K=v", "/opt/codex", "app-server"]
    assert seen["cwd"] == str(tmp_path)
    assert str(lock_fd) in seen["fds"]  # the locked descriptor is inherited
    assert not alive(seen["pid"])  # the launcher was killed and reaped


async def test_systemd_run_exiting_before_exec_is_a_boundary_error(
    root: Path, tmp_path: Path
) -> None:
    fake = write_script(tmp_path / "fake-systemd-run", "import sys\nsys.exit(1)\n")
    systemctl = FakeSystemctl(tmp_path / "fs", root / "p1" / LOCK_NAME)
    settings = systemctl.settings(systemd_run=fake)
    lock = try_lock_profile(root, "p1")
    assert lock is not None
    with lock:
        scope = ScopeLaunch(settings, lock, "a1")
        started = time.monotonic()
        with pytest.raises(LaunchBoundaryUnavailableError) as info:
            await spawn_scoped(scope, ("/bin/true",), {}, str(tmp_path))
        assert time.monotonic() - started < 3.0  # not the join timeout
        assert info.value.code == "LAUNCH_BOUNDARY_UNAVAILABLE"
        assert info.value.contained is True


async def test_client_reports_a_missing_boundary_distinctly(root: Path, tmp_path: Path) -> None:
    fake = write_script(tmp_path / "fake-systemd-run", "import sys\nsys.exit(1)\n")
    systemctl = FakeSystemctl(tmp_path / "fs", root / "p1" / LOCK_NAME)
    lock = try_lock_profile(root, "p1")
    assert lock is not None
    with lock:
        scope = ScopeLaunch(systemctl.settings(systemd_run=fake), lock, "a1")
        spec = LaunchSpec(
            argv=(sys.executable, "-I", str(FAKE_SERVER)), env={}, cwd=str(tmp_path), scope=scope
        )
        client = AppServerClient(
            spec, check_outgoing=lambda m, p: OutgoingVerdict(True), limits=FAST
        )
        with pytest.raises(LaunchBoundaryError) as info:
            await client.start()
    error = info.value
    assert isinstance(error, AppServerError) and isinstance(error, LaunchBoundaryUnavailableError)
    assert not isinstance(error, LaunchError)  # never a provider/launch failure
    assert error.code == "LAUNCH_BOUNDARY_UNAVAILABLE"
    assert client.failure is error
    assert isinstance(client.termination, TerminationReport)
    assert client.termination.group_gone is True
    assert client.termination.scope_unit == "agent-harness-p1-a1.scope"


async def test_invalid_runtime_dir_refuses_before_spawning(root: Path, tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    fake = write_script(tmp_path / "fake-systemd-run", f"open({str(marker)!r}, 'w').write('x')\n")
    lock = try_lock_profile(root, "p1")
    assert lock is not None
    with lock:
        settings = ScopeSettings(systemd_run=fake, runtime_dir=tmp_path / "missing")
        with pytest.raises(LaunchBoundaryUnavailableError):
            await spawn_scoped(ScopeLaunch(settings, lock, "a1"), ("/bin/true",), {}, str(tmp_path))
        with pytest.raises(LaunchBoundaryUnavailableError):
            await acquire_profile(settings, root, "p4")
    assert not marker.exists()
    again = try_lock_profile(root, "p4")  # the failed acquisition released its lock
    assert again is not None
    again.release()


async def test_missing_env_binary_is_a_boundary_error(root: Path, tmp_path: Path) -> None:
    lock = try_lock_profile(root, "p1")
    assert lock is not None
    with lock:
        settings = ScopeSettings(env_binary=tmp_path / "no-env", runtime_dir=RUNTIME_DIR)
        with pytest.raises(LaunchBoundaryUnavailableError, match="no-env"):
            await spawn_scoped(ScopeLaunch(settings, lock, "a1"), ("/bin/true",), {}, str(tmp_path))


async def test_missing_systemd_run_binary_is_a_boundary_error(root: Path, tmp_path: Path) -> None:
    lock = try_lock_profile(root, "p1")
    assert lock is not None
    with lock:
        settings = ScopeSettings(systemd_run=tmp_path / "absent", runtime_dir=RUNTIME_DIR)
        with pytest.raises(LaunchBoundaryUnavailableError):
            await spawn_scoped(ScopeLaunch(settings, lock, "a1"), ("/bin/true",), {}, str(tmp_path))


# ---- acquisition order and leftover units (fake systemctl) ---------------------------------


async def test_leftover_units_are_stopped_only_after_the_lock_is_held(
    root: Path, tmp_path: Path
) -> None:
    prepare_profile_home(root, "p1")
    systemctl = FakeSystemctl(tmp_path / "fs", root / "p1" / LOCK_NAME)
    systemctl.add_unit("agent-harness-p1-old1.scope", populated=True)
    # A unit of the different profile "p1-b" matches the glob but must be left alone.
    systemctl.add_unit("agent-harness-p1-b-x9.scope", populated=True)
    result = await acquire_profile(systemctl.settings(), root, "p1")
    assert isinstance(result, ProfileLock)
    result.release()
    calls = systemctl.calls()
    assert [c["args"][0] for c in calls if c["args"][0] != "show"] == ["list-units", "stop"]
    stops = [c for c in calls if c["args"][0] == "stop"]
    assert [c["args"][-1] for c in stops] == ["agent-harness-p1-old1.scope"]
    # list and stop ran while the profile lock was held (the fake could not take it).
    assert all(c["lock_busy"] is True for c in calls)
    assert all(c["env"] == ["PATH", "XDG_RUNTIME_DIR"] for c in calls)


async def test_unprovable_leftover_unit_refuses_and_releases_the_lock(
    root: Path, tmp_path: Path
) -> None:
    prepare_profile_home(root, "p1")
    systemctl = FakeSystemctl(tmp_path / "fs", root / "p1" / LOCK_NAME)
    systemctl.state["effective"] = False  # stop and kill do not empty the cgroup
    systemctl.save()
    systemctl.add_unit("agent-harness-p1-stuck.scope", populated=True)
    with pytest.raises(LeftoverUnitError) as info:
        await acquire_profile(systemctl.settings(), root, "p1")
    assert info.value.units == ("agent-harness-p1-stuck.scope",)
    assert [c["args"][0] for c in systemctl.calls()].count("kill") == 1  # escalated to SIGKILL
    again = try_lock_profile(root, "p1")
    assert again is not None  # the lock was released
    again.release()


async def test_unreadable_cgroup_is_not_proof_of_empty(root: Path, tmp_path: Path) -> None:
    prepare_profile_home(root, "p1")
    systemctl = FakeSystemctl(tmp_path / "fs", root / "p1" / LOCK_NAME)
    systemctl.add_unit("agent-harness-p1-u1.scope", populated=False)
    settings = systemctl.settings()
    assert await scope_cgroup_empty(settings, "agent-harness-p1-u1.scope") is True
    events_path = systemctl.cgroup_root / "fake" / "agent-harness-p1-u1.scope" / "cgroup.events"
    events_path.write_text("populated 1\n")
    assert await scope_cgroup_empty(settings, "agent-harness-p1-u1.scope") is False
    events = systemctl.cgroup_root / "fake" / "agent-harness-p1-u1.scope" / "cgroup.events"
    events.write_text("frozen 0\n")  # the populated key is missing: no proof
    assert await scope_cgroup_empty(settings, "agent-harness-p1-u1.scope") is False
    events.unlink()
    events.mkdir()  # reading a directory fails with an OSError other than ENOENT
    assert await scope_cgroup_empty(settings, "agent-harness-p1-u1.scope") is False
    assert await stop_unit_and_prove_empty(settings, "agent-harness-p1-u1.scope") is False


async def test_busy_profile_names_the_holder_and_touches_no_unit(
    root: Path, tmp_path: Path
) -> None:
    holder = try_lock_profile(root, "p1")
    assert holder is not None
    systemctl = FakeSystemctl(tmp_path / "fs", root / "p1" / LOCK_NAME)
    systemctl.add_unit("agent-harness-p1-attempt_3.scope", populated=True)
    with holder:
        result = await acquire_profile(systemctl.settings(), root, "p1")
    assert isinstance(result, ProfileBusy)
    assert result.profile_id == "p1"
    assert result.holder.units == ("agent-harness-p1-attempt_3.scope",)
    assert os.getpid() in result.holder.pids  # /proc/locks names this process
    assert not [c for c in systemctl.calls() if c["args"][0] in ("stop", "kill")]
    assert await list_profile_units(systemctl.settings(), "p1") == (
        "agent-harness-p1-attempt_3.scope",
    )


# ---- real systemd user scopes --------------------------------------------------------------


@requires_user_manager
async def test_scoped_child_sees_exactly_the_allowlisted_environment(
    profile: str, root: Path, tmp_path: Path
) -> None:
    layout = prepare_profile_home(root, profile)
    env = dict(build_child_environment(layout, path="/usr/bin:/bin"))
    result = await acquire_profile(ScopeSettings(), root, profile)
    assert isinstance(result, ProfileLock)
    with result:
        scope = ScopeLaunch(ScopeSettings(), result, "env1")
        process = await spawn_scoped(scope, ("/usr/bin/env",), env, str(tmp_path))
        out, _ = await process.communicate()
        assert process.returncode == 0
    seen = dict(line.split("=", 1) for line in out.decode().splitlines())
    assert seen == env  # no XDG_RUNTIME_DIR, no INVOCATION_ID, nothing from systemd-run
    assert set(seen) == set(env)


@requires_user_manager
async def test_scoped_child_holds_the_lock_descriptor(
    profile: str, root: Path, tmp_path: Path
) -> None:
    result = await acquire_profile(ScopeSettings(), root, profile)
    assert isinstance(result, ProfileLock)
    lock_path = result.path
    fd = result.fd
    helper = (
        "import os, sys, time\n"
        "fd = int(sys.argv[1])\n"
        "print(os.fstat(fd).st_ino, os.readlink(f'/proc/self/fd/{fd}'), flush=True)\n"
        "time.sleep(60)\n"
    )
    scope = ScopeLaunch(ScopeSettings(), result, "fd1")
    process = await spawn_scoped(
        scope, (sys.executable, "-I", "-c", helper, str(fd)), {}, str(tmp_path)
    )
    assert process.stdout is not None
    inode, link = (await asyncio.wait_for(process.stdout.readline(), 10)).decode().split(" ", 1)
    assert int(inode) == os.stat(lock_path).st_ino
    assert link.strip() == str(lock_path)
    result.release()  # the runner lets go (or dies): the scoped child still holds the lock
    assert try_lock_profile(root, profile) is None
    busy = await acquire_profile(ScopeSettings(), root, profile)
    assert isinstance(busy, ProfileBusy)
    assert busy.holder.units == (scope.unit_full,)
    assert await stop_unit_and_prove_empty(ScopeSettings(), scope.unit_full) is True
    assert await wait_gone(process.pid)
    reacquired = try_lock_profile(root, profile)
    assert reacquired is not None
    reacquired.release()


async def scoped_client(
    root: Path, profile: str, launch_id: str, lock: ProfileLock, tmp_path: Path, **over: Any
) -> AppServerClient:
    spec = LaunchSpec(
        argv=(sys.executable, "-I", str(FAKE_SERVER), "app-server"),
        env=over.pop("env", {}),
        cwd=str(tmp_path),
        scope=ScopeLaunch(over.pop("settings", ScopeSettings()), lock, launch_id),
    )
    return AppServerClient(
        spec, check_outgoing=lambda m, p: OutgoingVerdict(True), limits=FAST, **over
    )


@requires_user_manager
async def test_client_scoped_lifecycle_reports_scope_cgroup_empty(
    profile: str, root: Path, tmp_path: Path
) -> None:
    result = await acquire_profile(ScopeSettings(), root, profile)
    assert isinstance(result, ProfileLock)
    client = await scoped_client(root, profile, "life1", result, tmp_path)
    await client.start()
    scope_unit = f"agent-harness-{profile}-life1.scope"
    assert unit_loaded(scope_unit)
    assert client.pid is not None
    cgroup = Path(f"/proc/{client.pid}/cgroup").read_text()
    assert cgroup.strip().endswith("/" + scope_unit)
    report = await client.close()
    assert report.group_gone is True  # exactly: the scope cgroup is empty
    assert report.scope_unit == scope_unit
    assert client.termination == report
    assert not unit_loaded(scope_unit)
    assert result.held  # the lock belongs to the caller, released separately
    result.release()


@requires_user_manager
async def test_session_leader_escaping_the_process_group_is_killed_by_the_scope(
    profile: str, root: Path, tmp_path: Path
) -> None:
    result = await acquire_profile(ScopeSettings(), root, profile)
    assert isinstance(result, ProfileLock)
    client = await scoped_client(root, profile, "esc1", result, tmp_path)
    await client.start()
    reply = await client.call(
        "test/spawnGrandchild",
        {"readyFile": str(tmp_path / "ready"), "ignoreTerm": True, "newSession": True},
    )
    escapee = int(reply["grandchild"])
    assert alive(escapee)
    report = await client.close()
    assert report.group_gone is True
    assert await wait_gone(escapee)  # the process-group ladder alone could not reach it
    result.release()


@requires_user_manager
async def test_without_a_scope_an_escapee_survives_the_group_ladder(
    tmp_path: Path,
) -> None:
    spec = LaunchSpec(
        argv=(sys.executable, "-I", str(FAKE_SERVER), "app-server"), env={}, cwd=str(tmp_path)
    )
    client = AppServerClient(spec, check_outgoing=lambda m, p: OutgoingVerdict(True), limits=FAST)
    await client.start()
    reply = await client.call(
        "test/spawnGrandchild",
        {"readyFile": str(tmp_path / "ready"), "ignoreTerm": True, "newSession": True},
    )
    escapee = int(reply["grandchild"])
    try:
        report = await client.close()
        assert report.scope_unit is None
        assert alive(escapee)  # documents why the scope is needed
    finally:
        os.kill(escapee, signal.SIGKILL)


@requires_user_manager
async def test_unproven_cgroup_empty_is_reported_as_not_terminated(
    profile: str, root: Path, tmp_path: Path
) -> None:
    result = await acquire_profile(ScopeSettings(), root, profile)
    assert isinstance(result, ProfileLock)
    scope_unit = f"agent-harness-{profile}-prf1.scope"
    fake = FakeSystemctl(tmp_path / "fs", result.path)
    fake.state["effective"] = False
    fake.state["first_show_not_found"] = True  # the pre-launch name check sees no unit
    fake.save()
    fake.add_unit(scope_unit, populated=True, listed=False)
    settings = fake.settings()  # real systemd-run, fake systemctl that never shows empty
    client = await scoped_client(root, profile, "prf1", result, tmp_path, settings=settings)
    await client.start()
    report = await client.close()
    assert report.group_gone is False
    assert report.scope_unit == scope_unit
    result.release()


@requires_user_manager
async def test_leftover_real_unit_is_stopped_and_another_profile_is_untouched(
    profile: str, root: Path, tmp_path: Path
) -> None:
    other = f"{profile}-b"
    settings = ScopeSettings()
    env = {"PATH": "/usr/bin:/bin", "XDG_RUNTIME_DIR": str(RUNTIME_DIR)}
    leftover = f"agent-harness-{profile}-old1"
    foreign = f"agent-harness-{other}-x1"
    procs = []
    for unit in (leftover, foreign):
        procs.append(
            subprocess.Popen(
                ["/usr/bin/systemd-run", "--user", "--scope", "--quiet", "--collect"]
                + [f"--unit={unit}", "--", "/usr/bin/sleep", "120"],
                env=env,
                start_new_session=True,
            )
        )
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not (
            unit_loaded(leftover + ".scope") and unit_loaded(foreign + ".scope")
        ):
            time.sleep(0.05)
        result = await acquire_profile(settings, root, profile)
        assert isinstance(result, ProfileLock)
        result.release()
        assert not unit_loaded(leftover + ".scope")
        assert unit_loaded(foreign + ".scope")  # unit of profile "<p>-b" is not this profile's
        assert procs[0].wait(timeout=10) != 0  # terminated by the stop
        assert procs[1].poll() is None
    finally:
        stop_units(profile)
        stop_units(other)
        for proc in procs:
            proc.kill()
            proc.wait()


@requires_user_manager
async def test_crashed_runner_keeps_the_profile_busy_until_the_scope_is_stopped(
    profile: str, root: Path, tmp_path: Path
) -> None:
    ready = tmp_path / "ready.json"
    runner = subprocess.Popen(
        [sys.executable, str(RUNNER), str(root), profile, "crash1", str(FAKE_SERVER), str(ready)],
        start_new_session=True,
    )
    try:
        assert wait_for(ready), "runner did not start the scoped child"
        info = json.loads(ready.read_text())
        child = int(info["pid"])
        unit = info["unit"]
        assert unit == f"agent-harness-{profile}-crash1.scope"
        assert alive(child)
        busy = await acquire_profile(ScopeSettings(), root, profile)
        assert isinstance(busy, ProfileBusy)
        runner.send_signal(signal.SIGKILL)
        runner.wait(timeout=10)
        # The runner is dead; the scoped child lives on and keeps the inherited lock.
        await asyncio.sleep(0.3)
        assert alive(child)
        busy = await acquire_profile(ScopeSettings(), root, profile)
        assert isinstance(busy, ProfileBusy)
        assert busy.holder.units == (unit,)
        assert unit_loaded(unit)
        # Stopping the scope proves the cgroup empty and frees the lock.
        assert await stop_unit_and_prove_empty(ScopeSettings(), unit) is True
        assert await wait_gone(child)
        result = await acquire_profile(ScopeSettings(), root, profile)
        assert isinstance(result, ProfileLock)
        result.release()
    finally:
        if runner.poll() is None:
            runner.kill()
            runner.wait()
        stop_units(profile)


@requires_user_manager
async def test_child_exit_after_runner_crash_lets_acquisition_and_cleanup_succeed(
    profile: str, root: Path, tmp_path: Path
) -> None:
    result = await acquire_profile(ScopeSettings(), root, profile)
    assert isinstance(result, ProfileLock)
    scope = ScopeLaunch(ScopeSettings(), result, "exit1")
    process = await spawn_scoped(
        scope, (sys.executable, "-I", "-c", "import time; time.sleep(0.5)"), {}, str(tmp_path)
    )
    result.release()  # the runner is gone; only the child holds the lock
    assert try_lock_profile(root, profile) is None
    await asyncio.wait_for(process.wait(), 10)
    deadline = time.monotonic() + 10
    while unit_loaded(scope.unit_full) and time.monotonic() < deadline:
        await asyncio.sleep(0.05)
    again = await acquire_profile(ScopeSettings(), root, profile)
    assert isinstance(again, ProfileLock)
    again.release()


def test_unique_profile_ids_are_valid() -> None:
    first, second = new_profile_id(), new_profile_id()
    assert first != second and uuid.UUID(int=0) != uuid.UUID(int=1)
    assert unit_name(first, "a")


@requires_user_manager
async def test_child_hiding_in_a_sub_cgroup_is_not_reported_empty_and_is_killed(
    profile: str, root: Path, tmp_path: Path
) -> None:
    result = await acquire_profile(ScopeSettings(), root, profile)
    assert isinstance(result, ProfileLock)
    pid_file = tmp_path / "hidden.pid"
    helper = (
        "import os, signal, sys, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "cg = open('/proc/self/cgroup').read().split(':')[2].strip()\n"
        "base = '/sys/fs/cgroup' + cg\n"
        "os.mkdir(base + '/sub')\n"
        "open(base + '/sub/cgroup.procs', 'w').write(str(os.getpid()))\n"
        "open(sys.argv[1], 'w').write(str(os.getpid()))\n"
        "time.sleep(120)\n"
    )
    settings = ScopeSettings(stop_timeout=1.0, kill_wait=5.0)
    scope = ScopeLaunch(settings, result, "hid1")
    process = await spawn_scoped(
        scope, (sys.executable, "-I", "-c", helper, str(pid_file)), {}, str(tmp_path)
    )
    try:
        assert wait_for(pid_file)
        hidden = int(pid_file.read_text())
        assert alive(hidden)
        cgroup = Path(f"/proc/{hidden}/cgroup").read_text()
        assert cgroup.strip().endswith("/sub")  # moved out of the scope's own cgroup
        scope_dir = Path("/sys/fs/cgroup") / cgroup.split(":")[2].strip().removesuffix(
            "/sub"
        ).lstrip("/")
        assert (scope_dir / "cgroup.procs").read_text().strip() == ""  # why procs proves nothing
        # The scope is still populated: not empty while the descendant lives.
        assert await scope_cgroup_empty(settings, scope.unit_full) is False
        # Stop times out on the SIGTERM-ignoring child; the SIGKILL escalation empties the tree.
        assert await stop_unit_and_prove_empty(settings, scope.unit_full) is True
        assert await wait_gone(hidden)
    finally:
        stop_units(profile)
        result.release()
    await process.wait()


@requires_user_manager
async def test_existing_unit_of_the_same_name_is_refused_and_not_stopped(
    profile: str, root: Path, tmp_path: Path
) -> None:
    result = await acquire_profile(ScopeSettings(), root, profile)
    assert isinstance(result, ProfileLock)
    first = ScopeLaunch(ScopeSettings(), result, "dup1")
    process = await spawn_scoped(
        first, (sys.executable, "-I", "-c", "import time; time.sleep(60)"), {}, str(tmp_path)
    )
    try:
        with pytest.raises(LaunchBoundaryUnavailableError, match="already exists"):
            await spawn_scoped(
                ScopeLaunch(ScopeSettings(), result, "dup1"), ("/bin/true",), {}, str(tmp_path)
            )
        assert unit_loaded(first.unit_full) and alive(process.pid)  # not adopted or stopped
    finally:
        stop_units(profile)
        result.release()
    await process.wait()
