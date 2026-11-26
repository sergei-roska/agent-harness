"""Run exact project commands inside a fail-closed Linux bubblewrap boundary."""

from __future__ import annotations

import asyncio
import json
import os
import pwd
import signal
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final

_BWRAP: Final = "/usr/bin/bwrap"
_MAX_INPUT_ENTRIES: Final = 10000
_MAX_INPUT_BYTES: Final = 64 * 1024 * 1024
_MAX_DEPTH: Final = 32
_MAX_TIMEOUT: Final = 3600.0
_MAX_CAPTURE: Final = 1024 * 1024
_SECRET_NAMES: Final = frozenset(
    {
        ".ssh",
        ".gnupg",
        ".aws",
        ".azure",
        ".config",
        ".kube",
        "credentials",
        "auth.json",
        "id_rsa",
        "id_ed25519",
    }
)
_SYSTEM_ROOTS: Final = frozenset({"/usr", "/lib", "/lib64"})
# Sandbox mount points an owner-named runtime root may neither replace nor contain.
_RESERVED_MOUNTS: Final = ("/workspace", "/tools", "/tmp", "/proc", "/dev", "/bin")
# Names refused anywhere in an owner-named runtime root: credential stores must never be mounted.
_RUNTIME_ROOT_DENIED_NAMES: Final = _SECRET_NAMES | {".codex", ".claude", ".git", ".netrc"}
_MAX_RUNTIME_ROOT_ENTRIES: Final = 200000
# Owner-named roots must sit strictly under one of these parents (the home-relative one is the
# default Product data directory). A name denylist cannot cover every credential store, so other
# locations under the home, /run or elsewhere are refused.
_OWNER_ROOT_PARENTS: Final = (".local/share/agent-harness/runtimes", "/opt")


class CommandSandboxError(Exception):
    """A command request or sandbox setup was refused."""


class CommandSandboxUnavailable(CommandSandboxError):
    """The required Linux isolation boundary is not available."""


@dataclass(frozen=True, slots=True)
class CommandSpec:
    """One fixed executable and argv tail, scoped to one canonical input directory."""

    command_id: str
    executable: Path
    arguments: tuple[str, ...]
    working_directory: Path
    timeout_seconds: float = 30.0
    output_limit_bytes: int = 65536
    runtime_roots: tuple[Path, ...] = (Path("/usr"),)

    def __post_init__(self) -> None:
        if (
            not isinstance(self.command_id, str)
            or not self.command_id
            or not self.command_id.isascii()
        ):
            raise ValueError("command_id must be non-empty ASCII")
        if not isinstance(self.executable, Path) or not isinstance(self.working_directory, Path):
            raise ValueError("configured paths must be Path values")
        if not isinstance(self.arguments, tuple) or any(
            not isinstance(value, str) or "\x00" in value for value in self.arguments
        ):
            raise ValueError("arguments must be a fixed tuple of strings")
        _validate_runtime_roots(self.runtime_roots)
        if not self.executable.is_absolute() or os.path.realpath(self.executable) != str(
            self.executable
        ):
            raise ValueError("executable must be an absolute canonical path")
        if not self.working_directory.is_absolute() or os.path.realpath(
            self.working_directory
        ) != str(self.working_directory):
            raise ValueError("working_directory must be absolute and canonical")
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, (int, float))
            or not 0 < self.timeout_seconds <= _MAX_TIMEOUT
        ):
            raise ValueError("timeout_seconds is outside its supported bound")
        if (
            isinstance(self.output_limit_bytes, bool)
            or not isinstance(self.output_limit_bytes, int)
            or not 0 < self.output_limit_bytes <= _MAX_CAPTURE
        ):
            raise ValueError("output_limit_bytes is outside its supported bound")


def _validate_runtime_roots(roots: object) -> tuple[Path, ...]:
    """Static check: system roots, or owner-named absolute canonical roots off reserved mounts.

    Owner-named roots come only from the digest-pinned Developer policy the owner adds; their
    filesystem state is checked again before every run by `_check_owner_runtime_root`.
    """
    if not isinstance(roots, tuple) or any(not isinstance(root, Path) for root in roots):
        raise CommandSandboxError("runtime roots must be an immutable tuple of Path values")
    for root in roots:
        text = str(root)
        if not root.is_absolute() or os.path.realpath(root) != text:
            raise CommandSandboxError("runtime roots are outside the supported mount policy")
        if text in _SYSTEM_ROOTS:
            continue
        if (
            text == "/"
            or any(
                text == mount or text.startswith(mount + "/") or mount.startswith(text + "/")
                for mount in _RESERVED_MOUNTS
            )
            or any(part.lower() in _RUNTIME_ROOT_DENIED_NAMES for part in root.parts)
        ):
            raise CommandSandboxError("runtime roots are outside the supported mount policy")
    return roots


def _check_owner_runtime_root(root: Path) -> None:
    """Refuse an owner-named root outside the allowed parents, replaceable by others, or unsafe.

    The root must sit strictly under `<home>/.local/share/agent-harness/runtimes` or `/opt`. It and
    every ancestor must be a directory owned by root or this user and not group or other writable.
    Sockets, FIFOs and device nodes anywhere inside are refused. Entries inside are not
    permission-checked (single local owner); the tree is also scanned for credential store names
    and mount escapes, without following symlinks. Public CA bundles (*.pem) are normal in
    toolchains, so key-file extensions are not refused here.
    """
    refused = "runtime roots are outside the supported mount policy"
    euid = os.geteuid()
    current = Path("/")
    try:
        info = os.lstat(current)
        for part in root.parts[1:]:
            current = current / part
            info = os.lstat(current)
            if (
                not stat.S_ISDIR(info.st_mode)
                or info.st_uid not in (0, euid)
                or info.st_mode & 0o022
            ):
                raise CommandSandboxError(refused)
        home = os.path.realpath(pwd.getpwuid(euid).pw_dir)
    except (OSError, KeyError):
        raise CommandSandboxError(refused) from None
    text = str(root)
    parents = tuple(os.path.join(home, parent) for parent in _OWNER_ROOT_PARENTS)
    if not any(text.startswith(parent + "/") for parent in parents):
        raise CommandSandboxError(refused)
    _scan_runtime_root(root, info.st_dev)


def _scan_runtime_root(root: Path, root_dev: int) -> None:
    refused = "runtime roots are outside the supported mount policy"
    entries = 0
    pending = [str(root)]
    try:
        while pending:
            with os.scandir(pending.pop()) as children:
                for child in children:
                    entries += 1
                    if entries > _MAX_RUNTIME_ROOT_ENTRIES:
                        raise CommandSandboxError(refused)
                    name = child.name.lower()
                    if name in _RUNTIME_ROOT_DENIED_NAMES or name.startswith(".env"):
                        raise CommandSandboxError(refused)
                    info = child.stat(follow_symlinks=False)
                    if stat.S_ISDIR(info.st_mode):
                        if info.st_dev != root_dev:
                            raise CommandSandboxError(refused)
                        pending.append(child.path)
                    elif not (stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode)):
                        # A read-only bind does not stop connect() on a socket (agent escape).
                        raise CommandSandboxError(refused)
    except OSError:
        raise CommandSandboxError(refused) from None


@dataclass(frozen=True, slots=True)
class CommandResult:
    command_id: str
    exit_code: int | None
    stdout: bytes
    stderr: bytes
    stdout_truncated: bool
    stderr_truncated: bool
    timed_out: bool
    contained: bool


class CommandSandbox:
    """Execute caller-selected IDs from an immutable, explicitly configured command catalog.

    The caller must provide a fresh sanitized input directory and retain exclusive ownership of
    it through completion. Its root inode must not be replaced. Commands can write only to their
    ephemeral /tmp; this interface does not permit Task or workspace writes.
    """

    def __init__(self, commands: tuple[CommandSpec, ...] = ()) -> None:
        if not isinstance(commands, tuple) or any(
            not isinstance(item, CommandSpec) for item in commands
        ):
            raise TypeError("commands must be a tuple of CommandSpec values")
        catalog = {item.command_id: item for item in commands}
        if len(catalog) != len(commands):
            raise ValueError("command IDs must be unique")
        self._commands = catalog
        if not os.path.isfile(_BWRAP) or not os.access(_BWRAP, os.X_OK):
            raise CommandSandboxUnavailable("bubblewrap is unavailable")

    async def run(self, command_id: str, input_directory: Path) -> CommandResult:
        spec = self._commands.get(command_id)
        if spec is None:
            raise CommandSandboxError("command ID is not allowlisted")
        if not isinstance(input_directory, Path) or not input_directory.is_absolute():
            raise CommandSandboxError("input directory must be absolute")
        root_text = str(input_directory)
        if os.path.realpath(root_text) != root_text:
            raise CommandSandboxError("input directory must be canonical")
        try:
            root_stat = os.lstat(root_text)
        except OSError:
            raise CommandSandboxError("input directory could not be inspected safely") from None
        if not stat.S_ISDIR(root_stat.st_mode) or root_stat.st_uid != os.geteuid():
            raise CommandSandboxError("input directory must be an owned directory")
        if root_stat.st_mode & 0o022:
            raise CommandSandboxError("input directory must not be group or world writable")
        _scan_input(input_directory)
        try:
            executable_stat = os.stat(spec.executable, follow_symlinks=False)
        except OSError:
            raise CommandSandboxError(
                "configured executable could not be inspected safely"
            ) from None
        if not stat.S_ISREG(executable_stat.st_mode) or not executable_stat.st_mode & 0o111:
            raise CommandSandboxError("configured executable is not a regular executable")
        if (
            spec.working_directory != Path("/workspace")
            and Path("/workspace") not in spec.working_directory.parents
        ):
            raise CommandSandboxError("configured working directory must be inside the input mount")
        configured_roots = _validate_runtime_roots(spec.runtime_roots)
        for root in configured_roots:
            if str(root) not in _SYSTEM_ROOTS:
                _check_owner_runtime_root(root)
        roots = tuple(root for root in configured_roots if root.exists())
        if not roots or Path("/usr") not in roots:
            raise CommandSandboxError("required runtime roots are unavailable")
        try:
            root_fd = os.open(
                input_directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW
            )
        except OSError:
            raise CommandSandboxError("input directory could not be opened safely") from None
        try:
            exe_fd = os.open(spec.executable, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
        except OSError:
            os.close(root_fd)
            raise CommandSandboxError("configured executable could not be opened safely") from None
        try:
            status_read_fd, status_write_fd = os.pipe()
        except OSError:
            os.close(root_fd)
            os.close(exe_fd)
            raise CommandSandboxError("sandbox status channel could not be created") from None
        try:
            if (
                os.fstat(root_fd).st_ino != root_stat.st_ino
                or os.fstat(root_fd).st_dev != root_stat.st_dev
            ):
                raise CommandSandboxError("input directory identity changed during validation")
            opened_executable = os.fstat(exe_fd)
            if (opened_executable.st_dev, opened_executable.st_ino) != (
                executable_stat.st_dev,
                executable_stat.st_ino,
            ):
                raise CommandSandboxError(
                    "configured executable identity changed during validation"
                )
            uid, gid = os.getuid(), os.getgid()
            passwd = f"harness:x:{uid}:{gid}:Harness check:/tmp/home:/usr/bin/false\n"
            group = f"harness:x:{gid}:\n"
            with (
                _sandbox_data_pipe(passwd.encode("ascii")) as passwd_fd,
                _sandbox_data_pipe(group.encode("ascii")) as group_fd,
            ):
                argv = _sandbox_argv(
                    spec, roots, root_fd, exe_fd, status_write_fd, passwd_fd, group_fd
                )
                process = await asyncio.create_subprocess_exec(
                    *argv,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env={
                        "HOME": "/tmp/home",
                        "TMPDIR": "/tmp",
                        "PATH": "/usr/bin:/bin",
                        "LANG": "C.UTF-8",
                    },
                    start_new_session=True,
                    pass_fds=(root_fd, exe_fd, status_write_fd, passwd_fd, group_fd),
                )
        except CommandSandboxError:
            os.close(status_read_fd)
            raise
        except OSError:
            os.close(status_read_fd)
            raise CommandSandboxUnavailable(
                "bubblewrap could not establish the required boundary"
            ) from None
        finally:
            os.close(root_fd)
            os.close(exe_fd)
            os.close(status_write_fd)
        try:
            result = await _collect(process, spec, status_read_fd)
        except OSError:
            raise CommandSandboxError("sandbox process state could not be verified") from None
        finally:
            os.close(status_read_fd)
        return result


@contextmanager
def _sandbox_data_pipe(data: bytes) -> Iterator[int]:
    read_fd, write_fd = os.pipe()
    try:
        try:
            os.write(write_fd, data)
        finally:
            os.close(write_fd)
        yield read_fd
    finally:
        os.close(read_fd)


def _sandbox_argv(
    spec: CommandSpec,
    roots: tuple[Path, ...],
    root_fd: int,
    exe_fd: int,
    status_fd: int,
    passwd_fd: int,
    group_fd: int,
) -> list[str]:
    argv = [
        _BWRAP,
        "--unshare-all",
        "--unshare-user",
        "--disable-userns",
        "--assert-userns-disabled",
        "--die-with-parent",
        "--new-session",
        "--as-pid-1",
        "--cap-drop",
        "ALL",
        "--json-status-fd",
        str(status_fd),
        "--dir",
        "/tools",
        "--ro-bind-fd",
        str(exe_fd),
        "/tools/command",
    ]
    for root in roots:
        argv.extend(("--ro-bind", str(root), str(root)))
    argv.extend(
        (
            "--ro-bind-fd",
            str(root_fd),
            "/workspace",
            "--ro-bind-data",
            str(passwd_fd),
            "/etc/passwd",
            "--ro-bind-data",
            str(group_fd),
            "/etc/group",
            "--symlink",
            "usr/bin",
            "/bin",
            "--symlink",
            "usr/lib",
            "/lib",
            "--symlink",
            "usr/lib64",
            "/lib64",
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "--tmpfs",
            "/tmp",
            "--dir",
            "/tmp/home",
            "--chdir",
            str(spec.working_directory),
            "--",
            "/tools/command",
            *spec.arguments,
        )
    )
    return argv


def _parse_status(data: bytes, exit_code: int | None) -> bool:
    child_started = False
    child_exit: int | None = None
    try:
        for line in data.splitlines():
            item = json.loads(line)
            if "child-pid" in item:
                child_started = True
            if "exit-code" in item:
                child_exit = item["exit-code"]
    except (json.JSONDecodeError, TypeError):
        raise CommandSandboxError("sandbox status could not be verified") from None
    if not child_started:
        raise CommandSandboxUnavailable("bubblewrap failed before the sandbox command started")
    if child_exit is None or child_exit != exit_code:
        raise CommandSandboxError("sandbox command termination could not be verified")
    return True


def _scan_input(root: Path) -> None:
    entries = 0
    total = 0
    try:
        root_dev = os.lstat(root).st_dev
    except OSError:
        raise CommandSandboxError("input directory changed during validation") from None
    pending: list[tuple[Path, int]] = [(root, 0)]
    while pending:
        directory, depth = pending.pop()
        if depth > _MAX_DEPTH:
            raise CommandSandboxError("input directory exceeds its depth limit")
        try:
            with os.scandir(directory) as children:
                for child in children:
                    entries += 1
                    if entries > _MAX_INPUT_ENTRIES:
                        raise CommandSandboxError("input directory exceeds its entry limit")
                    name = child.name.lower()
                    if (
                        name == ".git"
                        or name.startswith(".env")
                        or name in _SECRET_NAMES
                        or name.endswith((".pem", ".key", ".p12", ".pfx", ".kdbx"))
                    ):
                        raise CommandSandboxError("input directory contains protected material")
                    try:
                        info = child.stat(follow_symlinks=False)
                    except OSError:
                        raise CommandSandboxError(
                            "input directory changed during validation"
                        ) from None
                    if stat.S_ISLNK(info.st_mode) or info.st_dev != root_dev:
                        raise CommandSandboxError(
                            "input directory contains a symlink or mount escape"
                        )
                    if stat.S_ISDIR(info.st_mode):
                        pending.append((Path(child.path), depth + 1))
                    elif stat.S_ISREG(info.st_mode):
                        if info.st_nlink != 1:
                            raise CommandSandboxError("input directory contains a hardlinked file")
                        total += info.st_size
                        if total > _MAX_INPUT_BYTES:
                            raise CommandSandboxError("input directory exceeds its byte limit")
                    else:
                        raise CommandSandboxError("input directory contains a special file")
        except CommandSandboxError:
            raise
        except OSError:
            raise CommandSandboxError("input directory cannot be scanned") from None


async def _collect(
    process: asyncio.subprocess.Process, spec: CommandSpec, status_fd: int
) -> CommandResult:
    assert process.stdout is not None and process.stderr is not None
    stdout_task = asyncio.create_task(_drain_limited(process.stdout, spec.output_limit_bytes))
    stderr_task = asyncio.create_task(_drain_limited(process.stderr, spec.output_limit_bytes))
    wait_task = asyncio.create_task(process.wait())
    status_task = asyncio.create_task(_read_status_line(status_fd))
    timed_out = False
    child_pid: int | None = None
    pid_namespace_id: int | None = None
    try:
        try:
            status_line = await asyncio.wait_for(asyncio.shield(status_task), 5.0)
        except TimeoutError:
            await _finish_drain(
                process, wait_task, stdout_task, stderr_task, child_pid, pid_namespace_id
            )
            await _await_task_despite_cancellation(status_task)
            raise CommandSandboxUnavailable(
                "bubblewrap did not establish its command boundary"
            ) from None
        if not status_line:
            await _finish_drain(
                process, wait_task, stdout_task, stderr_task, child_pid, pid_namespace_id
            )
            raise CommandSandboxUnavailable("bubblewrap failed before the sandbox command started")
        try:
            startup = json.loads(status_line)
            child_pid = startup.get("child-pid")
            pid_namespace_id = startup.get("pid-namespace")
        except (json.JSONDecodeError, AttributeError):
            await _finish_drain(
                process, wait_task, stdout_task, stderr_task, child_pid, pid_namespace_id
            )
            raise CommandSandboxError("sandbox startup status could not be verified") from None
        if (
            not isinstance(child_pid, int)
            or child_pid <= 0
            or not isinstance(pid_namespace_id, int)
            or pid_namespace_id <= 0
        ):
            await _finish_drain(
                process, wait_task, stdout_task, stderr_task, child_pid, pid_namespace_id
            )
            raise CommandSandboxError("sandbox startup status could not be verified")
        try:
            await asyncio.wait_for(asyncio.shield(wait_task), spec.timeout_seconds)
        except TimeoutError:
            timed_out = True
            await _finish_drain(
                process, wait_task, stdout_task, stderr_task, child_pid, pid_namespace_id
            )
    except asyncio.CancelledError:
        if child_pid is None:
            try:
                if status_task.done():
                    status_line = status_task.result()
                else:
                    status_line = await _await_task_despite_cancellation(status_task)
                if status_line:
                    startup = json.loads(status_line)
                    child_pid = startup.get("child-pid")
                    pid_namespace_id = startup.get("pid-namespace")
            except (json.JSONDecodeError, AttributeError):
                child_pid = None
                pid_namespace_id = None
        await _finish_drain(
            process, wait_task, stdout_task, stderr_task, child_pid, pid_namespace_id
        )
        raise
    except BaseException:
        await _finish_drain(
            process, wait_task, stdout_task, stderr_task, child_pid, pid_namespace_id
        )
        raise
    status_data = status_line + os.read(status_fd, 4096)
    stdout, stdout_truncated = await stdout_task
    stderr, stderr_truncated = await stderr_task
    assert pid_namespace_id is not None
    await _wait_namespace_empty(pid_namespace_id)
    code = process.returncode
    contained = _parse_status(status_data, code)
    if not contained:
        raise CommandSandboxError("sandbox process termination could not be confirmed")
    return CommandResult(
        spec.command_id,
        code,
        stdout,
        stderr,
        stdout_truncated,
        stderr_truncated,
        timed_out,
        contained,
    )


async def _terminate_and_drain(
    process: asyncio.subprocess.Process,
    wait_task: asyncio.Task[int],
    stdout_task: asyncio.Task[tuple[bytes, bool]],
    stderr_task: asyncio.Task[tuple[bytes, bool]],
    child_pid: int | None,
    pid_namespace_id: int | None,
) -> None:
    if process.returncode is None:
        try:
            if child_pid is None:
                os.killpg(process.pid, signal.SIGTERM)
            else:
                os.kill(child_pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            await asyncio.wait_for(asyncio.shield(wait_task), 0.25)
        except TimeoutError:
            try:
                if child_pid is None:
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    os.kill(child_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(asyncio.shield(wait_task), 1.0)
            except TimeoutError:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
    for task in (wait_task, stdout_task, stderr_task):
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
        await task
    if pid_namespace_id is not None:
        await _wait_namespace_empty(pid_namespace_id)


async def _finish_drain(
    process: asyncio.subprocess.Process,
    wait_task: asyncio.Task[int],
    stdout_task: asyncio.Task[tuple[bytes, bool]],
    stderr_task: asyncio.Task[tuple[bytes, bool]],
    child_pid: int | None,
    pid_namespace_id: int | None,
) -> None:
    cleanup = asyncio.create_task(
        _terminate_and_drain(
            process, wait_task, stdout_task, stderr_task, child_pid, pid_namespace_id
        )
    )
    await _await_task_despite_cancellation(cleanup)


async def _wait_namespace_empty(namespace_id: int) -> None:
    for _ in range(200):
        active = False
        try:
            with os.scandir("/proc") as processes:
                expected = f"pid:[{namespace_id}]"
                for process_entry in processes:
                    if not process_entry.name.isdigit():
                        continue
                    process_path = Path(process_entry.path)
                    try:
                        owner = process_entry.stat().st_uid
                    except (FileNotFoundError, ProcessLookupError, PermissionError):
                        continue
                    if owner != os.geteuid():
                        continue
                    try:
                        namespace = os.readlink(process_path / "ns/pid")
                        if namespace != expected:
                            continue
                        stat_text = (process_path / "stat").read_text(encoding="ascii")
                    except (FileNotFoundError, ProcessLookupError, PermissionError):
                        continue
                    except OSError:
                        raise CommandSandboxError(
                            "sandbox process state could not be verified"
                        ) from None
                    state = stat_text.rsplit(")", 1)[1].strip().split()[0]
                    if state != "Z":
                        active = True
                        break
        except CommandSandboxError:
            raise
        except OSError:
            raise CommandSandboxError("sandbox process state could not be verified") from None
        if not active:
            return
        await asyncio.sleep(0.01)
    raise CommandSandboxError("sandbox descendants did not stop before return")


async def _read_status_line(fd: int) -> bytes:
    loop = asyncio.get_running_loop()
    future: asyncio.Future[bytes] = loop.create_future()
    buffer = bytearray()
    os.set_blocking(fd, False)

    def read_ready() -> None:
        try:
            chunk = os.read(fd, 1)
        except BlockingIOError:
            return
        except OSError:
            loop.remove_reader(fd)
            if not future.done():
                future.set_exception(
                    CommandSandboxError("sandbox startup status could not be read")
                )
            return
        if not chunk:
            loop.remove_reader(fd)
            if not future.done():
                future.set_result(bytes(buffer))
            return
        buffer.extend(chunk)
        if chunk == b"\n":
            loop.remove_reader(fd)
            if not future.done():
                future.set_result(bytes(buffer))

    loop.add_reader(fd, read_ready)
    try:
        return await future
    finally:
        loop.remove_reader(fd)


async def _await_task_despite_cancellation[T](task: asyncio.Task[T]) -> T:
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            continue
    return task.result()


async def _drain_limited(reader: asyncio.StreamReader, limit: int) -> tuple[bytes, bool]:
    chunks: list[bytes] = []
    retained = 0
    truncated = False
    while chunk := await reader.read(65536):
        remaining = limit - retained
        if remaining > 0:
            kept = chunk[:remaining]
            chunks.append(kept)
            retained += len(kept)
        if len(chunk) > max(remaining, 0):
            truncated = True
    return b"".join(chunks), truncated
