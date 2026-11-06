import errno
import os
import stat
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from agent_harness.contracts.runtime import LocalProcessIdentity
from agent_harness.runtime import (
    LocalOwnerLock,
    LocalOwnerLockContended,
    LocalOwnerPathError,
    LocalOwnerUnavailable,
    LocalProcessObservationError,
    ProcessObservation,
    local,
    observe_process,
    read_current_process_identity,
)

_PROCESS_HELPER = Path(__file__).parents[1] / "local_owner_process.py"


def _wait_for(path: Path, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return True
        time.sleep(0.01)
    return False


def _make_root(path: Path) -> Path:
    path.mkdir()
    path.chmod(0o700)
    return path


def _identity(
    *, boot_id: str = "01234567-89ab-cdef-0123-456789abcdef", pid: int = 123, ticks: int = 456
) -> LocalProcessIdentity:
    return LocalProcessIdentity(boot_id=boot_id, pid=pid, start_time_ticks=ticks)


def _stat_line(
    pid: int = 123, comm: bytes = b"worker", state: bytes = b"S", ticks: int = 456
) -> bytes:
    fields = [state, *([b"0"] * 18), str(ticks).encode("ascii")]
    return str(pid).encode("ascii") + b" (" + comm + b") " + b" ".join(fields) + b"\n"


def _child(*arguments: object) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        [sys.executable, str(_PROCESS_HELPER), *(str(value) for value in arguments)],
        cwd=Path(__file__).parents[2],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def test_import_and_public_api_do_not_create_state_or_launch_processes(tmp_path: Path) -> None:
    state_root = tmp_path / "not-created"
    code = (
        "from pathlib import Path; import agent_harness.runtime; "
        f"assert not Path({str(state_root)!r}).exists()"
    )
    subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).parents[2], check=True)
    assert not state_root.exists()


def test_same_root_process_contenders_have_one_winner_until_release(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _make_root(root)
    ready = [tmp_path / "ready.1", tmp_path / "ready.2"]
    acquired = [tmp_path / "acquired.1", tmp_path / "acquired.2"]
    release = tmp_path / "release"
    start = tmp_path / "start"
    processes = [
        _child("compete", root, ready[index], start, acquired[index], release) for index in range(2)
    ]
    try:
        assert _wait_for(ready[0]) and _wait_for(ready[1])
        start.touch()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if any(marker.exists() for marker in acquired) and any(
                process.poll() is not None for process in processes
            ):
                break
            time.sleep(0.01)
        winners = [index for index, marker in enumerate(acquired) if marker.exists()]
        assert len(winners) == 1
        winner = winners[0]
        loser = 1 - winner
        assert processes[loser].wait(timeout=2) == 2
        assert processes[winner].poll() is None
        release.touch()
        assert processes[winner].wait(timeout=2) == 0
    finally:
        release.touch()
        for process in processes:
            if process.poll() is None:
                process.wait(timeout=3)

    with LocalOwnerLock(root):
        pass


def test_distinct_state_roots_do_not_contend_and_repeated_use_preserves_inode_bytes(
    tmp_path: Path,
) -> None:
    first_root = tmp_path / "first"
    second_root = tmp_path / "second"
    _make_root(first_root)
    _make_root(second_root)
    lock_path = first_root / "runtime-owner.lock"
    lock_path.write_bytes(b"operator data survives\n")
    lock_path.chmod(0o640)

    with LocalOwnerLock(first_root), LocalOwnerLock(second_root):
        with pytest.raises(LocalOwnerLockContended):
            with LocalOwnerLock(first_root):
                pytest.fail("same-root lock unexpectedly acquired")


def test_lock_bytes_inode_and_existing_mode_survive_acquire_release(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _make_root(root)
    path = root / "runtime-owner.lock"
    path.write_bytes(b"existing bytes\x00\xff")
    path.chmod(0o640)
    original = path.stat()

    for _ in range(3):
        with LocalOwnerLock(root) as lease:
            lease.validate()
            assert lease._lock_fd is not None
            assert not os.get_inheritable(lease._lock_fd)

    current = path.stat()
    assert (current.st_dev, current.st_ino) == (original.st_dev, original.st_ino)
    assert stat.S_IMODE(current.st_mode) == stat.S_IMODE(original.st_mode)
    assert path.read_bytes() == b"existing bytes\x00\xff"


def test_lease_can_be_validated_against_expected_root_identity(tmp_path: Path) -> None:
    root = tmp_path / "state"
    other = tmp_path / "other"
    _make_root(root)
    _make_root(other)
    info = root.stat()
    with LocalOwnerLock(root) as lease:
        lease.validate_for_root(root, (info.st_dev, info.st_ino))
        with pytest.raises(LocalOwnerPathError):
            lease.validate_for_root(other, (info.st_dev, info.st_ino))
        with pytest.raises(LocalOwnerPathError):
            lease.validate_for_root(root, (info.st_dev, info.st_ino + 1))


def test_lock_file_is_created_private_and_only_at_fixed_name(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _make_root(root)
    with LocalOwnerLock(root):
        lock = root / "runtime-owner.lock"
        assert lock.is_file()
        assert stat.S_IMODE(lock.stat().st_mode) == 0o600
        assert not (root / "chosen-name.lock").exists()


def test_abrupt_holder_exit_releases_kernel_lock(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _make_root(root)
    ready = tmp_path / "held"
    process = _child("crash", root, ready)

    assert _wait_for(ready)
    assert process.wait(timeout=5) == 23
    with LocalOwnerLock(root):
        pass


def test_cloexec_prevents_lock_leak_across_permissive_exec(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _make_root(root)
    child_ready = tmp_path / "child-ready"
    child_release = tmp_path / "child-release"
    parent_released = tmp_path / "parent-released"
    child_pid_path = tmp_path / "child-pid"
    parent = _child("exec-probe", root, child_ready, child_release, parent_released, child_pid_path)
    try:
        assert _wait_for(parent_released)
        child_pid = int(child_pid_path.read_text(encoding="ascii"))
        os.kill(child_pid, 0)
        with LocalOwnerLock(root):
            assert child_ready.exists()
        child_release.touch()
        assert parent.wait(timeout=5) == 0
    finally:
        child_release.touch()
        if parent.poll() is None:
            parent.wait(timeout=5)


def test_missing_noncanonical_symlink_and_writable_roots_are_refused(tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    with pytest.raises(LocalOwnerPathError):
        LocalOwnerLock(missing).acquire()
    assert not missing.exists()

    root = tmp_path / "real"
    _make_root(root)
    alias = tmp_path / "alias"
    alias.symlink_to(root, target_is_directory=True)
    with pytest.raises(LocalOwnerPathError):
        LocalOwnerLock(alias).acquire()
    noncanonical = Path(f"{tmp_path}/unused/../real")
    with pytest.raises(LocalOwnerPathError):
        LocalOwnerLock(noncanonical).acquire()

    root.chmod(0o777)
    try:
        with pytest.raises(LocalOwnerPathError):
            LocalOwnerLock(root).acquire()
    finally:
        root.chmod(0o700)
    assert not (root / "runtime-owner.lock").exists()


def test_lock_symlink_and_directory_are_refused_without_repair(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _make_root(root)
    target = tmp_path / "target"
    target.write_bytes(b"target remains")
    path = root / "runtime-owner.lock"
    path.symlink_to(target)
    with pytest.raises(LocalOwnerPathError):
        LocalOwnerLock(root).acquire()
    assert path.is_symlink() and target.read_bytes() == b"target remains"

    path.unlink()
    path.mkdir()
    with pytest.raises(LocalOwnerPathError):
        LocalOwnerLock(root).acquire()
    assert path.is_dir()

    path.rmdir()
    os.mkfifo(path)
    with pytest.raises(LocalOwnerPathError):
        LocalOwnerLock(root).acquire()
    assert stat.S_ISFIFO(path.lstat().st_mode)


def test_wrong_owner_metadata_is_refused_with_injected_uid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "state"
    _make_root(root)
    fake_uid = os.getuid() + 1
    monkeypatch.setattr(os, "getuid", lambda: fake_uid)
    with pytest.raises(LocalOwnerPathError, match="not owned"):
        LocalOwnerLock(root).acquire()
    assert not (root / "runtime-owner.lock").exists()


def test_replaced_lock_or_parent_inode_fails_fresh_validation(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _make_root(root)
    path = root / "runtime-owner.lock"
    path.write_bytes(b"original")
    lease = LocalOwnerLock(root).acquire()
    saved = root / "saved-lock"
    os.replace(path, saved)
    path.write_bytes(b"replacement")
    with pytest.raises(LocalOwnerPathError):
        lease.validate()
    lease.close()
    assert saved.read_bytes() == b"original"
    assert path.read_bytes() == b"replacement"

    second = tmp_path / "second"
    _make_root(second)
    parent_lease = LocalOwnerLock(second).acquire()
    moved = tmp_path / "moved"
    os.replace(second, moved)
    _make_root(second)
    with pytest.raises(LocalOwnerPathError):
        parent_lease.validate()
    parent_lease.close()
    assert not (second / "runtime-owner.lock").exists()


def test_lock_open_os_error_is_unavailable_and_preserves_cause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "state"
    _make_root(root)
    real_open = os.open

    def fail_lock_open(
        path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
        flags: int,
        mode: int = 0o777,
        *,
        dir_fd: int | None = None,
    ) -> int:
        if path == "runtime-owner.lock":
            raise OSError(errno.EIO, "private low-level detail")
        if dir_fd is None:
            return real_open(path, flags, mode)
        return real_open(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "open", fail_lock_open)
    with pytest.raises(LocalOwnerUnavailable) as caught:
        LocalOwnerLock(root).acquire()
    assert isinstance(caught.value.__cause__, OSError)
    assert caught.value.__cause__.errno == errno.EIO
    assert "private low-level detail" not in str(caught.value)


@pytest.mark.parametrize(
    ("failure_point", "fstat_call"),
    [
        ("root_fstat", 1),
        ("lock_fstat", 3),
        ("set_inheritable", None),
        ("get_inheritable", None),
    ],
)
def test_lock_metadata_and_inheritance_os_errors_are_sanitized_and_cleaned_up(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure_point: str,
    fstat_call: int | None,
) -> None:
    root = tmp_path / "state"
    _make_root(root)
    real_open = os.open
    real_fstat = os.fstat
    opened: list[int] = []
    fstat_count = 0

    def track_open(
        path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
        flags: int,
        mode: int = 0o777,
        *,
        dir_fd: int | None = None,
    ) -> int:
        if dir_fd is None:
            fd = real_open(path, flags, mode)
        else:
            fd = real_open(path, flags, mode, dir_fd=dir_fd)
        opened.append(fd)
        return fd

    def fail_fstat(fd: int) -> os.stat_result:
        nonlocal fstat_count
        fstat_count += 1
        if fstat_count == fstat_call:
            raise OSError(errno.EIO, "private fstat detail")
        return real_fstat(fd)

    def fail_inheritable(*arguments: object) -> None:
        raise OSError(errno.EIO, "private inheritable detail")

    with monkeypatch.context() as patched:
        patched.setattr(os, "open", track_open)
        if failure_point in ("root_fstat", "lock_fstat"):
            patched.setattr(os, "fstat", fail_fstat)
        elif failure_point == "set_inheritable":
            patched.setattr(os, "set_inheritable", fail_inheritable)
        else:
            patched.setattr(os, "get_inheritable", fail_inheritable)
        with pytest.raises(LocalOwnerUnavailable) as caught:
            LocalOwnerLock(root).acquire()

    assert isinstance(caught.value.__cause__, OSError)
    assert caught.value.__cause__.errno == errno.EIO
    assert "private" not in str(caught.value)
    for fd in opened:
        with pytest.raises(OSError) as closed:
            os.fstat(fd)
        assert closed.value.errno == errno.EBADF


def test_wrong_owner_lock_metadata_branch_is_injected(monkeypatch: pytest.MonkeyPatch) -> None:
    current_uid = os.getuid()
    regular_file = os.stat_result((stat.S_IFREG | 0o600, 1, 1, 1, current_uid + 1, 0, 0, 0, 0, 0))
    with pytest.raises(LocalOwnerPathError, match="not owned"):
        LocalOwnerLock._validate_lock_metadata(regular_file)


def test_current_process_observation_matches_real_proc_and_revalidates_model() -> None:
    identity = read_current_process_identity()
    assert identity.pid == os.getpid()
    observation = observe_process(identity)
    assert observation.status == "MATCH"
    assert observation.observed_identity == identity
    assert observation.process_state in local._PROCESS_STATES
    assert ProcessObservation.model_validate_json(observation.model_dump_json()) == observation
    with pytest.raises(ValidationError):
        observe_process(identity.model_copy(update={"pid": True}))
    with pytest.raises(ValidationError):
        observation.observed_at = datetime.now(UTC)


def test_stat_parser_handles_parenthesized_comm_and_rejects_bad_fields() -> None:
    assert local._parse_proc_stat(_stat_line(comm=b"worker (blue) pool")) == (123, "S", 456)
    assert local._parse_proc_stat(_stat_line(state=b"Z")) == (123, "Z", 456)
    for raw in (
        b"123 worker S " + b"0 " * 20,
        _stat_line(state=b"?"),
        _stat_line(ticks=2**63),
        _stat_line() + b"x" * 8192,
    ):
        with pytest.raises(ValueError):
            local._parse_proc_stat(raw)
    assert local._parse_proc_stat(_stat_line(pid=124))[0] == 124
    with pytest.raises(ValueError):
        local._read_complete_identity(
            123,
            lambda path, limit: (
                b"01234567-89ab-cdef-0123-456789abcdef\n"
                if path == local._BOOT_ID_PATH
                else _stat_line(pid=124)
            ),
        )
    with pytest.raises(ValueError):
        local._parse_boot_id(b"NOT-A-UUID\n")
    with pytest.raises(ValueError):
        local._parse_boot_id(b"x" * 128)


def test_bounded_file_reader_requests_no_more_than_the_configured_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "oversized"
    path.write_bytes(b"x" * 8193)
    real_read = os.read
    requests: list[int] = []

    def record_bounded_read(fd: int, size: int) -> bytes:
        requests.append(size)
        return real_read(fd, size)

    monkeypatch.setattr(os, "read", record_bounded_read)
    with pytest.raises(ValueError):
        local._read_bounded_file(path, 8192)
    assert requests == [8192]


@pytest.mark.parametrize(
    ("stat_data", "boot_data", "expected"),
    [
        (_stat_line(), b"01234567-89ab-cdef-0123-456789abcdef\n", "MATCH"),
        (_stat_line(ticks=457), b"01234567-89ab-cdef-0123-456789abcdef\n", "DIFFERENT_IDENTITY"),
        (_stat_line(state=b"Z"), b"01234567-89ab-cdef-0123-456789abcdef\n", "MATCH"),
        (b"malformed", b"01234567-89ab-cdef-0123-456789abcdef\n", "UNKNOWN"),
        (_stat_line(), b"malformed-boot-id", "UNKNOWN"),
        (b"x" * 8192, b"01234567-89ab-cdef-0123-456789abcdef\n", "UNKNOWN"),
    ],
)
def test_injected_process_observation_statuses(
    stat_data: bytes, boot_data: bytes, expected: str
) -> None:
    requested = _identity()
    calls: list[tuple[Path, int]] = []

    def reader(path: Path, limit: int) -> bytes:
        calls.append((path, limit))
        return boot_data if path == local._BOOT_ID_PATH else stat_data

    observation = local._observe_process(requested, datetime.now(UTC), reader)
    assert observation.status == expected
    assert all(limit <= bound for (_, limit), bound in zip(calls, (128, 8192), strict=True))
    if expected == "UNKNOWN":
        assert observation.diagnostic
        assert observation.observed_identity is None
    if expected == "MATCH":
        assert observation.observed_identity == requested


def test_process_observer_distinguishes_absent_permission_and_malformed_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requested = _identity()

    def absent(path: Path, limit: int) -> bytes:
        if path == local._BOOT_ID_PATH:
            return b"01234567-89ab-cdef-0123-456789abcdef\n"
        raise FileNotFoundError(errno.ENOENT, "hidden path")

    assert local._observe_process(requested, datetime.now(UTC), absent).status == "ABSENT"

    def uncertain_then_absent(path: Path, limit: int) -> bytes:
        if path == local._BOOT_ID_PATH:
            return b"malformed boot identity"
        raise FileNotFoundError(errno.ENOENT, "missing process record")

    uncertain = local._observe_process(requested, datetime.now(UTC), uncertain_then_absent)
    assert uncertain.status == "UNKNOWN"
    assert uncertain.diagnostic == "host boot identity is unavailable or malformed"

    def denied(path: Path, limit: int) -> bytes:
        if path == local._BOOT_ID_PATH:
            return b"01234567-89ab-cdef-0123-456789abcdef\n"
        raise PermissionError(errno.EACCES, "hidden path")

    denied_result = local._observe_process(requested, datetime.now(UTC), denied)
    assert denied_result.status == "UNKNOWN"
    assert "hidden path" not in (denied_result.diagnostic or "")

    monkeypatch.setattr(
        local,
        "_read_bounded_file",
        lambda path, limit: (_ for _ in ()).throw(OSError(errno.EIO, "unavailable")),
    )
    with pytest.raises(LocalProcessObservationError) as caught:
        read_current_process_identity()
    assert isinstance(caught.value.__cause__, OSError)


def test_process_observer_uses_actual_zombie_state_without_claiming_reaped() -> None:
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    try:
        deadline = time.monotonic() + 5
        identity = None
        while time.monotonic() < deadline:
            try:
                identity = local._read_complete_identity(child.pid, local._read_bounded_file)
                stat_data = local._read_bounded_file(
                    local._PROC_ROOT / str(child.pid) / "stat", local._MAX_STAT_BYTES
                )
                if local._parse_proc_stat(stat_data)[1] == "Z":
                    break
            except (OSError, ValueError):
                pass
            time.sleep(0.01)
        assert identity is not None
        result = observe_process(identity)
        assert result.status == "MATCH"
        assert result.process_state == "Z"
        assert result.observed_identity == identity
    finally:
        child.wait(timeout=5)


def test_missing_pid_is_absent_and_boot_mismatch_is_different() -> None:
    current = read_current_process_identity()
    missing_pid = 2**31 - 1
    missing = LocalProcessIdentity(boot_id=current.boot_id, pid=missing_pid, start_time_ticks=1)
    assert observe_process(missing).status == "ABSENT"
    alternate_boot = str(uuid.UUID(int=uuid.UUID(current.boot_id).int ^ 1))
    requested = current.model_copy(update={"boot_id": alternate_boot})
    changed = observe_process(requested)
    assert changed.status == "DIFFERENT_IDENTITY"
    assert changed.observed_identity == current
