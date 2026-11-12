"""Shared helpers for tests that need a real systemd user manager."""

from __future__ import annotations

import os
import secrets
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from agent_harness.providers.codex.cgroup_v2 import _parse_mountinfo
from agent_harness.providers.codex.manager_context import (
    ManagerContextUnavailableError,
    _open_namespace_fd,
    _open_pidfd,
    _probe_namespace_fd,
    _read_proc_file,
    _require_initial_cgroup_namespace,
)

_RUNTIME = f"/run/user/{os.getuid()}"
_ENV = {"PATH": "/usr/bin:/bin", "XDG_RUNTIME_DIR": _RUNTIME}


def _probe_pidfd_open() -> bool:
    try:
        fd = _open_pidfd(os.getpid())
    except RuntimeError:
        return False
    try:
        return os.get_inheritable(fd) is False
    except OSError:
        return False
    finally:
        os.close(fd)


PIDFD_OPEN_AVAILABLE = _probe_pidfd_open()


def _probe() -> bool:
    """True when a scope can be created and stopped in the user manager."""
    if not Path(_RUNTIME).is_dir():
        return False
    unit = f"agent-harness-probe-{secrets.token_hex(4)}"
    try:
        done = subprocess.run(
            ["/usr/bin/systemd-run", "--user", "--scope", "--quiet", "--collect"]
            + [f"--unit={unit}", "--", "/usr/bin/true"],
            env=_ENV,
            capture_output=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


USER_MANAGER_AVAILABLE = _probe()


def _probe_manager_context() -> bool:
    """True when the system manager process is inspectable for pinned boundaries."""
    try:
        done = subprocess.run(
            [
                "/usr/bin/systemctl",
                "--system",
                "show",
                f"user@{os.getuid()}.service",
                "--property=MainPID",
                "--value",
            ],
            env=_ENV,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    main_pid_output = done.stdout
    if (
        done.returncode != 0
        or not main_pid_output.endswith("\n")
        or "\n" in main_pid_output[:-1]
        or "\r" in main_pid_output
    ):
        return False
    main_pid_text = main_pid_output[:-1]
    if (
        not main_pid_text.isascii()
        or not main_pid_text.isdecimal()
        or main_pid_text.startswith("0")
    ):
        return False

    main_pid = int(main_pid_text)
    if main_pid > 2**31 - 1:
        return False
    # The unprivileged manager-root attestation prerequisites; /proc/<pid>/ns is never opened.
    pidfd = -1
    namespace_fd = -1
    try:
        pidfd = _open_pidfd(main_pid)
        if os.get_inheritable(pidfd):
            return False
        namespace_fd = _open_namespace_fd("cgroup")
        _require_initial_cgroup_namespace(_probe_namespace_fd(namespace_fd))
        if not _read_proc_file(f"/proc/{main_pid}/cgroup", 64 * 1024).startswith(b"0::/"):
            return False
        manager_mounts = _parse_mountinfo(_read_proc_file(f"/proc/{main_pid}/mountinfo", 4 << 20))
        harness_mounts = _parse_mountinfo(_read_proc_file("/proc/self/mountinfo", 4 << 20))
        return {entry.mount_id for entry in manager_mounts} == {
            entry.mount_id for entry in harness_mounts
        }
    except (ManagerContextUnavailableError, OSError, RuntimeError, ValueError):
        return False
    finally:
        if namespace_fd >= 0:
            os.close(namespace_fd)
        if pidfd >= 0:
            os.close(pidfd)


MANAGER_CONTEXT_AVAILABLE = USER_MANAGER_AVAILABLE and _probe_manager_context()

requires_user_manager = pytest.mark.skipif(
    not USER_MANAGER_AVAILABLE, reason="no reachable systemd user manager"
)


def stop_units(profile_id: str) -> None:
    """Best-effort cleanup of every scope unit a test created for its profile."""
    subprocess.run(
        ["/usr/bin/systemctl", "--user", "stop", f"agent-harness-{profile_id}-*"],
        env=_ENV,
        capture_output=True,
        timeout=30,
        check=False,
    )


def new_profile_id() -> str:
    """A unique valid profile id (unit names must not collide across tests)."""
    return "tst" + uuid.uuid4().hex[:12]


def unit_loaded(unit: str) -> bool:
    done = subprocess.run(
        ["/usr/bin/systemctl", "--user", "show", unit, "-p", "LoadState", "--value"],
        env=_ENV,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    return done.stdout.strip() != "not-found"


def profile_units_cleanup() -> Iterator[str]:
    profile = new_profile_id()
    try:
        yield profile
    finally:
        if USER_MANAGER_AVAILABLE:
            stop_units(profile)
