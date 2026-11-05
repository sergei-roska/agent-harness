import errno
import fcntl
import hashlib
import os
import stat
import threading
from pathlib import Path

import pytest

from agent_harness.core.workspace_files import (
    WorkspaceFileClosed,
    WorkspaceFileConflict,
    WorkspaceFileDenied,
    WorkspaceFileIOError,
    WorkspaceFileLimit,
    WorkspaceFilePolicy,
    WorkspaceFiles,
)


def service(
    root: Path, *, read: tuple[str, ...] = (".",), write: tuple[str, ...] = (".",)
) -> WorkspaceFiles:
    return WorkspaceFiles(root, WorkspaceFilePolicy(read_prefixes=read, write_prefixes=write))


def test_allowlist_prefix_boundaries_and_root_listing(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src").chmod(0o755)
    (tmp_path / "src" / "main.py").write_bytes(b"ok")
    (tmp_path / "src-other").mkdir()
    (tmp_path / "src-other").chmod(0o755)
    (tmp_path / "src-other" / "secret.txt").write_bytes(b"hidden")
    with service(tmp_path, read=("src",), write=("src",)) as files:
        assert files.list_dir(".") == ("src",)
        assert files.read_bytes("src/main.py") == b"ok"
        with pytest.raises(WorkspaceFileDenied):
            files.read_bytes("src-other/secret.txt")
        with pytest.raises(WorkspaceFileDenied):
            files.write_bytes("src-other/new.txt", b"x", expected_sha256=None)


def test_empty_allowlists_deny_reads_writes_and_listing(tmp_path: Path) -> None:
    with WorkspaceFiles(tmp_path, WorkspaceFilePolicy()) as files:
        with pytest.raises(WorkspaceFileDenied):
            files.read_bytes("unknown")
        with pytest.raises(WorkspaceFileDenied):
            files.write_bytes("unknown", b"x", expected_sha256=None)
        with pytest.raises(WorkspaceFileDenied):
            files.list_dir()


def test_explicit_root_read_denial_rejects_root_listing(tmp_path: Path) -> None:
    policy = WorkspaceFilePolicy(read_prefixes=(".",), denied_read_paths=(".",))
    with WorkspaceFiles(tmp_path, policy) as files:
        with pytest.raises(WorkspaceFileDenied):
            files.list_dir()


@pytest.mark.parametrize(
    "path", ["../outside", "src/../outside", "/etc/passwd", "src//x", "src/./x", "src\\x", "", "."]
)
def test_invalid_or_root_file_paths_are_rejected(tmp_path: Path, path: str) -> None:
    with service(tmp_path) as files:
        with pytest.raises(WorkspaceFileDenied):
            files.read_bytes(path)


def test_symlinks_and_hardlinks_are_refused(tmp_path: Path) -> None:
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    outside.write_bytes(b"outside")
    (tmp_path / "link-file").symlink_to(outside)
    (tmp_path / "link-dir").symlink_to(outside.parent, target_is_directory=True)
    (tmp_path / "hardlink").hardlink_to(outside)
    (tmp_path / "nested").mkdir()
    with service(tmp_path) as files:
        for path in ("link-file", "link-dir/outside", "hardlink"):
            with pytest.raises(WorkspaceFileDenied):
                files.read_bytes(path)
    outside.unlink()


def test_root_must_be_canonical_owned_safe_and_non_symlink(tmp_path: Path) -> None:
    alias = tmp_path / "alias"
    alias.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(WorkspaceFileDenied):
        WorkspaceFiles(alias, WorkspaceFilePolicy(read_prefixes=(".",)))
    with pytest.raises(WorkspaceFileDenied):
        WorkspaceFiles(Path(f"{tmp_path}/missing/.."), WorkspaceFilePolicy(read_prefixes=(".",)))


def test_special_files_are_refused_without_blocking(tmp_path: Path) -> None:
    fifo = tmp_path / "pipe"
    os.mkfifo(fifo)
    with service(tmp_path) as files:
        with pytest.raises(WorkspaceFileDenied):
            files.read_bytes("pipe")


def test_unknown_paths_credentials_and_git_are_denied_under_broad_allowlist(tmp_path: Path) -> None:
    for name in (".env", ".env.local", "auth.json", "server.pem", "signing.key", ".git"):
        target = tmp_path / name
        if name == ".git":
            target.mkdir()
        else:
            target.write_bytes(b"sensitive")
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".aws").mkdir()
    (tmp_path / ".gnupg").mkdir()
    (tmp_path / "public.txt").write_bytes(b"public")
    with service(tmp_path) as files:
        assert files.read_bytes("public.txt") == b"public"
        assert files.list_dir(".") == ("public.txt",)
        for name in (
            ".env",
            ".env.local",
            "auth.json",
            "server.pem",
            "signing.key",
            ".git/x",
            ".ssh/id",
            ".aws/config",
            ".gnupg/key",
        ):
            with pytest.raises(WorkspaceFileDenied):
                files.read_bytes(name)
            with pytest.raises(WorkspaceFileDenied):
                files.write_bytes(name, b"x", expected_sha256=None)


def test_protected_configuration_is_readable_but_not_writable(tmp_path: Path) -> None:
    (tmp_path / "settings.toml").write_bytes(b"config")
    policy = WorkspaceFilePolicy(
        read_prefixes=(".",), write_prefixes=(".",), protected_write_paths=("settings.toml",)
    )
    with WorkspaceFiles(tmp_path, policy) as files:
        assert files.read_bytes("settings.toml") == b"config"
        with pytest.raises(WorkspaceFileDenied):
            files.write_bytes(
                "settings.toml", b"changed", expected_sha256=hashlib.sha256(b"config").hexdigest()
            )


def test_explicit_mkdir_requires_parent_and_hides_denied_read_entries(tmp_path: Path) -> None:
    (tmp_path / "visible").mkdir()
    policy = WorkspaceFilePolicy(
        read_prefixes=(".",),
        write_prefixes=("output",),
        denied_read_paths=("private",),
    )
    with WorkspaceFiles(tmp_path, policy) as files:
        files.mkdir("output")
        assert (tmp_path / "output").is_dir()
        with pytest.raises(WorkspaceFileDenied):
            files.mkdir("missing/child")
        with pytest.raises(WorkspaceFileConflict):
            files.mkdir("output")
        (tmp_path / "private").mkdir()
        assert files.list_dir() == ("output", "visible")


def test_read_write_and_listing_bounds(tmp_path: Path) -> None:
    (tmp_path / "large").write_bytes(b"12345")
    (tmp_path / "a").write_bytes(b"a")
    (tmp_path / "b").write_bytes(b"b")
    with service(tmp_path) as files:
        with pytest.raises(WorkspaceFileLimit):
            files.read_bytes("large", max_bytes=4)
        with pytest.raises(WorkspaceFileLimit):
            files.list_dir(".", max_entries=1)
        with pytest.raises(WorkspaceFileLimit):
            files.write_bytes("new", b"x" * 1_048_577, expected_sha256=None)


def test_create_update_preserves_mode_and_requires_cas(tmp_path: Path) -> None:
    with service(tmp_path) as files:
        first = files.write_bytes("result.txt", b"first", expected_sha256=None)
        assert first == hashlib.sha256(b"first").hexdigest()
        assert stat.S_IMODE((tmp_path / "result.txt").stat().st_mode) == 0o600
        os.chmod(tmp_path / "result.txt", 0o640)
        second = files.write_bytes("result.txt", b"second", expected_sha256=first)
        assert second == hashlib.sha256(b"second").hexdigest()
        assert stat.S_IMODE((tmp_path / "result.txt").stat().st_mode) == 0o640
        with pytest.raises(WorkspaceFileConflict):
            files.write_bytes("result.txt", b"stale", expected_sha256=first)
        with pytest.raises(WorkspaceFileConflict):
            files.write_bytes("result.txt", b"overwrite", expected_sha256=None)


def test_parent_fsync_failure_after_atomic_replace_is_an_io_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_fsync = os.fsync
    calls = 0

    def fail_parent_fsync(fd: int) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError(errno.EIO, "synthetic parent fsync failure")
        real_fsync(fd)

    with service(tmp_path) as files, monkeypatch.context() as patcher:
        patcher.setattr(os, "fsync", fail_parent_fsync)
        with pytest.raises(WorkspaceFileIOError):
            files.write_bytes("visible.txt", b"written", expected_sha256=None)
    assert (tmp_path / "visible.txt").read_bytes() == b"written"


def test_directory_fsync_failure_after_mkdir_is_an_io_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_fsync(fd: int) -> None:
        raise OSError(errno.EIO, "synthetic directory fsync failure")

    with service(tmp_path) as files, monkeypatch.context() as patcher:
        patcher.setattr(os, "fsync", fail_fsync)
        with pytest.raises(WorkspaceFileIOError):
            files.mkdir("visible-dir")
    assert (tmp_path / "visible-dir").is_dir()


def test_same_root_instances_serialize_compare_and_swap(tmp_path: Path) -> None:
    target = tmp_path / "counter"
    target.write_bytes(b"before")
    digest = hashlib.sha256(b"before").hexdigest()
    first = service(tmp_path)
    second = service(tmp_path)
    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def update(files: WorkspaceFiles, value: bytes) -> None:
        barrier.wait()
        try:
            files.write_bytes("counter", value, expected_sha256=digest)
            outcomes.append("written")
        except WorkspaceFileConflict:
            outcomes.append("conflict")

    workers = [
        threading.Thread(target=update, args=(first, b"one")),
        threading.Thread(target=update, args=(second, b"two")),
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=5)
    try:
        assert all(not worker.is_alive() for worker in workers)
        assert sorted(outcomes) == ["conflict", "written"]
    finally:
        first.close()
        second.close()


def test_root_replacement_closes_service_and_refuses_operations(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    root.chmod(0o700)
    files = service(root)
    moved = tmp_path / "moved"
    root.rename(moved)
    root.mkdir()
    try:
        with pytest.raises(WorkspaceFileClosed):
            files.write_bytes("new", b"x", expected_sha256=None)
        with pytest.raises(WorkspaceFileClosed):
            files.list_dir()
    finally:
        files.close()


def test_close_and_repeated_denials_release_descriptors(tmp_path: Path) -> None:
    (tmp_path / "bad").symlink_to(tmp_path)
    before = len(os.listdir("/proc/self/fd"))
    files = service(tmp_path, read=("allowed",), write=("allowed",))
    for _ in range(20):
        with pytest.raises(WorkspaceFileDenied):
            files.read_bytes("bad")
    files.close()
    after = len(os.listdir("/proc/self/fd"))
    assert after <= before
    with pytest.raises(WorkspaceFileClosed):
        files.read_bytes("allowed/x")


def test_read_io_failure_is_sanitized_and_next_read_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "value").write_bytes(b"ok")
    files = service(tmp_path)
    before = len(os.listdir("/proc/self/fd"))

    def fail_read(fd: int, size: int) -> bytes:
        raise OSError(errno.EIO, "failure includes /private/credential/path")

    with monkeypatch.context() as patcher:
        patcher.setattr(os, "read", fail_read)
        with pytest.raises(WorkspaceFileIOError) as captured:
            files.read_bytes("value")
        assert "/private/credential/path" not in str(captured.value)
        assert captured.value.__suppress_context__

    assert files.read_bytes("value") == b"ok"
    assert len(os.listdir("/proc/self/fd")) == before
    files.close()


def test_descriptor_allocation_failures_are_sanitized_for_all_operations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "value").write_bytes(b"ok")
    files = service(tmp_path)

    def fail_dup(fd: int) -> int:
        raise OSError(errno.EMFILE, "synthetic descriptor exhaustion")

    with monkeypatch.context() as patcher:
        patcher.setattr(os, "dup", fail_dup)
        operations = (
            lambda: files.read_bytes("value"),
            lambda: files.list_dir(),
            lambda: files.write_bytes("created", b"data", expected_sha256=None),
            lambda: files.mkdir("created-dir"),
        )
        for operation in operations:
            with pytest.raises(WorkspaceFileIOError) as captured:
                operation()
            assert "descriptor" not in str(captured.value)

    assert files.read_bytes("value") == b"ok"
    files.write_bytes("created", b"data", expected_sha256=None)
    files.mkdir("created-dir")
    files.close()


def test_unlock_failure_is_sanitized_closes_fd_and_preserves_domain_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "value").write_bytes(b"ok")
    files = service(tmp_path)
    before = len(os.listdir("/proc/self/fd"))
    real_flock = fcntl.flock

    def fail_unlock(fd: int, operation: int) -> None:
        if operation == fcntl.LOCK_UN:
            raise OSError(errno.EIO, "synthetic lock release failure")
        real_flock(fd, operation)

    with monkeypatch.context() as patcher:
        patcher.setattr(fcntl, "flock", fail_unlock)
        with pytest.raises(WorkspaceFileIOError) as captured:
            files.read_bytes("value")
        assert "synthetic" not in str(captured.value)

    assert len(os.listdir("/proc/self/fd")) == before - 1
    with pytest.raises(WorkspaceFileClosed):
        files.read_bytes("value")
    files.close()

    conflict_files = service(tmp_path)
    with monkeypatch.context() as patcher:
        patcher.setattr(fcntl, "flock", fail_unlock)
        with pytest.raises(WorkspaceFileConflict):
            conflict_files.write_bytes("value", b"stale", expected_sha256=None)
    conflict_files.close()
