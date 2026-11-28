"""Read-only exact-unit observations through the pinned systemd user bus."""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import fcntl
import hashlib
import json
import os
import re
import secrets
import socket
import stat
import struct
from datetime import UTC, datetime
from typing import Any, cast

from agent_harness.providers.codex.manager_context import (
    ManagerContextUnavailableError,
    PinnedManagerAnchor,
)
from agent_harness.providers.codex.process_use import (
    CodexProcessUseIntentV2,
    QuotaObservationProcessUseIntentV2,
    TaskAttemptProcessUseIntentV2,
    UnitAbsentObservation,
    UnitObservation,
    UnitPresentActiveObservation,
    UnitPresentStoppedObservation,
    UnitPresentStoppedPrunedObservation,
    expected_unit_description,
    validate_process_use_intent,
)
from agent_harness.providers.codex.recovery_capsule import (
    MAX_EXECUTABLE_BYTES,
    RecoveryCapsuleV2,
    attest_manager_root_identity,
    capsule_sha256,
    verify_capsule_physical_identities,
)
from agent_harness.state.invocations import ProviderProcessUseIntent

MAX_BUSCTL_OUTPUT_BYTES = 64 * 1024
MAX_NOTIFY_BYTES = 4096
QUERY_TIMEOUT_SECONDS = 5.0
_SEALS = 0x0001 | 0x0002 | 0x0004 | 0x0008
_F_ADD_SEALS = 1033
_F_GET_SEALS = 1034
_BUS_ERROR_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+$")


class ExactUnitObservationError(RuntimeError):
    """A safe exact-unit observation could not be established."""


def _fail(message: str, error: BaseException | None = None) -> ExactUnitObservationError:
    result = ExactUnitObservationError(message)
    if error is not None:
        result.__cause__ = error
    return result


def _snapshot_fd() -> int:
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        create = libc.memfd_create
        create.argtypes = (ctypes.c_char_p, ctypes.c_uint)
        create.restype = ctypes.c_int
        fd = cast(int, create(b"agent-harness-busctl", 0x0001 | 0x0002))
    except (AttributeError, OSError) as error:
        raise _fail("immutable busctl snapshots are unavailable", error)
    if fd < 0:
        raise _fail("immutable busctl snapshots are unavailable", OSError(ctypes.get_errno()))
    return fd


def _open_busctl(capsule: RecoveryCapsuleV2) -> int:
    item = next((entry for entry in capsule.executables if entry.name == "busctl"), None)
    if item is None:
        raise _fail("capsule has no pinned busctl")
    expected = item.identity.physical
    try:
        source = os.open(
            expected.path,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | getattr(os, "O_NONBLOCK", 0),
        )
        snapshot = _snapshot_fd()
    except (OSError, ExactUnitObservationError) as error:
        if "source" in locals():
            with contextlib.suppress(OSError):
                os.close(source)
        raise _fail("cannot open the pinned busctl", error)
    try:
        before = os.fstat(source)
        identity = (before.st_dev, before.st_ino, before.st_uid, stat.S_IMODE(before.st_mode))
        if (
            not stat.S_ISREG(before.st_mode)
            or identity
            != (
                expected.device,
                expected.inode,
                expected.owner_uid,
                expected.mode,
            )
            or before.st_size > MAX_EXECUTABLE_BYTES
        ):
            raise _fail("pinned busctl physical identity is invalid")
        signature = hashlib.sha256()
        total = 0
        while True:
            chunk = os.read(source, min(1024 * 1024, MAX_EXECUTABLE_BYTES + 1 - total))
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_EXECUTABLE_BYTES:
                raise _fail("pinned busctl exceeds the supported size")
            signature.update(chunk)
            view = memoryview(chunk)
            while view:
                written = os.write(snapshot, view)
                if written <= 0:
                    raise _fail("cannot write immutable busctl snapshot")
                view = view[written:]
        after = os.fstat(source)
        if (
            identity != (after.st_dev, after.st_ino, after.st_uid, stat.S_IMODE(after.st_mode))
            or (before.st_size, before.st_mtime_ns, before.st_ctime_ns)
            != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
            or total != before.st_size
            or signature.hexdigest() != item.identity.sha256
        ):
            raise _fail("pinned busctl content or identity changed")
        named = os.stat(expected.path, follow_symlinks=False)
        if (named.st_dev, named.st_ino, named.st_uid, stat.S_IMODE(named.st_mode)) != identity:
            raise _fail("busctl path was replaced after opening")
        os.fchmod(snapshot, stat.S_IMODE(before.st_mode))
        fcntl.fcntl(snapshot, _F_ADD_SEALS, _SEALS)
        if fcntl.fcntl(snapshot, _F_GET_SEALS) & _SEALS != _SEALS:
            raise _fail("busctl snapshot could not be sealed")
        digest = hashlib.sha256()
        copied = 0
        while copied < total:
            data = os.pread(snapshot, min(1024 * 1024, total - copied), copied)
            if not data:
                break
            digest.update(data)
            copied += len(data)
        if copied != total or digest.hexdigest() != item.identity.sha256:
            raise _fail("sealed busctl snapshot digest mismatch")
        os.close(source)
        return snapshot
    except BaseException:
        os.close(snapshot)
        with contextlib.suppress(OSError):
            os.close(source)
        raise


def _notification_socket() -> tuple[socket.socket, str]:
    endpoint = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM | socket.SOCK_CLOEXEC)
    endpoint.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
    address = "\0agent-harness-" + secrets.token_hex(16)
    try:
        endpoint.bind(address)
    except OSError as error:
        endpoint.close()
        raise _fail("cannot bind private busctl notification endpoint", error)
    endpoint.setblocking(False)
    return endpoint, "@" + address[1:]


_NOTIFY_DECIMAL = re.compile(r"^(?:0|[1-9][0-9]{0,3})$")


def _read_notification(
    endpoint: socket.socket, child_pid: int, exit_status: int | None = None
) -> str | None:
    """Read the child's sd_notify datagrams and return its single BUSERROR name, if any.

    systemd 259 busctl also reports `ERRNO=` and `EXIT_STATUS=` on exit. Those two keys are
    accepted only as bounded decimals, at most once each, and `EXIT_STATUS` must equal the observed
    process exit status when it is supplied; every other key remains a refusal.
    """
    notifications: list[str] = []
    errno_values: list[int] = []
    exit_values: list[int] = []
    while True:
        try:
            payload, ancillary, flags, _address = endpoint.recvmsg(
                MAX_NOTIFY_BYTES + 1, socket.CMSG_SPACE(struct.calcsize("3i"))
            )
        except BlockingIOError:
            break
        except OSError as error:
            raise _fail("cannot receive busctl notification", error)
        if flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC) or len(payload) > MAX_NOTIFY_BYTES:
            raise _fail("busctl notification was truncated")
        credentials = [
            struct.unpack("3i", data[: struct.calcsize("3i")])
            for level, kind, data in ancillary
            if level == socket.SOL_SOCKET and kind == socket.SCM_CREDENTIALS
        ]
        if len(credentials) != 1 or credentials[0][0] != child_pid:
            raise _fail("busctl notification sender is not the exact child")
        try:
            text = payload.decode("ascii")
        except UnicodeDecodeError as error:
            raise _fail("busctl notification is malformed", error)
        entries = text.split("\n")
        if not entries or any(
            not entry.startswith(("BUSERROR=", "ERRNO=", "EXIT_STATUS=")) for entry in entries
        ):
            raise _fail("busctl sent an unexpected notification")
        names: list[str] = []
        for entry in entries:
            key, _separator, value = entry.partition("=")
            if key == "BUSERROR":
                names.append(value)
            elif not _NOTIFY_DECIMAL.fullmatch(value):
                raise _fail("busctl sent a malformed numeric notification")
            elif key == "ERRNO":
                errno_values.append(int(value))
            else:
                exit_values.append(int(value))
        if any(len(name) > 255 or not _BUS_ERROR_NAME.fullmatch(name) for name in names):
            raise _fail("busctl sent a malformed BUSERROR name")
        notifications.extend(names)
    if len(notifications) > 1 or (notifications and not notifications[0]):
        raise _fail("busctl sent duplicate or malformed BUSERROR notifications")
    if len(errno_values) > 1 or len(exit_values) > 1:
        raise _fail("busctl sent duplicate numeric notifications")
    if exit_status is not None and exit_values and exit_values[0] != exit_status:
        raise _fail("busctl EXIT_STATUS notification differs from the process exit status")
    return notifications[0] if notifications else None


async def _read_limited(reader: asyncio.StreamReader, limit: int) -> bytes:
    result = bytearray()
    while True:
        chunk = await reader.read(min(4096, limit + 1 - len(result)))
        if not chunk:
            return bytes(result)
        result.extend(chunk)
        if len(result) > limit:
            raise _fail("busctl output exceeds the supported size")


async def _cleanup_child(
    process: asyncio.subprocess.Process,
    output_tasks: tuple[asyncio.Task[bytes], asyncio.Task[bytes]],
    endpoint: socket.socket,
) -> None:
    try:
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
    finally:
        for task in output_tasks:
            if not task.done():
                task.cancel()
        try:
            await asyncio.gather(*output_tasks, return_exceptions=True)
        finally:
            try:
                assert process.stdout is not None and process.stderr is not None
                await asyncio.gather(
                    process.wait(),
                    _discard_output(process.stdout),
                    _discard_output(process.stderr),
                )
            finally:
                endpoint.close()


async def _discard_output(reader: asyncio.StreamReader) -> None:
    while await reader.read(8192):
        pass


async def _await_cleanup(cleanup_task: asyncio.Task[None]) -> bool:
    """Finish one retained cleanup task despite repeated caller cancellation."""
    cancelled_again = False
    while True:
        try:
            await asyncio.shield(cleanup_task)
            return cancelled_again
        except asyncio.CancelledError:
            if cleanup_task.cancelled():
                raise
            cancelled_again = True


async def _invoke(
    fd: int, capsule: RecoveryCapsuleV2, command: tuple[str, ...]
) -> tuple[bytes, str | None]:
    endpoint, notify_socket = _notification_socket()
    argv = (
        f"/proc/self/fd/{fd}",
        "--no-pager",
        "--user",
        "--json=short",
        "--auto-start=no",
        "--allow-interactive-authorization=no",
        "--expect-reply=yes",
        f"--timeout={QUERY_TIMEOUT_SECONDS}",
        "call",
        *command,
    )
    env = {
        "XDG_RUNTIME_DIR": capsule.runtime_dir.path,
        "LC_ALL": "C",
        "NOTIFY_SOCKET": notify_socket,
    }
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            pass_fds=(fd,),
            limit=MAX_BUSCTL_OUTPUT_BYTES + 1,
        )
    except (OSError, ValueError) as error:
        endpoint.close()
        raise _fail("pinned busctl query could not start", error)
    assert process.stdout is not None and process.stderr is not None
    out_task = asyncio.create_task(_read_limited(process.stdout, MAX_BUSCTL_OUTPUT_BYTES))
    err_task = asyncio.create_task(_read_limited(process.stderr, MAX_BUSCTL_OUTPUT_BYTES))
    try:
        async with asyncio.timeout(QUERY_TIMEOUT_SECONDS + 1):
            stdout, _stderr = await asyncio.gather(out_task, err_task)
            code = await process.wait()
    except BaseException as error:
        cleanup_task = asyncio.create_task(_cleanup_child(process, (out_task, err_task), endpoint))
        cancelled_during_cleanup = await _await_cleanup(cleanup_task)
        if isinstance(error, asyncio.CancelledError):
            raise
        if cancelled_during_cleanup:
            raise asyncio.CancelledError from error
        raise _fail("pinned busctl query timed out or failed", error)
    try:
        bus_error = _read_notification(endpoint, process.pid, code)
    finally:
        endpoint.close()
    if code != 0:
        if code == 1 and bus_error:
            return stdout, bus_error
        raise _fail("pinned busctl returned a nonzero status")
    if bus_error is not None:
        raise _fail("successful busctl reply carried a BUSERROR")
    return stdout, None


def _json(payload: bytes) -> Any:
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    try:
        return json.loads(payload.decode("utf-8"), object_pairs_hook=unique)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        raise _fail("busctl returned malformed typed JSON", error)


def _typed(payload: bytes, signature: str, count: int) -> list[Any]:
    message = _json(payload)
    if (
        not isinstance(message, dict)
        or set(message) != {"type", "data"}
        or message.get("type") != signature
    ):
        raise _fail("busctl reply has an unexpected D-Bus signature")
    values = message.get("data")
    if not isinstance(values, list) or len(values) != count:
        raise _fail("busctl reply has unexpected D-Bus cardinality")
    return values


def _property(payload: bytes, signature: str) -> Any:
    value = _json(payload)
    if not isinstance(value, dict) or set(value) != {"type", "data"} or value.get("type") != "v":
        raise _fail("Properties.Get reply is not exactly one D-Bus variant")
    variants = value["data"]
    if not isinstance(variants, list) or len(variants) != 1:
        raise _fail("Properties.Get reply has unexpected variant cardinality")
    variant = variants[0]
    if (
        not isinstance(variant, dict)
        or set(variant) != {"type", "data"}
        or variant.get("type") != signature
    ):
        raise _fail("Properties.Get variant has an unexpected D-Bus signature")
    return variant["data"]


def _unit_object_path(unit_name: str) -> str:
    """Encode the exact systemd bus-label form for one unit name."""
    escaped = "".join(
        char
        if char.isascii() and (char.isalpha() or (index > 0 and char.isdigit()))
        else f"_{ord(char):02x}"
        for index, char in enumerate(unit_name)
    )
    return f"/org/freedesktop/systemd1/unit/{escaped}"


async def observe_exact_unit(
    intent: CodexProcessUseIntentV2,
    parent: ProviderProcessUseIntent,
    capsule: RecoveryCapsuleV2,
    anchor: PinnedManagerAnchor,
) -> UnitObservation:
    """Observe only the intent's exact user unit while a validated manager anchor is held."""
    if (
        type(intent) not in (TaskAttemptProcessUseIntentV2, QuotaObservationProcessUseIntentV2)
        or type(capsule) is not RecoveryCapsuleV2
        or type(anchor) is not PinnedManagerAnchor
    ):
        raise _fail("exact-unit observation requires concrete V2 contracts and anchor")
    checked = validate_process_use_intent(intent, parent, capsule)
    if capsule.observer_protocol != "busctl-exact-user-unit-v1":
        raise _fail("unsupported exact-unit observer protocol")
    attested_root = anchor.before.manager_control_group_root_identity
    accepted_root = attest_manager_root_identity(
        attested_root,
        checked.manager_control_group_root_identity,
        stored_boot_id=anchor._manager_root_stored_boot_id,
        current_boot_id=anchor._manager_root_current_boot_id,
    )
    if (
        anchor.before.manager_control_group != checked.manager_control_group_root
        or accepted_root != attested_root
        or anchor.before.user_service_unit_name != f"user@{capsule.runtime_uid}.service"
        or anchor.capsule_digest != capsule_sha256(capsule)
    ):
        raise _fail("manager anchor does not match the process-use locator")
    verify_capsule_physical_identities(
        capsule,
        stored_boot_id=anchor._manager_root_stored_boot_id,
        current_boot_id=anchor._manager_root_current_boot_id,
    )
    fd = _open_busctl(capsule)
    try:
        await anchor.revalidate()
        output, error_name = await _invoke(
            fd,
            capsule,
            (
                "org.freedesktop.systemd1",
                "/org/freedesktop/systemd1",
                "org.freedesktop.systemd1.Manager",
                "GetUnit",
                "s",
                checked.unit_name,
            ),
        )
        if error_name is not None:
            if error_name != "org.freedesktop.systemd1.NoSuchUnit":
                raise _fail("exact GetUnit call returned an unexpected D-Bus error")
            await anchor.revalidate()
            return UnitAbsentObservation(
                status="ABSENT",
                unit_name=checked.unit_name,
                load_state="not-found",
                observed_at=datetime.now(UTC),
            )
        paths = _typed(output, "o", 1)
        path = paths[0]
        if type(path) is not str or path != _unit_object_path(checked.unit_name):
            raise _fail("GetUnit returned an unexpected object path")
        # systemd 259 exposes Slice and ControlGroup only on the Scope interface of a scope unit;
        # the exact units observed here are always scopes.
        signatures = {
            "Id": ("org.freedesktop.systemd1.Unit", "s"),
            "Description": ("org.freedesktop.systemd1.Unit", "s"),
            "Slice": ("org.freedesktop.systemd1.Scope", "s"),
            "InvocationID": ("org.freedesktop.systemd1.Unit", "ay"),
            "LoadState": ("org.freedesktop.systemd1.Unit", "s"),
            "ActiveState": ("org.freedesktop.systemd1.Unit", "s"),
            "SubState": ("org.freedesktop.systemd1.Unit", "s"),
            "Job": ("org.freedesktop.systemd1.Unit", "(uo)"),
            "ControlGroup": ("org.freedesktop.systemd1.Scope", "s"),
        }
        properties: dict[str, Any] = {}
        for name, (interface, signature) in signatures.items():
            output, error_name = await _invoke(
                fd,
                capsule,
                (
                    "org.freedesktop.systemd1",
                    path,
                    "org.freedesktop.DBus.Properties",
                    "Get",
                    "ss",
                    interface,
                    name,
                ),
            )
            if error_name is not None:
                raise _fail("unit property query returned a D-Bus error")
            properties[name] = _property(output, signature)
        invocation = properties["InvocationID"]
        if (
            type(invocation) is not list
            or len(invocation) != 16
            or any(type(byte) is not int or not 0 <= byte <= 255 for byte in invocation)
        ):
            raise _fail("InvocationID is not exactly sixteen D-Bus bytes")
        invocation = bytes(invocation).hex()
        job = properties["Job"]
        if not isinstance(job, list) or len(job) != 2 or type(job[0]) is not int or job != [0, "/"]:
            raise _fail("unit Job property is not the zero job tuple")
        common = {
            "unit_id": properties["Id"],
            "unit_name": checked.unit_name,
            "description": properties["Description"],
            "slice": properties["Slice"],
            "invocation_id": invocation,
            "load_state": properties["LoadState"],
            "active_state": properties["ActiveState"],
            "sub_state": properties["SubState"],
            "job_id": job[0],
            "job_path": job[1],
            "observed_at": datetime.now(UTC),
        }
        if (
            properties["Description"]
            != expected_unit_description(
                checked.process_use_id, checked.launch_token, checked.capsule_digest
            )
            or properties["Slice"] != "codex.slice"
        ):
            raise _fail("unit description or slice does not match the intent")
        control_group = properties["ControlGroup"]
        if type(control_group) is not str:
            raise _fail("unit ControlGroup has the wrong type")
        await anchor.revalidate()
        if common["active_state"] == "active" and common["sub_state"] == "running":
            if control_group != checked.expected_control_group:
                raise _fail("active unit ControlGroup does not match the exact locator")
            return UnitPresentActiveObservation.model_validate(
                {
                    **common,
                    "status": "PRESENT_ACTIVE",
                    "control_group": control_group,
                }
            )
        if control_group == "":
            return UnitPresentStoppedPrunedObservation.model_validate(
                {**common, "status": "PRESENT_STOPPED_PRUNED", "control_group": ""}
            )
        if control_group != checked.expected_control_group:
            raise _fail("unit ControlGroup does not match the exact locator")
        return UnitPresentStoppedObservation.model_validate(
            {**common, "status": "PRESENT_STOPPED", "control_group": control_group}
        )
    except (ManagerContextUnavailableError, ExactUnitObservationError):
        raise
    except Exception as error:
        raise _fail("exact unit properties failed strict validation", error)
    finally:
        os.close(fd)
