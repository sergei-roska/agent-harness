from __future__ import annotations

import asyncio
import os
import secrets
import socket
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

import agent_harness.core.command_sandbox as command_sandbox
from agent_harness.core.command_sandbox import (
    CommandResult,
    CommandSandbox,
    CommandSandboxError,
    CommandSandboxUnavailable,
    CommandSpec,
)

_PARENT_SCRIPT = (
    "import subprocess,sys,time; subprocess.Popen([sys.executable,'-c',sys.argv[1]]); time.sleep(5)"
)


def _child_script() -> str:
    marker = secrets.token_hex(16)
    return f"import os,time; marker={marker!r}; print(os.getpid(),flush=True); time.sleep(10)"


def _catalog(
    arguments: tuple[str, ...], *, timeout: float = 5.0, output_limit: int = 1024
) -> CommandSandbox:
    executable = Path(os.path.realpath("/usr/bin/python3"))
    spec = CommandSpec(
        "check",
        executable,
        arguments,
        Path("/workspace"),
        timeout_seconds=timeout,
        output_limit_bytes=output_limit,
    )
    return CommandSandbox((spec,))


def _input() -> tempfile.TemporaryDirectory[str]:
    return tempfile.TemporaryDirectory(prefix="harness-input-")


def test_fixed_command_runs_with_clean_environment_and_bounded_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HARNESS_TEST_SECRET", "must-not-inherit")
    code = (
        "import os; print(os.environ.get('HOME')); "
        "print(os.environ.get('HARNESS_TEST_SECRET', 'absent')); print('x' * 200)"
    )
    with _input() as raw:
        result = asyncio.run(_catalog(("-c", code), output_limit=32).run("check", Path(raw)))
    assert result.exit_code == 0
    assert result.stdout.startswith(b"/tmp/home\nabsent\n")
    assert len(result.stdout) == 32
    assert result.stdout_truncated
    assert result.stderr == b""
    assert result.contained


def test_current_user_resolves_inside_sandbox() -> None:
    code = (
        "import pwd,os; print(pwd.getpwuid(os.getuid()).pw_name); "
        "assert sorted(os.listdir('/etc')) == ['group', 'passwd']"
    )
    with _input() as raw:
        result = asyncio.run(_catalog(("-c", code)).run("check", Path(raw)))
    assert result.exit_code == 0, result.stderr.decode(errors="replace")
    assert result.stdout == b"harness\n"


def test_unknown_id_and_injected_arguments_are_denied() -> None:
    with _input() as raw:
        sandbox = _catalog(("-c", "print('fixed')"))
        with pytest.raises(CommandSandboxError, match="not allowlisted"):
            asyncio.run(sandbox.run("check; touch /tmp/no", Path(raw)))
        with pytest.raises(TypeError):
            asyncio.run(sandbox.run("check", Path(raw), "injected"))  # type: ignore[call-arg]


def test_mutable_runtime_roots_are_rejected_and_revalidated() -> None:
    executable = Path(os.path.realpath("/usr/bin/python3"))
    supplied_roots = [Path("/usr")]
    with pytest.raises(CommandSandboxError, match="immutable tuple"):
        CommandSpec(
            "bad-roots",
            executable,
            ("-c", "pass"),
            Path("/workspace"),
            runtime_roots=supplied_roots,  # type: ignore[arg-type]
        )
    supplied_roots.append(Path("/var/tmp"))

    spec = CommandSpec("check", executable, ("-c", "pass"), Path("/workspace"))
    object.__setattr__(spec, "runtime_roots", (Path("/usr"), Path("/var/tmp")))
    with _input() as raw:
        with pytest.raises(CommandSandboxError, match="mount policy"):
            asyncio.run(CommandSandbox((spec,)).run("check", Path(raw)))


def test_nonzero_exit_is_returned() -> None:
    with _input() as raw:
        result = asyncio.run(_catalog(("-c", "raise SystemExit(7)")).run("check", Path(raw)))
    assert result.exit_code == 7
    assert not result.timed_out


def test_host_home_tmp_and_unix_socket_are_unavailable() -> None:
    with tempfile.TemporaryDirectory(prefix="harness-host-", dir="/var/tmp") as host_raw:
        host = Path(host_raw)
        canary = host / "canary"
        canary.write_text("outside", encoding="utf-8")
        socket_path = host / "bus.sock"
        server = socket.socket(socket.AF_UNIX)
        server.bind(str(socket_path))
        try:
            code = (
                "import pathlib,socket,sys; "
                "assert not pathlib.Path(sys.argv[1]).exists(); "
                "s=socket.socket(socket.AF_UNIX); "
                "try_connect=False; "
                "\ntry: s.connect(sys.argv[2]); try_connect=True\nexcept OSError: pass\n"
                "assert not try_connect"
            )
            with _input() as raw:
                result = asyncio.run(
                    _catalog(("-c", code, str(canary), str(socket_path))).run("check", Path(raw))
                )
            assert result.exit_code == 0, result.stderr.decode(errors="replace")
        finally:
            server.close()


def test_host_home_and_tmp_canaries_are_not_visible() -> None:
    with (
        tempfile.TemporaryDirectory(prefix="harness-home-", dir=Path.home()) as home_raw,
        tempfile.TemporaryDirectory(prefix="harness-tmp-", dir="/tmp") as tmp_raw,
    ):
        home_canary = Path(home_raw) / "canary"
        tmp_canary = Path(tmp_raw) / "canary"
        home_canary.write_text("outside", encoding="utf-8")
        tmp_canary.write_text("outside", encoding="utf-8")
        code = (
            "import pathlib,sys; "
            "assert not pathlib.Path(sys.argv[1]).exists(); "
            "assert not pathlib.Path(sys.argv[2]).exists()"
        )
        with _input() as raw:
            result = asyncio.run(
                _catalog(("-c", code, str(home_canary), str(tmp_canary))).run("check", Path(raw))
            )
        assert result.exit_code == 0, result.stderr.decode(errors="replace")


def test_command_cannot_modify_readonly_input() -> None:
    code = (
        "import pathlib; p=pathlib.Path('/workspace/guard'); "
        "try_write=False; "
        "\ntry: p.write_text('changed'); try_write=True\nexcept OSError: pass\n"
        "assert not try_write and p.read_text() == 'original'"
    )
    with _input() as raw:
        root = Path(raw)
        (root / "guard").write_text("original", encoding="utf-8")
        result = asyncio.run(_catalog(("-c", code)).run("check", root))
        assert (root / "guard").read_text(encoding="utf-8") == "original"
    assert result.exit_code == 0, result.stderr.decode(errors="replace")


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "secret", "auth", "special"])
def test_unsafe_input_is_rejected_before_spawn(kind: str) -> None:
    with _input() as raw:
        root = Path(raw)
        if kind == "symlink":
            (root / "link").symlink_to("/etc/passwd")
        elif kind == "hardlink":
            original = root / "file"
            original.write_text("x", encoding="utf-8")
            os.link(original, root / "alias")
        elif kind == "secret":
            (root / ".env.local").write_text("SECRET=hidden", encoding="utf-8")
        elif kind == "auth":
            (root / "auth.json").write_text('{"token":"synthetic"}', encoding="utf-8")
        else:
            os.mkfifo(root / "pipe")
        with pytest.raises(CommandSandboxError):
            asyncio.run(_catalog(("-c", "raise SystemExit(99)")).run("check", root))


def test_input_entry_limit_stops_directory_iteration_early(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for index in range(8):
        (tmp_path / f"file-{index}").write_text("x", encoding="utf-8")
    consumed = [0]
    real_scandir = os.scandir

    @contextmanager
    def tracked_scandir(path: Path) -> Iterator[Iterator[os.DirEntry[str]]]:
        with real_scandir(path) as entries:

            def tracked_entries() -> Iterator[os.DirEntry[str]]:
                for entry in entries:
                    consumed[0] += 1
                    if consumed[0] > 3:
                        raise AssertionError("entry scan consumed beyond the bound")
                    yield entry

            yield tracked_entries()

    monkeypatch.setattr(command_sandbox, "_MAX_INPUT_ENTRIES", 2)
    monkeypatch.setattr(os, "scandir", tracked_scandir)
    with pytest.raises(CommandSandboxError, match="entry limit"):
        command_sandbox._scan_input(tmp_path)
    assert consumed[0] == 3


def test_network_namespace_blocks_loopback_host_service() -> None:
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    port = server.getsockname()[1]
    try:
        code = (
            "import socket,sys; s=socket.socket(); s.settimeout(.2); "
            "\ntry: s.connect(('127.0.0.1',int(sys.argv[1]))); raise SystemExit(4)\n"
            "except OSError: pass"
        )
        with _input() as raw:
            result = asyncio.run(_catalog(("-c", code, str(port))).run("check", Path(raw)))
        assert result.exit_code == 0, result.stderr.decode(errors="replace")
    finally:
        server.close()


def test_timeout_and_detached_descendant_are_drained() -> None:
    script = _child_script()

    async def exercise(input_dir: Path) -> tuple[CommandResult, int]:
        task = asyncio.create_task(
            _catalog(("-c", _PARENT_SCRIPT, script), timeout=1.0).run("check", input_dir)
        )
        pid = await _wait_for_descendant(script)
        return await task, pid

    with _input() as raw:
        result, pid = asyncio.run(exercise(Path(raw)))
    assert result.timed_out
    assert result.contained
    _assert_process_dead(pid, script)


def test_successful_primary_exit_kills_detached_descendant() -> None:
    script = _child_script()
    code = (
        "import subprocess,sys,time; "
        "subprocess.Popen([sys.executable,'-c',sys.argv[1]]); time.sleep(.2)"
    )

    async def exercise(input_dir: Path) -> tuple[CommandResult, int]:
        task = asyncio.create_task(_catalog(("-c", code, script)).run("check", input_dir))
        pid = await _wait_for_descendant(script)
        return await task, pid

    with _input() as raw:
        result, pid = asyncio.run(exercise(Path(raw)))
    assert result.exit_code == 0
    _assert_process_dead(pid, script)


def _descendant_host_pid(script: str) -> int | None:
    for item in Path("/proc").iterdir():
        if not item.name.isdigit():
            continue
        try:
            argv = (item / "cmdline").read_bytes().split(b"\x00")
        except OSError:
            continue
        if len(argv) <= 2 or argv[1] != b"-c" or argv[2].decode(errors="ignore") != script:
            continue
        try:
            status = (item / "status").read_text(encoding="ascii")
        except OSError:
            continue
        nspid = next((line for line in status.splitlines() if line.startswith("NSpid:")), None)
        if nspid is not None and len(nspid.split()) >= 3:
            return int(item.name)
    return None


async def _wait_for_descendant(script: str) -> int:
    for _ in range(300):
        pid = _descendant_host_pid(script)
        if pid is not None:
            return pid
        await asyncio.sleep(0.01)
    raise AssertionError("sandbox descendant did not start")


def _assert_process_dead(pid: int, script: str) -> None:
    try:
        argv = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\x00")
    except FileNotFoundError:
        return
    if len(argv) <= 2 or argv[1] != b"-c" or argv[2].decode(errors="ignore") != script:
        return
    try:
        stat_text = Path(f"/proc/{pid}/stat").read_text(encoding="ascii")
    except FileNotFoundError:
        return
    state = stat_text.rsplit(")", 1)[1].strip().split()[0]
    assert state == "Z", f"sandbox descendant {pid} remained live"


def test_repeated_caller_cancellation_drains_child_tree() -> None:
    script = _child_script()

    async def exercise(input_dir: Path) -> int:
        task = asyncio.create_task(_catalog(("-c", _PARENT_SCRIPT, script)).run("check", input_dir))
        pid = await _wait_for_descendant(script)
        await asyncio.sleep(0.15)
        task.cancel()
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return pid

    with _input() as raw:
        pid = asyncio.run(exercise(Path(raw)))
    _assert_process_dead(pid, script)


def test_missing_bubblewrap_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agent_harness.core.command_sandbox._BWRAP", "/missing/bwrap")
    with pytest.raises(CommandSandboxUnavailable):
        CommandSandbox(())


def test_owner_runtime_roots_never_mount_credentials_or_the_home(tmp_path: Path) -> None:
    for bad in ("/", "/tmp/tools", "/workspace", "/opt/x/.codex/bin", "/srv/.ssh"):
        with pytest.raises(CommandSandboxError, match="mount policy"):
            command_sandbox._validate_runtime_roots((Path(bad),))
    home = Path(os.path.realpath(os.path.expanduser("~")))
    for outside in (home.parent, home / ".pki", home / ".local/share/keyrings"):
        if outside != Path("/"):
            with pytest.raises(CommandSandboxError, match="mount policy"):
                command_sandbox._check_owner_runtime_root(outside)
    tool = tmp_path / "toolchain" / "lib"
    tool.mkdir(parents=True)
    device = os.lstat(tmp_path / "toolchain").st_dev
    command_sandbox._scan_runtime_root(tmp_path / "toolchain", device)
    agent = socket.socket(socket.AF_UNIX)
    agent.bind(str(tool / "S.agent"))
    try:
        with pytest.raises(CommandSandboxError, match="mount policy"):
            command_sandbox._scan_runtime_root(tmp_path / "toolchain", device)
    finally:
        agent.close()
        (tool / "S.agent").unlink()
    (tool / "profile").mkdir()
    (tool / "profile" / "auth.json").write_text("{}", encoding="utf-8")
    with pytest.raises(CommandSandboxError, match="mount policy"):
        command_sandbox._scan_runtime_root(tmp_path / "toolchain", device)
