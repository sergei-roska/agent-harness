"""Shared helpers for tests that need a real systemd user manager."""

from __future__ import annotations

import os
import secrets
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

_RUNTIME = f"/run/user/{os.getuid()}"
_ENV = {"PATH": "/usr/bin:/bin", "XDG_RUNTIME_DIR": _RUNTIME}
PIDFD_OPEN_AVAILABLE = hasattr(os, "pidfd_open")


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
