"""Per-profile execution lock and systemd user scope launcher for Codex child processes.

Two building blocks (docs/CODEX_SCOPE_LAUNCH.md, decisions D5 and D6 of
docs/M2_INTEGRATION_DESIGN.md):

* a kernel `flock` on `<profiles_root>/<profile_id>/profile.lock`, taken non-blocking and
  passed into the scoped provider process, so the lock outlives a crashed runner;
* a transient `systemd-run --user --scope` unit named `agent-harness-<profile_id>-<launch_id>`
  whose cgroup is the owned process boundary. The recorded fact is "scope cgroup empty".

Nothing here reads `os.environ`: the launcher gets only PATH and XDG_RUNTIME_DIR built from
explicit settings, and the provider process gets exactly the caller's environment pairs.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import fcntl
import os
import re
import signal
import stat
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType
from typing import Any

from agent_harness.providers.codex.profile_home import (
    CodexProfileHomePathError,
    prepare_profile_home,
)

UNIT_PREFIX = "agent-harness-"
LOCK_NAME = "profile.lock"
_LOCK_MODE = 0o600
_SCOPE_SUFFIX = ".scope"
_F_DUPFD_QUERY = getattr(fcntl, "F_DUPFD_QUERY", 1027)
_BULLET = chr(0x25CF)  # systemctl marks failed units with a bullet
_ID = re.compile(r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$")
_LAUNCH_ID = re.compile(r"^[a-z][a-z0-9]*(?:[._][a-z0-9]+)*$")
_ProcessCreatedCallback = Callable[[asyncio.subprocess.Process], None]


class LaunchBoundaryUnavailableError(Exception):
    """The owned process boundary (systemd user scope) could not be created or verified.

    Distinct from a provider failure: live execution must be refused. `contained` is False
    when a started process could not be proven gone.
    """

    code = "LAUNCH_BOUNDARY_UNAVAILABLE"

    def __init__(self, message: str, *, contained: bool = True) -> None:
        super().__init__(message)
        self.contained = contained


class ProfileLockPathError(CodexProfileHomePathError):
    """The lock file or its directories are unsafe (symlink, wrong type, foreign owner)."""


class LeftoverUnitError(Exception):
    """A leftover scope unit of the profile could not be proven empty; the lock was released."""

    code = "LEFTOVER_UNIT_NOT_EMPTY"

    def __init__(self, units: tuple[str, ...]) -> None:
        super().__init__(f"leftover scope units could not be proven empty: {', '.join(units)}")
        self.units = units


@dataclass(frozen=True)
class ScopeSettings:
    """Explicit inputs of the scope launcher. Nothing comes from the environment."""

    systemd_run: Path = Path("/usr/bin/systemd-run")
    systemctl: Path = Path("/usr/bin/systemctl")
    env_binary: Path = Path("/usr/bin/env")
    launcher_path: str = "/usr/bin:/bin"
    runtime_dir: Path | None = None  # default: /run/user/<current uid>
    cgroup_root: Path = Path("/sys/fs/cgroup")
    command_timeout: float = 10.0  # one systemctl query
    stop_timeout: float = 10.0  # `systemctl stop` (SIGTERM and wait)
    kill_wait: float = 5.0  # after SIGKILL of the unit, wait for an empty cgroup
    join_timeout: float = 10.0  # systemd-run must move the process into the scope
    poll_interval: float = 0.02

    def __post_init__(self) -> None:
        for name in ("systemd_run", "systemctl", "env_binary", "cgroup_root"):
            value = getattr(self, name)
            if not isinstance(value, Path) or not value.is_absolute() or ".." in value.parts:
                raise ValueError(f"{name} must be an absolute Path without '..'")
        if self.runtime_dir is not None and (
            not isinstance(self.runtime_dir, Path)
            or not self.runtime_dir.is_absolute()
            or ".." in self.runtime_dir.parts
        ):
            raise ValueError("runtime_dir must be an absolute Path without '..'")
        if (
            not isinstance(self.launcher_path, str)
            or not self.launcher_path
            or "\x00" in self.launcher_path
            or "\n" in self.launcher_path
        ):
            raise ValueError("launcher_path must be a non-empty string")
        for name in (
            "command_timeout",
            "stop_timeout",
            "kill_wait",
            "join_timeout",
            "poll_interval",
        ):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")

    def resolved_runtime_dir(self) -> Path:
        """The validated XDG_RUNTIME_DIR: an existing real directory owned by this uid."""
        directory = self.runtime_dir or Path(f"/run/user/{os.getuid()}")
        try:
            info = os.lstat(directory)
        except OSError:
            raise LaunchBoundaryUnavailableError("XDG_RUNTIME_DIR does not exist") from None
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            raise LaunchBoundaryUnavailableError("XDG_RUNTIME_DIR is not an owned directory")
        return directory

    def launcher_environment(self) -> dict[str, str]:
        """Environment of systemd-run and systemctl: PATH and XDG_RUNTIME_DIR only."""
        return {
            "PATH": self.launcher_path,
            "XDG_RUNTIME_DIR": str(self.resolved_runtime_dir()),
        }


# ---- unit names -----------------------------------------------------------------------------


def _check_id(value: object, what: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value) or len(value) > 64:
        raise ValueError(f"{what} is not a valid opaque id")
    return value


def unit_name(profile_id: str, launch_id: str) -> str:
    """`agent-harness-<profile_id>-<launch_id>`, without the `.scope` suffix.

    Profile ids may contain `-`, so the launch id part is normalized (`-` becomes `_`) to keep
    the name unambiguous: the owner profile of a unit is everything before its last `-`.
    """
    profile = _check_id(profile_id, "profile_id")
    launch = _check_id(launch_id, "launch_id").replace("-", "_")
    name = f"{UNIT_PREFIX}{profile}-{launch}"  # at most 143 characters
    return name


def split_unit_name(unit: str) -> tuple[str, str] | None:
    """Return (profile_id, launch_id) of a Harness scope unit name, or None."""
    if not unit.startswith(UNIT_PREFIX):
        return None
    base = unit[: -len(_SCOPE_SUFFIX)] if unit.endswith(_SCOPE_SUFFIX) else unit
    profile, separator, launch = base[len(UNIT_PREFIX) :].rpartition("-")
    if not separator or not _ID.fullmatch(profile) or not _LAUNCH_ID.fullmatch(launch):
        return None
    return profile, launch


# ---- profile lock ---------------------------------------------------------------------------


def _lock_identity(info: os.stat_result, *, include_links: bool = True) -> tuple[int, ...]:
    identity = (
        info.st_dev,
        info.st_ino,
        info.st_uid,
        stat.S_IFMT(info.st_mode),
        stat.S_IMODE(info.st_mode),
    )
    return (*identity, info.st_nlink) if include_links else identity


def _same_open_file_description(left: int, right: int) -> bool | None:
    try:
        return fcntl.fcntl(left, _F_DUPFD_QUERY, right) == 1
    except OSError as exc:
        if exc.errno in (errno.EINVAL, errno.ENOSYS):
            return None
        return False


def _open_directory_path_nofollow(path: Path) -> int:
    if not path.is_absolute() or ".." in path.parts:
        raise OSError(errno.EINVAL, "unsafe directory path")
    directory_fd = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        for component in path.parts[1:]:
            next_fd = os.open(
                component,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=directory_fd,
            )
            os.close(directory_fd)
            directory_fd = next_fd
        return directory_fd
    except BaseException:
        os.close(directory_fd)
        raise


class _ProfileLockAcquisition:
    """Private witness created only after successful profile flock acquisition."""

    __slots__ = (
        "witness_fd",
        "root_path",
        "root_identity",
        "profile_id",
        "profile_identity",
        "lock_path",
        "lock_identity",
    )

    def __init__(
        self,
        witness_fd: int,
        root_path: Path,
        root_identity: tuple[int, ...],
        profile_id: str,
        profile_identity: tuple[int, ...],
        lock_path: Path,
        lock_identity: tuple[int, ...],
    ) -> None:
        self.witness_fd: int | None = witness_fd
        self.root_path = root_path
        self.root_identity = root_identity
        self.profile_id = profile_id
        self.profile_identity = profile_identity
        self.lock_path = lock_path
        self.lock_identity = lock_identity

    def validate(self, fd: int) -> None:
        witness_fd = self.witness_fd
        if witness_fd is None:
            raise ValueError("profile lock acquisition capability was released")
        self._validate_path_identity()
        self._validate_descriptors(fd, witness_fd)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("profile lock no longer has active exclusive ownership") from exc
        self._validate_path_identity()
        self._validate_descriptors(fd, witness_fd)

    def _validate_descriptors(self, fd: int, witness_fd: int) -> None:
        try:
            fd_identity = _lock_identity(os.fstat(fd))
            witness_identity = _lock_identity(os.fstat(witness_fd))
        except OSError as exc:
            raise ValueError("profile lock descriptor is invalid") from exc
        if (
            fd_identity != self.lock_identity
            or witness_identity != self.lock_identity
            or _same_open_file_description(fd, witness_fd) is not True
        ):
            raise ValueError("profile lock descriptor no longer matches its flock acquisition")

    def _validate_path_identity(self) -> None:
        root_fd: int | None = None
        profile_fd: int | None = None
        lock_fd: int | None = None
        try:
            root_fd = _open_directory_path_nofollow(self.root_path)
            if _lock_identity(os.fstat(root_fd), include_links=False) != self.root_identity:
                raise ValueError("profile root identity changed")
            profile_fd = os.open(
                self.profile_id,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=root_fd,
            )
            if _lock_identity(os.fstat(profile_fd), include_links=False) != self.profile_identity:
                raise ValueError("profile directory identity changed")
            lock_fd = os.open(
                LOCK_NAME,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=profile_fd,
            )
            if _lock_identity(os.fstat(lock_fd)) != self.lock_identity:
                raise ValueError("profile lock path identity changed")
        except ValueError:
            raise
        except OSError as exc:
            raise ValueError("profile lock path is unavailable or changed") from exc
        finally:
            for fd in (lock_fd, profile_fd, root_fd):
                if fd is not None:
                    os.close(fd)

    def close(self) -> None:
        witness_fd, self.witness_fd = self.witness_fd, None
        if witness_fd is not None:
            with contextlib.suppress(OSError):
                os.close(witness_fd)


def _close_if_same_description(fd: int, acquisition: _ProfileLockAcquisition | None) -> bool:
    if acquisition is None:
        with contextlib.suppress(OSError):
            os.close(fd)
        return True
    witness_fd = acquisition.witness_fd
    if witness_fd is None:
        return False
    same_description = _same_open_file_description(fd, witness_fd)
    if same_description is True:
        with contextlib.suppress(OSError):
            os.close(fd)
        return True
    if same_description is False:
        return True
    # Without an OFD query, the descriptor may have been reused for the same inode.
    # Keep the capability and witness live rather than close an ambiguous descriptor.
    return False


class ProfileLock:
    """An exclusively locked `profile.lock` descriptor. Release closes it (idempotent)."""

    def __init__(
        self,
        fd: int,
        profile_id: str,
        path: Path,
        *,
        _acquisition: _ProfileLockAcquisition | None = None,
    ) -> None:
        self._fd: int | None = fd
        self.profile_id = profile_id
        self.path = path
        self._acquisition = _acquisition

    @property
    def held(self) -> bool:
        return self._fd is not None

    @property
    def fd(self) -> int:
        if self._fd is None:
            raise ValueError("profile lock was released")
        return self._fd

    def validate_for_supervisor(self) -> None:
        """Validate this descriptor against its successful flock acquisition and path."""
        acquisition = self._acquisition
        fd = self._fd
        if acquisition is None or fd is None:
            raise ValueError("profile lock has no active acquisition capability")
        if self.profile_id != acquisition.profile_id or self.path != acquisition.lock_path:
            raise ValueError("profile lock identity changed")
        acquisition.validate(fd)

    def duplicate_for_supervisor(self) -> ProfileLockDuplicate:
        """Duplicate the held flock as a capability suitable for parent-owned scope launch."""
        self.validate_for_supervisor()
        acquisition = self._acquisition
        fd = self._fd
        assert acquisition is not None and fd is not None
        duplicate_fd = os.dup(fd)
        witness_fd: int | None = None
        try:
            witness_fd = os.dup(duplicate_fd)
            duplicate_acquisition = _ProfileLockAcquisition(
                witness_fd,
                acquisition.root_path,
                acquisition.root_identity,
                acquisition.profile_id,
                acquisition.profile_identity,
                acquisition.lock_path,
                acquisition.lock_identity,
            )
            duplicate = ProfileLockDuplicate(duplicate_fd, duplicate_acquisition)
            duplicate.revalidate()
            return duplicate
        except BaseException:
            if witness_fd is not None:
                with contextlib.suppress(OSError):
                    os.close(witness_fd)
            with contextlib.suppress(OSError):
                os.close(duplicate_fd)
            raise

    def release(self) -> None:
        fd = self._fd
        acquisition = self._acquisition
        if fd is not None and not _close_if_same_description(fd, acquisition):
            return
        self._fd = None
        self._acquisition = None
        if acquisition is not None:
            acquisition.close()

    def __enter__(self) -> ProfileLock:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.release()


class ProfileLockDuplicate(ProfileLock):
    """A validated duplicate of an acquired profile flock for parent-owned launch."""

    def __init__(self, fd: int, acquisition: _ProfileLockAcquisition) -> None:
        super().__init__(
            fd,
            acquisition.profile_id,
            acquisition.lock_path,
            _acquisition=acquisition,
        )

    @property
    def fd(self) -> int:
        fd = self._fd
        if fd is None:
            raise ValueError("profile lock duplicate was released")
        self.validate_for_supervisor()
        return fd

    def revalidate(self) -> None:
        fd = self._fd
        acquisition = self._acquisition
        if fd is None or acquisition is None:
            raise ValueError("profile lock duplicate was released")
        acquisition.validate(fd)


def try_lock_profile(profiles_root: Path, profile_id: str) -> ProfileLock | None:
    """Take the profile's exclusive lock without blocking; None when it is busy.

    The file sits next to CODEX_HOME (`<root>/<profile_id>/profile.lock`), is opened without
    following symlinks and created with mode 0600.
    """
    layout = prepare_profile_home(profiles_root, profile_id)  # validates root and id
    try:
        root_fd = os.open(profiles_root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        raise ProfileLockPathError("profiles root cannot be opened") from exc
    try:
        root_identity = _lock_identity(os.fstat(root_fd), include_links=False)
        try:
            profile_fd = os.open(
                profile_id, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd
            )
        except OSError as exc:
            raise ProfileLockPathError("profile directory cannot be opened") from exc
        try:
            profile_identity = _lock_identity(os.fstat(profile_fd), include_links=False)
            try:
                fd = os.open(
                    LOCK_NAME,
                    os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC,
                    _LOCK_MODE,
                    dir_fd=profile_fd,
                )
            except OSError as exc:
                raise ProfileLockPathError(f"{LOCK_NAME} cannot be opened") from exc
        finally:
            os.close(profile_fd)
    finally:
        os.close(root_fd)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
            raise ProfileLockPathError(f"{LOCK_NAME} is not an owned regular file")
        if stat.S_IMODE(info.st_mode) != _LOCK_MODE:
            os.fchmod(fd, _LOCK_MODE)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EWOULDBLOCK, errno.EAGAIN):
                os.close(fd)
                return None
            raise
    except BaseException:
        with contextlib.suppress(OSError):
            os.close(fd)
        raise
    witness_fd: int | None = None
    try:
        lock_identity = _lock_identity(os.fstat(fd))
        witness_fd = os.dup(fd)
        acquisition = _ProfileLockAcquisition(
            witness_fd,
            profiles_root,
            root_identity,
            profile_id,
            profile_identity,
            layout.profile_dir / LOCK_NAME,
            lock_identity,
        )
    except BaseException:
        if witness_fd is not None:
            with contextlib.suppress(OSError):
                os.close(witness_fd)
        with contextlib.suppress(OSError):
            os.close(fd)
        raise
    return ProfileLock(
        fd,
        profile_id,
        layout.profile_dir / LOCK_NAME,
        _acquisition=acquisition,
    )


@dataclass(frozen=True)
class ProfileHolder:
    """Best-effort description of who holds a busy profile lock (flock holders cannot be listed)."""

    units: tuple[str, ...] = ()
    pids: tuple[int, ...] = ()


@dataclass(frozen=True)
class ProfileBusy:
    """Typed 'not eligible now' result: another execution holds the profile lock."""

    profile_id: str
    holder: ProfileHolder


# ---- systemctl ------------------------------------------------------------------------------


async def _systemctl(
    settings: ScopeSettings, *args: str, timeout: float | None = None
) -> tuple[int, str]:
    """Run `systemctl --user ...` with the launcher environment; return (exit code, stdout)."""
    env = settings.launcher_environment()
    try:
        process = await asyncio.create_subprocess_exec(
            str(settings.systemctl),
            "--user",
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=env,
        )
    except (OSError, ValueError):
        raise LaunchBoundaryUnavailableError("systemctl could not be started") from None
    try:
        async with asyncio.timeout(timeout if timeout is not None else settings.command_timeout):
            out, _ = await process.communicate()
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        await process.wait()
        raise LaunchBoundaryUnavailableError("systemctl timed out") from None
    except BaseException:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        raise
    return process.returncode if process.returncode is not None else -1, out.decode(
        "utf-8", errors="replace"
    )


@dataclass(frozen=True)
class _UnitState:
    load: str
    active: str
    cgroup: str


async def _unit_state(settings: ScopeSettings, unit: str) -> _UnitState:
    code, out = await _systemctl(
        settings, "show", unit, "-p", "LoadState", "-p", "ActiveState", "-p", "ControlGroup"
    )
    if code != 0:
        raise LaunchBoundaryUnavailableError("systemctl show failed")
    values: dict[str, str] = {}
    for line in out.splitlines():
        key, separator, value = line.partition("=")
        if separator:
            values[key] = value
    if "LoadState" not in values:
        raise LaunchBoundaryUnavailableError("systemctl show returned no LoadState")
    return _UnitState(
        values["LoadState"], values.get("ActiveState", ""), values.get("ControlGroup", "")
    )


def _cgroup_empty(settings: ScopeSettings, state: _UnitState) -> bool:
    """True only when the unit is gone or its cgroup tree is observed empty (fail closed).

    Emptiness comes from `cgroup.events` (`populated 0`), which covers descendant cgroups. A
    scope's `cgroup.procs` lists only processes directly in it, and the delegated subtree lets a
    process create a child cgroup and move into it, so `cgroup.procs` proves nothing.
    """
    if state.load == "not-found":
        return True  # an unloaded scope has no cgroup
    if not state.cgroup:
        return state.active in ("inactive", "failed")
    if not state.cgroup.startswith("/") or ".." in state.cgroup.split("/"):
        return False
    path = settings.cgroup_root / state.cgroup.lstrip("/") / "cgroup.events"
    try:
        content = path.read_text(encoding="ascii", errors="replace")
    except FileNotFoundError:
        return True  # the cgroup directory was removed
    except OSError:
        return False
    for line in content.splitlines():
        key, _, value = line.partition(" ")
        if key == "populated":
            return value.strip() == "0"
    return False  # key missing: no proof


async def scope_cgroup_empty(settings: ScopeSettings, unit: str) -> bool:
    """Observe whether the named scope is gone or its whole cgroup tree has no processes."""
    return _cgroup_empty(settings, await _unit_state(settings, unit))


async def _wait_empty(settings: ScopeSettings, unit: str, timeout: float) -> bool:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        if await scope_cgroup_empty(settings, unit):
            return True
        if loop.time() >= deadline:
            return False
        await asyncio.sleep(settings.poll_interval)


async def stop_unit_and_prove_empty(settings: ScopeSettings, unit: str) -> bool:
    """Stop the scope (SIGTERM, then SIGKILL) and return True only when its cgroup is empty.

    `unit` is the full unit name (with `.scope`). Any failure to observe returns False.
    """
    try:
        state = await _unit_state(settings, unit)
        if state.load != "not-found":
            with contextlib.suppress(LaunchBoundaryUnavailableError):
                await _systemctl(settings, "stop", unit, timeout=settings.stop_timeout)
            # `stop` returns once the job finished; a short settle covers a client timeout.
            if await _wait_empty(settings, unit, settings.poll_interval * 5):
                return True
            with contextlib.suppress(LaunchBoundaryUnavailableError):
                await _systemctl(settings, "kill", "--kill-whom=all", "--signal=SIGKILL", unit)
            return await _wait_empty(settings, unit, settings.kill_wait)
        return True
    except LaunchBoundaryUnavailableError:
        return False


async def list_profile_units(settings: ScopeSettings, profile_id: str) -> tuple[str, ...]:
    """Full names of the user manager's scope units owned by this profile (loaded, any state)."""
    profile = _check_id(profile_id, "profile_id")
    code, out = await _systemctl(
        settings,
        "list-units",
        "--all",
        "--plain",
        "--no-legend",
        "--no-pager",
        "--type=scope",
        f"{UNIT_PREFIX}{profile}-*",
    )
    if code != 0:
        raise LaunchBoundaryUnavailableError("systemctl list-units failed")
    units: list[str] = []
    for line in out.splitlines():
        tokens = line.split()
        while tokens and tokens[0] in ("*", _BULLET):
            tokens = tokens[1:]
        if not tokens:
            continue
        parts = split_unit_name(tokens[0])
        # The glob also matches units of profiles whose id starts with `<profile>-`; the
        # last `-` rule of split_unit_name tells them apart.
        if parts is not None and parts[0] == profile:
            units.append(tokens[0])
    return tuple(sorted(units))


def _lock_holder_pids(lock_path: Path) -> tuple[int, ...]:
    try:
        info = os.stat(lock_path)
        content = Path("/proc/locks").read_text(encoding="ascii", errors="replace")
    except OSError:
        return ()
    wanted = f"{os.major(info.st_dev):02x}:{os.minor(info.st_dev):02x}:{info.st_ino}"
    pids: set[int] = set()
    for line in content.splitlines():
        fields = line.split()
        if len(fields) >= 6 and fields[1] == "FLOCK" and fields[5] == wanted:
            with contextlib.suppress(ValueError):
                pids.add(int(fields[4]))
    return tuple(sorted(pids))


async def find_profile_holder(
    settings: ScopeSettings, profiles_root: Path, profile_id: str
) -> ProfileHolder:
    """Describe the likely holder of a busy lock from the profile's units and /proc/locks."""
    try:
        units = await list_profile_units(settings, profile_id)
    except LaunchBoundaryUnavailableError:
        units = ()
    pids = _lock_holder_pids(profiles_root / profile_id / LOCK_NAME)
    return ProfileHolder(units=units, pids=pids)


async def acquire_profile(
    settings: ScopeSettings, profiles_root: Path, profile_id: str
) -> ProfileLock | ProfileBusy:
    """Lock the profile, then stop and verify every leftover unit of it.

    Busy returns `ProfileBusy` (a live unit of another execution holds the lock through its
    inherited descriptor and is never touched). Only after the lock is held are leftover units
    stopped; a unit that cannot be proven empty releases the lock and raises
    `LeftoverUnitError`. A user manager that cannot be queried raises
    `LaunchBoundaryUnavailableError` with the lock released.
    """
    lock = try_lock_profile(profiles_root, profile_id)
    if lock is None:
        return ProfileBusy(
            profile_id, await find_profile_holder(settings, profiles_root, profile_id)
        )
    try:
        stuck: list[str] = []
        for unit in await list_profile_units(settings, profile_id):
            if not await stop_unit_and_prove_empty(settings, unit):
                stuck.append(unit)
        if stuck:
            raise LeftoverUnitError(tuple(stuck))
    except BaseException:
        lock.release()
        raise
    return lock


def acquire_profile_lock_only(profiles_root: Path, profile_id: str) -> ProfileLock | ProfileBusy:
    """Acquire the profile flock without querying or changing systemd units."""
    lock = try_lock_profile(profiles_root, profile_id)
    if lock is None:
        return ProfileBusy(profile_id, ProfileHolder())
    return lock


# ---- scoped launch --------------------------------------------------------------------------


@dataclass(frozen=True, eq=False)
class ScopeLaunch:
    """Opt-in description of a scoped launch: settings, the held profile lock, the unit id."""

    settings: ScopeSettings
    lock: ProfileLock
    launch_id: str
    process_use_context: Any | None = None
    unit: str = field(init=False)

    def __post_init__(self) -> None:
        if not isinstance(self.lock, ProfileLock) or not self.lock.held:
            raise ValueError("a held profile lock is required")
        object.__setattr__(self, "unit", unit_name(self.lock.profile_id, self.launch_id))

    @property
    def unit_full(self) -> str:
        return self.unit + _SCOPE_SUFFIX


def build_scope_argv(
    scope: ScopeLaunch,
    argv: Sequence[str],
    env: Mapping[str, str],
    *,
    description: str | None = None,
) -> tuple[str, ...]:
    """`systemd-run --user --scope ... -- env -i <exact pairs> <argv>`."""
    settings = scope.settings
    pairs = tuple(f"{key}={value}" for key, value in sorted(env.items()))
    command = (
        str(settings.systemd_run),
        "--user",
        "--scope",
        "--quiet",
        "--collect",
        f"--unit={scope.unit}",
        "--",
        str(settings.env_binary),
        "-i",
        *pairs,
        *argv,
    )
    if description is None:
        return command
    return (
        *command[:6],
        "--slice=codex.slice",
        f"--description={description}",
        *command[6:],
    )


def _in_scope(pid: int, unit_full: str) -> bool:
    try:
        content = Path(f"/proc/{pid}/cgroup").read_text(encoding="ascii", errors="replace")
    except OSError:
        return False
    return any(line.rstrip().endswith("/" + unit_full) for line in content.splitlines())


async def _abort_spawn(process: asyncio.subprocess.Process, scope: ScopeLaunch) -> bool:
    """Kill the launcher process group, reap it and stop the unit; True when proven empty."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)
    with contextlib.suppress(Exception):
        async with asyncio.timeout(scope.settings.kill_wait):
            while process.returncode is None:
                await asyncio.sleep(scope.settings.poll_interval)
    return await stop_unit_and_prove_empty(scope.settings, scope.unit_full)


async def _await_join(process: asyncio.subprocess.Process, scope: ScopeLaunch) -> None:
    """Wait until the process moved into the scope; fail when it exits or times out first."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + scope.settings.join_timeout
    while True:
        if _in_scope(process.pid, scope.unit_full):
            return
        if process.returncode is not None:
            raise LaunchBoundaryUnavailableError("systemd-run exited before the scope was created")
        if loop.time() >= deadline:
            raise LaunchBoundaryUnavailableError("the scope was not created in time")
        await asyncio.sleep(0.002)


async def _spawn_scoped_unjournaled(
    scope: ScopeLaunch,
    argv: Sequence[str],
    env: Mapping[str, str],
    cwd: str,
    *,
    limit: int = 2**16,
    _on_spawn: _ProcessCreatedCallback | None = None,
) -> asyncio.subprocess.Process:
    """Start `argv` inside a new systemd user scope and return the process (pipes on stdio).

    The process is the session and process-group leader; `systemd-run --scope` moves itself
    into the scope and execs in place, so the pid is the scoped command's. The locked
    descriptor is inherited by the scoped process. Raises `LaunchBoundaryUnavailableError`
    when the scope cannot be created; the launcher is then killed and its unit stopped.
    """
    settings = scope.settings
    launcher_env = settings.launcher_environment()  # validates the runtime directory
    for binary in (settings.systemd_run, settings.env_binary):
        if not (binary.is_file() and os.access(binary, os.X_OK)):
            raise LaunchBoundaryUnavailableError(f"{binary.name} is not an executable file")
    if (await _unit_state(settings, scope.unit_full)).load != "not-found":
        # Never adopt (and later stop) a unit this launch did not create.
        raise LaunchBoundaryUnavailableError("a scope unit with this name already exists")
    command = build_scope_argv(scope, argv, env)
    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=launcher_env,
            cwd=cwd,
            start_new_session=True,
            pass_fds=(scope.lock.fd,),
            limit=limit,
        )
    except (OSError, ValueError):
        raise LaunchBoundaryUnavailableError("systemd-run could not be started") from None
    try:
        if _on_spawn is not None:
            _on_spawn(process)
        await _await_join(process, scope)
    except BaseException as exc:
        cleanup = asyncio.ensure_future(_abort_spawn(process, scope))
        cancelled = False
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                cancelled = True
        contained = cleanup.result()
        if isinstance(exc, LaunchBoundaryUnavailableError):
            exc.contained = contained
        if cancelled and not isinstance(exc, asyncio.CancelledError):
            raise asyncio.CancelledError from None
        raise
    return process


async def spawn_scoped(
    scope: ScopeLaunch,
    argv: Sequence[str],
    env: Mapping[str, str],
    cwd: str,
    *,
    limit: int = 2**16,
    _on_spawn: _ProcessCreatedCallback | None = None,
) -> asyncio.subprocess.Process:
    """Start through the retained process-use journal when context is supplied."""
    if scope.process_use_context is None:
        return await _spawn_scoped_unjournaled(
            scope, argv, env, cwd, limit=limit, _on_spawn=_on_spawn
        )
    from agent_harness.providers.codex.process_use_launch import journaled_spawn_scoped

    return await journaled_spawn_scoped(scope, argv, env, cwd, limit=limit, _on_spawn=_on_spawn)
