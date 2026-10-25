"""Disposable child-process fixture for local owner lock tests."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from agent_harness.runtime import LocalOwnerLock, LocalOwnerLockContended


def _wait_for(path: Path, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return True
        time.sleep(0.01)
    return False


def _compete(state_root: Path, ready: Path, start: Path, acquired: Path, release: Path) -> int:
    ready.touch()
    if not _wait_for(start):
        return 4
    try:
        with LocalOwnerLock(state_root):
            acquired.touch()
            if not _wait_for(release):
                return 5
        return 0
    except LocalOwnerLockContended:
        return 2


def _crash(state_root: Path, ready: Path) -> int:
    with LocalOwnerLock(state_root):
        ready.touch()
        os._exit(23)


def _exec_probe(
    state_root: Path, child_ready: Path, child_release: Path, released: Path, child_pid: Path
) -> int:
    child_code = (
        "import sys, time\n"
        "from pathlib import Path\n"
        "ready = Path(sys.argv[1])\n"
        "release = Path(sys.argv[2])\n"
        "ready.touch()\n"
        "deadline = time.monotonic() + 10\n"
        "while not release.exists() and time.monotonic() < deadline:\n"
        "    time.sleep(0.01)\n"
    )
    with LocalOwnerLock(state_root):
        child = subprocess.Popen(
            [sys.executable, "-c", child_code, str(child_ready), str(child_release)],
            close_fds=False,
        )
        if not _wait_for(child_ready):
            child_release.touch()
            child.wait(timeout=3)
            return 6
        child_pid.write_text(str(child.pid), encoding="ascii")
    released.touch()
    child.wait(timeout=11)
    return child.returncode or 0


def main(arguments: list[str]) -> int:
    mode = arguments[0]
    if mode == "compete":
        return _compete(*(Path(value) for value in arguments[1:]))
    if mode == "crash":
        return _crash(Path(arguments[1]), Path(arguments[2]))
    if mode == "exec-probe":
        return _exec_probe(*(Path(value) for value in arguments[1:]))
    return 64


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
