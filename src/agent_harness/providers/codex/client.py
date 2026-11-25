"""Async JSON-RPC client for an owned or externally managed app-server.

Owned mode starts one child from an explicit `LaunchSpec` and contains it on close. Externally
managed mode receives only stdio endpoints, owns the protocol session, and cannot establish
process containment. Both modes perform the `initialize` handshake, correlate calls, stream
notifications through a bounded buffer, and answer server requests through an injected handler
(never auto-accepting). Neither reads ambient environment or resolves an executable through PATH.
See docs/CODEX_APP_SERVER_CLIENT.md.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.metadata
import inspect
import json
import logging
import os
import signal
from collections import deque
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType, TracebackType
from typing import Any, Protocol, TypeVar, cast

from agent_harness.providers.codex.jsonrpc import (
    DEFAULT_MAX_LINE_BYTES,
    JsonRpcError,
    JsonRpcErrorResponse,
    JsonRpcId,
    JsonRpcMessage,
    JsonRpcNotification,
    JsonRpcProtocolError,
    JsonRpcRequest,
    JsonRpcResponse,
    decode_line,
    dump_params,
    encode_error,
    encode_notification_text,
    encode_request_text,
    encode_result,
)
from agent_harness.providers.codex.launch import (
    LaunchBoundaryUnavailableError,
    ScopeLaunch,
    spawn_scoped,
    stop_unit_and_prove_empty,
)

logger = logging.getLogger(__name__)
CloseResultT = TypeVar("CloseResultT", covariant=True)

# Standard JSON-RPC error codes used for answers the client itself produces.
_METHOD_NOT_FOUND = -32601
_INTERNAL_ERROR = -32603

# Server-to-client request methods of the vendored generated schema (ServerRequest.json).
# A request with any other method is answered with a JSON-RPC error and never reaches the handler.
SERVER_REQUEST_METHODS = frozenset(
    {
        "item/commandExecution/requestApproval",
        "item/fileChange/requestApproval",
        "item/tool/requestUserInput",
        "mcpServer/elicitation/request",
        "item/permissions/requestApproval",
        "item/tool/call",
        "account/chatgptAuthTokens/refresh",
        "attestation/generate",
        "currentTime/read",
        "applyPatchApproval",
        "execCommandApproval",
    }
)

_LEGACY_DENIED = {"denied": {"rejection": "declined by harness"}}

# Result that denies the request, per the response schema of each method. Methods absent from
# this table have no decline form and are answered with a JSON-RPC error instead.
DECLINE_RESULTS: Mapping[str, Mapping[str, Any]] = MappingProxyType(
    {
        "item/commandExecution/requestApproval": {"decision": "decline"},
        "item/fileChange/requestApproval": {"decision": "decline"},
        "applyPatchApproval": {"decision": _LEGACY_DENIED},
        "execCommandApproval": {"decision": _LEGACY_DENIED},
        "item/permissions/requestApproval": {"permissions": {}},
        "mcpServer/elicitation/request": {"action": "decline"},
    }
)


class AppServerError(Exception):
    """Base class of every error raised by the client."""


class LaunchError(AppServerError):
    """The process could not be started."""


class LaunchBoundaryError(AppServerError, LaunchBoundaryUnavailableError):
    """The owned process boundary (systemd user scope) could not be created.

    Not a provider failure: no provider code ran under the boundary and live execution must be
    refused (code LAUNCH_BOUNDARY_UNAVAILABLE).
    """

    def __init__(self, cause: LaunchBoundaryUnavailableError) -> None:
        LaunchBoundaryUnavailableError.__init__(self, str(cause), contained=cause.contained)


class HandshakeError(AppServerError):
    """The initialize handshake failed."""


class AppServerStateError(AppServerError):
    """An operation was attempted in a state that does not allow it."""


class ClientClosedError(AppServerError):
    """The client was closed; no further calls are possible."""


class ProcessExitedError(AppServerError):
    """The child process (or its stdout) went away.

    exit_code is the child's return code (negative for a signal) or None when stdout closed
    while the child kept running. stderr_tail is bounded child output, kept out of str().
    """

    def __init__(self, exit_code: int | None, stderr_tail: str) -> None:
        super().__init__(f"app-server process exited (exit code {exit_code})")
        self.exit_code = exit_code
        self.stderr_tail = stderr_tail


class ProtocolViolationError(AppServerError):
    """Invalid framing/JSON, an oversize line or an unknown response id."""


class TransportError(AppServerError):
    """Writing to the child failed for a reason other than a known exit."""


class ResourceLimitError(AppServerError):
    """A bounded resource was exhausted; the client fails closed."""


class NotificationOverflowError(ResourceLimitError):
    """The notification consumer fell behind the configured bound."""


class CallTimeoutError(AppServerError):
    """A call received no response in time. The late response, if any, is ignored."""

    def __init__(self, method: str, timeout: float) -> None:
        super().__init__(f"call {method!r} timed out after {timeout} s")
        self.method = method
        self.timeout = timeout


class PolicyDeniedError(AppServerError):
    """check_outgoing refused a call or notification; nothing was written."""

    def __init__(self, method: str, reason: str) -> None:
        super().__init__(f"outgoing {method!r} denied: {reason}")
        self.method = method
        self.reason = reason


class OutgoingDecision(Protocol):
    """Structural result of an outgoing check (satisfied by any object with these members)."""

    @property
    def allowed(self) -> bool: ...

    @property
    def reason(self) -> str: ...


@dataclass(frozen=True)
class OutgoingVerdict:
    """Plain implementation of OutgoingDecision."""

    allowed: bool
    reason: str = ""


class OutgoingCheck(Protocol):
    """Decides whether one outgoing client request or notification may be written.

    May be synchronous or asynchronous. Anything other than a decision whose `allowed` is
    exactly True (including an exception) denies the call.
    """

    def __call__(
        self, method: str, params: Any
    ) -> OutgoingDecision | Awaitable[OutgoingDecision]: ...


ServerRequestHandler = Callable[[JsonRpcRequest], Awaitable[Any]]
"""Answers a server request with its JSON result; a None result counts as a failure."""


@dataclass(frozen=True, eq=False)
class LaunchSpec:
    """Immutable, caller-built process description. Nothing is inherited or resolved."""

    argv: tuple[str, ...]
    env: Mapping[str, str] = field(repr=False)
    cwd: str
    # Opt-in owned boundary: a systemd user scope holding the profile lock descriptor. Never
    # derived from the environment; None launches the child directly (no boundary).
    scope: ScopeLaunch | None = None

    def __post_init__(self) -> None:
        argv = tuple(self.argv)
        if not argv or not all(isinstance(arg, str) and "\0" not in arg for arg in argv):
            raise ValueError("argv must be a non-empty tuple of NUL-free strings")
        if not os.path.isabs(argv[0]):
            raise ValueError("argv[0] must be an absolute path")
        if not isinstance(self.cwd, str) or not os.path.isabs(self.cwd) or "\0" in self.cwd:
            raise ValueError("cwd must be an absolute path")
        env = dict(self.env)
        for key, value in env.items():
            if (
                not isinstance(key, str)
                or not isinstance(value, str)
                or not key
                or "=" in key
                or "\0" in key
                or "\0" in value
            ):
                raise ValueError("env must map valid names to strings")
        object.__setattr__(self, "argv", argv)
        object.__setattr__(self, "env", MappingProxyType(env))


class AppServerStdin:
    """Write-only stdin capability without access to its underlying transport."""

    __slots__ = ("__writer",)

    def __init__(self, writer: asyncio.StreamWriter) -> None:
        self.__writer = writer

    def write(self, data: bytes) -> None:
        self.__writer.write(data)

    async def drain(self) -> None:
        await self.__writer.drain()


class AppServerReader:
    """Read-only stream capability without access to its underlying transport."""

    __slots__ = ("__reader",)

    def __init__(self, reader: asyncio.StreamReader) -> None:
        self.__reader = reader

    async def read(self, size: int = -1) -> bytes:
        return await self.__reader.read(size)

    async def readline(self) -> bytes:
        return await self.__reader.readline()


class _SessionJoinAuthority:
    __slots__ = ("_claimed",)

    def __init__(self) -> None:
        self._claimed = False

    def claim(self) -> _SessionJoinAuthority:
        if self._claimed:
            raise AppServerStateError("external stdio streams already belong to a session")
        self._claimed = True
        return self


class ExternalAppServerJoinReceipt:
    """Capability returned only after one external session's private tasks have joined."""

    __slots__ = ("__authority", "__stream_identity")

    def __init__(
        self,
        authority: _SessionJoinAuthority,
        stream_identity: object,
        *,
        _seal: object,
    ) -> None:
        if _seal is not _EXTERNAL_JOIN_RECEIPT_SEAL:
            raise TypeError("session join receipts are issued by ExternalAppServerClient")
        self.__authority = authority
        self.__stream_identity = stream_identity

    def _matches(self, streams: AppServerStreams) -> bool:
        return bool(
            self.__authority is streams._join_authority
            and self.__stream_identity is streams._stream_identity
        )


_EXTERNAL_JOIN_RECEIPT_SEAL = object()


@dataclass(frozen=True)
class AppServerStreams:
    """Restricted stdio endpoints supplied by an external process supervisor."""

    stdin: AppServerStdin
    stdout: AppServerReader
    stderr: AppServerReader
    _join_authority: _SessionJoinAuthority = field(
        default_factory=_SessionJoinAuthority, repr=False, compare=False
    )
    _stream_identity: object = field(default_factory=object, init=False, repr=False, compare=False)

    @classmethod
    def from_asyncio_streams(
        cls,
        stdin: asyncio.StreamWriter,
        stdout: asyncio.StreamReader,
        stderr: asyncio.StreamReader,
    ) -> AppServerStreams:
        """Wrap parent-owned asyncio streams as protocol-only capabilities."""
        return cls(AppServerStdin(stdin), AppServerReader(stdout), AppServerReader(stderr))


def external_session_join_receipt_matches(
    streams: AppServerStreams, receipt: ExternalAppServerJoinReceipt
) -> bool:
    """Check that receipt came from the one session claimed on these exact streams."""
    return bool(
        type(streams) is AppServerStreams
        and type(receipt) is ExternalAppServerJoinReceipt
        and receipt._matches(streams)
    )


class _StdinEndpoint(Protocol):
    def write(self, data: bytes) -> None: ...

    async def drain(self) -> None: ...


class _ReadEndpoint(Protocol):
    async def read(self, size: int = -1) -> bytes: ...

    async def readline(self) -> bytes: ...


@dataclass(frozen=True)
class ClientLimits:
    """Resource and time bounds. Seconds unless stated."""

    max_line_bytes: int = DEFAULT_MAX_LINE_BYTES
    stderr_ring_bytes: int = 64 * 1024
    max_buffered_notifications: int = 1024
    max_pending_calls: int = 256
    max_abandoned_calls: int = 1024
    max_concurrent_server_requests: int = 32
    default_call_timeout: float = 30.0
    handshake_timeout: float = 30.0
    server_request_timeout: float = 60.0
    # close(): wait this long for the child to exit after stdin is closed, then SIGTERM the
    # process group, wait term_wait, then SIGKILL the group and wait kill_wait.
    close_grace: float = 5.0
    term_wait: float = 5.0
    kill_wait: float = 5.0
    # After the child exits (or stdout closes), how long to let the reader/stderr finish.
    exit_drain: float = 0.5

    def __post_init__(self) -> None:
        for name, value in vars(self).items():
            if value <= 0:
                raise ValueError(f"{name} must be positive")


class ClientState(Enum):
    NEW = "new"
    STARTING = "starting"
    READY = "ready"
    CLOSED = "closed"


@dataclass(frozen=True)
class TerminationReport:
    """What teardown observed. group_gone False means containment is UNKNOWN.

    For a scoped launch group_gone means exactly "the scope cgroup is empty" (the unit was
    stopped and its cgroup observed empty or removed); scope_unit names the unit. Without a
    scope it means the process group has no live member.
    """

    exit_code: int | None
    escalated_term: bool
    escalated_kill: bool
    group_gone: bool
    scope_unit: str | None = None


class NotificationStream:
    """Single-consumer async iterator over buffered server notifications.

    Buffered items are delivered first. Then it ends (caller-requested close) or raises the
    failure that closed the client. Cancelling `__anext__` does not end the stream.
    """

    def __init__(self, client: AppServerClient[Any]) -> None:
        self._client = client

    def __aiter__(self) -> NotificationStream:
        return self

    async def __anext__(self) -> JsonRpcNotification:
        return await self._client._next_notification()


def _default_client_version() -> str:
    try:
        return importlib.metadata.version("agent-harness")
    except importlib.metadata.PackageNotFoundError:
        return "0.0.0"


def _live_group_members(pgid: int) -> bool:
    """True when a non-zombie process still belongs to the process group."""
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        entries = os.listdir("/proc")
    except OSError:
        return True
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/stat", "rb") as stat_file:
                raw = stat_file.read()
        except OSError:
            continue
        # "pid (comm) state ppid pgrp ..." - comm may contain spaces and parentheses.
        fields = raw[raw.rfind(b")") + 2 :].split()
        if len(fields) >= 3 and fields[2] == str(pgid).encode() and fields[0] != b"Z":
            return True
    return False


class AppServerClient[CloseResultT]:
    """One `codex app-server` child driven over newline-delimited JSON-RPC on stdio."""

    def __init__(
        self,
        spec: LaunchSpec | None,
        *,
        check_outgoing: OutgoingCheck,
        streams: AppServerStreams | None = None,
        server_request_handler: ServerRequestHandler | None = None,
        limits: ClientLimits | None = None,
        client_version: str | None = None,
        experimental_api: bool = False,
    ) -> None:
        if (spec is None) == (streams is None):
            raise ValueError("provide exactly one of spec or externally managed streams")
        if streams is not None:
            if type(streams) is not AppServerStreams:
                raise AppServerStateError(
                    "external client requires exact restricted AppServerStreams"
                )
            if type(self) is not ExternalAppServerClient:
                raise AppServerStateError(
                    "externally managed streams require ExternalAppServerClient"
                )
        if type(experimental_api) is not bool:
            raise ValueError("experimental_api must be a bool")
        self._spec = spec
        self._streams = streams
        self._externally_managed = streams is not None
        self._stream_identity = None if streams is None else streams._stream_identity
        self._check_outgoing = check_outgoing
        self._handler = server_request_handler
        self._limits = limits if limits is not None else ClientLimits()
        self._client_version = client_version or _default_client_version()
        self._experimental_api = experimental_api

        self._state = ClientState.NEW
        self._process: asyncio.subprocess.Process | None = None
        self._stdin: _StdinEndpoint | None = None
        self._write_lock = asyncio.Lock()
        self._next_id = 1
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._abandoned: set[int] = set()
        self._notifications: deque[JsonRpcNotification] = deque()
        self._notification_event = asyncio.Event()
        self._notification_stream = NotificationStream(self)
        self._stderr = bytearray()
        self._failure: AppServerError | None = None
        self._closed_by_caller = False
        self._failed = asyncio.Event()
        self._server_tasks: set[asyncio.Task[None]] = set()
        self._tasks: list[asyncio.Task[None]] = []
        self._teardown_task: asyncio.Task[TerminationReport] | None = None
        self._external_teardown_task: asyncio.Task[None] | None = None
        self._external_cleanup_initiator: asyncio.Task[Any] | None = None
        self._termination: TerminationReport | None = None
        self._initialize_result: Mapping[str, Any] | None = None
        self._session_authority = None if streams is None else streams._join_authority.claim()

    # ---- public state -------------------------------------------------------------------

    @property
    def state(self) -> ClientState:
        return self._state

    @property
    def pid(self) -> int | None:
        return self._process.pid if self._process is not None else None

    @property
    def failure(self) -> AppServerError | None:
        """The first failure or close reason; None while the client is healthy."""
        return self._failure

    @property
    def termination(self) -> TerminationReport | None:
        """Set once teardown finished."""
        return self._termination

    @property
    def initialize_result(self) -> Mapping[str, Any] | None:
        return self._initialize_result

    @property
    def notifications(self) -> NotificationStream:
        return self._notification_stream

    def stderr_tail(self) -> str:
        """Bounded tail of child stderr. May contain provider output; never log it."""
        return bytes(self._stderr).decode("utf-8", errors="replace")

    async def wait_closed(self) -> AppServerError:
        """Wait until the client failed or was closed and return the reason."""
        await self._failed.wait()
        assert self._failure is not None
        return self._failure

    # ---- lifecycle ----------------------------------------------------------------------

    async def __aenter__(self) -> AppServerClient[CloseResultT]:
        await self.start()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()

    @classmethod
    def from_streams(
        cls,
        streams: AppServerStreams,
        *,
        check_outgoing: OutgoingCheck,
        server_request_handler: ServerRequestHandler | None = None,
        limits: ClientLimits | None = None,
        client_version: str | None = None,
        experimental_api: bool = False,
    ) -> ExternalAppServerClient:
        """Create a protocol session over endpoints owned by an external supervisor."""
        return ExternalAppServerClient(
            streams,
            check_outgoing=check_outgoing,
            server_request_handler=server_request_handler,
            limits=limits,
            client_version=client_version,
            experimental_api=experimental_api,
        )

    async def start(self) -> Mapping[str, Any]:
        """Start the protocol session and complete initialize; return its result.

        Owned mode spawns and contains the child. Externally managed mode only attaches to
        supplied streams; process containment remains the supervisor's responsibility.
        """
        if self._state is not ClientState.NEW:
            raise AppServerStateError("client already started")
        self._state = ClientState.STARTING
        if self._streams is not None:
            self._stdin = self._streams.stdin
            self._start_protocol_tasks(self._streams.stdout, self._streams.stderr)
        else:
            spec = self._spec
            assert spec is not None
            try:
                if spec.scope is not None:
                    process = await spawn_scoped(
                        spec.scope,
                        spec.argv,
                        spec.env,
                        spec.cwd,
                        limit=self._limits.max_line_bytes,
                    )
                else:
                    process = await asyncio.create_subprocess_exec(
                        *spec.argv,
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                        env=dict(spec.env),
                        cwd=spec.cwd,
                        start_new_session=True,
                        limit=self._limits.max_line_bytes,
                    )
            except LaunchBoundaryUnavailableError as exc:
                boundary = LaunchBoundaryError(exc)
                self._finish(boundary)
                self._termination = TerminationReport(
                    None,
                    False,
                    False,
                    exc.contained,
                    spec.scope.unit_full if spec.scope else None,
                )
                raise boundary from exc
            except (OSError, ValueError) as exc:
                error = LaunchError(f"could not start app-server: {type(exc).__name__}")
                self._finish(error)
                self._termination = TerminationReport(None, False, False, True)
                raise error from exc
            except asyncio.CancelledError:
                self._finish(ClientClosedError("start cancelled during spawn"))
                self._termination = TerminationReport(None, False, False, False)
                raise
            assert process.stdin is not None
            assert process.stdout is not None
            assert process.stderr is not None
            self._process = process
            self._stdin = process.stdin
            self._start_protocol_tasks(process.stdout, process.stderr, watch_process=True)
        try:
            result = await self._checked_request(
                "initialize",
                {
                    "clientInfo": {"name": "agent-harness", "version": self._client_version},
                    "capabilities": {"experimentalApi": self._experimental_api},
                },
                self._limits.handshake_timeout,
                handshake=True,
            )
            if not isinstance(result, dict):
                raise HandshakeError("initialize result is not an object")
            await self._checked_notify(
                "initialized", None, self._limits.handshake_timeout, handshake=True
            )
            if self._failure is not None:
                raise self._failure
            self._initialize_result = MappingProxyType(result)
            self._state = ClientState.READY
            return self._initialize_result
        except BaseException as exc:
            failure: AppServerError
            if isinstance(exc, asyncio.CancelledError):
                failure = ClientClosedError("start cancelled")
            elif isinstance(exc, JsonRpcError | CallTimeoutError):
                failure = HandshakeError(f"initialize failed: {type(exc).__name__}")
            elif isinstance(exc, AppServerError):
                failure = exc
            else:
                failure = HandshakeError(f"initialize failed: {type(exc).__name__}")
            self._finish(failure)
            await self._shutdown()
            if isinstance(exc, JsonRpcError | CallTimeoutError):
                raise failure from exc
            raise

    def _start_protocol_tasks(
        self,
        stdout: _ReadEndpoint,
        stderr: _ReadEndpoint,
        *,
        watch_process: bool = False,
    ) -> None:
        loop = asyncio.get_running_loop()
        stderr_task = loop.create_task(self._stderr_loop(stderr))
        reader = loop.create_task(self._read_loop(stdout, stderr_task))
        self._tasks = [reader, stderr_task]
        if watch_process:
            self._tasks.append(loop.create_task(self._watch_process(reader, stderr_task)))

    async def close(self) -> CloseResultT:
        """Close the protocol session and, in owned mode, contain and reap the child.

        Cancellation is deferred until session cleanup completes.
        """
        if self._failure is None:
            self._closed_by_caller = True
        self._finish(ClientClosedError("client closed"))
        report = await self._shutdown()
        if report is None:
            raise AppServerStateError("externally managed session has no termination report")
        return cast(CloseResultT, report)

    # ---- calls --------------------------------------------------------------------------

    async def call(self, method: str, params: Any = None, *, timeout: float | None = None) -> Any:
        """Send one request through the outgoing check and return its result.

        Raises PolicyDeniedError (nothing written), JsonRpcError (server error response),
        CallTimeoutError, or the failure that closed the client.
        """
        effective = self._effective_timeout(timeout)
        self._require_ready()
        return await self._checked_request(method, params, effective)

    async def notify(self, method: str, params: Any = None) -> None:
        """Send one notification through the outgoing check."""
        self._require_ready()
        await self._checked_notify(method, params, self._limits.default_call_timeout)

    def _freeze(self, params: Any) -> tuple[str | None, Any]:
        """Serialize params once; the policy sees a copy decoded from exactly what is sent."""
        text = dump_params(params, max_line_bytes=self._limits.max_line_bytes)
        return text, (None if text is None else json.loads(text))

    def _check_usable(self, handshake: bool) -> None:
        if handshake:
            if self._failure is not None:
                raise self._failure
        else:
            self._require_ready()

    async def _checked_request(
        self, method: str, params: Any, timeout: float, *, handshake: bool = False
    ) -> Any:
        text, checked = self._freeze(params)
        deadline = asyncio.get_running_loop().time() + timeout
        try:
            async with asyncio.timeout_at(deadline):
                await self._authorize(method, checked)
        except TimeoutError:
            raise CallTimeoutError(method, timeout) from None
        self._check_usable(handshake)
        return await self._request(method, text, deadline, timeout)

    async def _checked_notify(
        self, method: str, params: Any, timeout: float, *, handshake: bool = False
    ) -> None:
        text, checked = self._freeze(params)
        try:
            async with asyncio.timeout(timeout):
                await self._authorize(method, checked)
                self._check_usable(handshake)
                await self._write(
                    encode_notification_text(
                        method, text, max_line_bytes=self._limits.max_line_bytes
                    )
                )
        except TimeoutError:
            raise CallTimeoutError(method, timeout) from None

    def _effective_timeout(self, timeout: float | None) -> float:
        if timeout is None:
            return self._limits.default_call_timeout
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        return timeout

    def _require_ready(self) -> None:
        if self._failure is not None:
            raise self._failure
        if self._state is not ClientState.READY:
            raise AppServerStateError("client is not ready (handshake not complete)")

    async def _authorize(self, method: str, params: Any) -> None:
        try:
            verdict = self._check_outgoing(method, params)
            if inspect.isawaitable(verdict):
                verdict = await verdict
            allowed = verdict.allowed
            reason = verdict.reason
        except Exception as exc:
            raise PolicyDeniedError(method, "policy check failed") from exc
        if allowed is not True:
            raise PolicyDeniedError(method, reason if isinstance(reason, str) else "denied")

    async def _request(
        self, method: str, params_text: str | None, deadline: float, timeout: float
    ) -> Any:
        if len(self._pending) >= self._limits.max_pending_calls:
            raise ResourceLimitError("too many pending calls")
        request_id = self._next_id
        data = encode_request_text(
            request_id, method, params_text, max_line_bytes=self._limits.max_line_bytes
        )
        self._next_id += 1
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        try:
            async with asyncio.timeout_at(deadline):
                await self._write(data)
                return await future
        except TimeoutError:
            self._abandon(request_id, future)
            raise CallTimeoutError(method, timeout) from None
        except asyncio.CancelledError:
            self._abandon(request_id, future)
            raise
        finally:
            self._pending.pop(request_id, None)

    def _abandon(self, request_id: int, future: asyncio.Future[Any]) -> None:
        """Remember an id whose caller gave up so its late response is not a violation."""
        if future.done() and not future.cancelled():
            return  # already answered or failed; nothing can arrive late
        self._abandoned.add(request_id)
        if len(self._abandoned) > self._limits.max_abandoned_calls:
            self._fail(ResourceLimitError("too many abandoned unanswered calls"))

    async def _write(self, data: bytes) -> None:
        stdin = self._stdin
        assert stdin is not None
        async with self._write_lock:
            if self._failure is not None:
                raise self._failure
            try:
                stdin.write(data)
                await stdin.drain()
            except ConnectionError:
                await self._settle_transport_failure()

    async def _settle_transport_failure(self) -> None:
        """The pipe broke: prefer the richer process-exit failure if it arrives promptly."""
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(2 * self._limits.exit_drain + 0.5):
                await self._failed.wait()
        if self._failure is None:
            self._fail(TransportError("write to app-server stdin failed"))
        assert self._failure is not None
        raise self._failure

    # ---- notifications ------------------------------------------------------------------

    async def _next_notification(self) -> JsonRpcNotification:
        while True:
            if self._notifications:
                return self._notifications.popleft()
            if self._failure is not None:
                if self._closed_by_caller:
                    raise StopAsyncIteration
                raise self._failure
            self._notification_event.clear()
            await self._notification_event.wait()

    # ---- failure and teardown -----------------------------------------------------------

    def _finish(self, failure: AppServerError) -> AppServerError:
        """Record the first failure/close reason and fail all waiters. Idempotent."""
        if self._failure is not None:
            return self._failure
        self._failure = failure
        self._state = ClientState.CLOSED
        for future in self._pending.values():
            if not future.done():
                future.set_exception(failure)
                future.exception()  # mark retrieved; the waiter re-raises it
        self._notification_event.set()
        self._failed.set()
        return failure

    def _fail(self, failure: AppServerError) -> None:
        """Fatal error from a background task: fail waiters and start teardown."""
        self._finish(failure)
        if self._process is not None:
            self._ensure_teardown()
        elif self._externally_managed:
            task = asyncio.current_task()
            initiator = (
                task
                if task is not None and (task in self._tasks or task in self._server_tasks)
                else None
            )
            self._ensure_external_teardown(initiator=initiator)

    def _ensure_teardown(self) -> asyncio.Task[TerminationReport]:
        if self._teardown_task is None:
            self._teardown_task = asyncio.get_running_loop().create_task(self._teardown())
        return self._teardown_task

    def _ensure_external_teardown(
        self, *, initiator: asyncio.Task[Any] | None = None
    ) -> asyncio.Task[None]:
        if self._external_teardown_task is None:
            self._external_cleanup_initiator = initiator
            self._external_teardown_task = asyncio.get_running_loop().create_task(
                self._close_external_streams()
            )
        return self._external_teardown_task

    async def _close_external_streams(self) -> None:
        streams = self._streams
        if streams is None:
            return
        for task in self._server_tasks:
            if not task.done() and task is not self._external_cleanup_initiator:
                task.cancel()
        for task in self._tasks:
            if not task.done() and task is not self._external_cleanup_initiator:
                task.cancel()
        tasks = [
            task
            for task in (*self._tasks, *self._server_tasks)
            if not task.done() and task is not self._external_cleanup_initiator
        ]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._streams = None
        self._stdin = None

    async def _await_external_cleanup_initiator(self) -> None:
        initiator = self._external_cleanup_initiator
        if initiator is None or initiator is asyncio.current_task():
            return
        cancelled = False
        while not initiator.done():
            try:
                await asyncio.wait({initiator})
            except asyncio.CancelledError:
                cancelled = True
        if cancelled:
            raise asyncio.CancelledError

    async def _shutdown(self) -> TerminationReport | None:
        """Await teardown to completion even if the caller is cancelled meanwhile."""
        if self._externally_managed:
            external_task = self._ensure_external_teardown()
            cancelled = False
            while not external_task.done():
                try:
                    await asyncio.shield(external_task)
                except asyncio.CancelledError:
                    cancelled = True
            if cancelled:
                raise asyncio.CancelledError
            return None
        if self._process is None:
            if self._termination is None:
                self._termination = TerminationReport(None, False, False, True)
            return self._termination
        teardown_task = self._ensure_teardown()
        cancelled = False
        while not teardown_task.done():
            try:
                await asyncio.shield(teardown_task)
            except asyncio.CancelledError:
                cancelled = True
        if cancelled:
            raise asyncio.CancelledError
        return teardown_task.result()

    async def _wait_exit(self, timeout: float) -> int | None:
        """Poll for child exit. Process.wait() is unusable here: it also waits for every pipe
        to close, and a surviving grandchild can hold them open indefinitely."""
        assert self._process is not None
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while self._process.returncode is None and loop.time() < deadline:
            await asyncio.sleep(0.01)
        return self._process.returncode

    async def _wait_group_gone(self, pgid: int, timeout: float) -> bool:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            if not _live_group_members(pgid):
                return True
            if loop.time() >= deadline:
                return False
            await asyncio.sleep(0.01)

    def _signal_group(self, pgid: int, sig: signal.Signals) -> None:
        try:
            os.killpg(pgid, sig)
        except ProcessLookupError:
            pass
        except PermissionError:
            logger.warning("not permitted to signal app-server process group")

    async def _teardown(self) -> TerminationReport:
        process = self._process
        assert process is not None
        limits = self._limits
        pgid = process.pid  # start_new_session makes the child its own group leader
        escalated_term = False
        escalated_kill = False
        group_gone = False
        try:
            for task in list(self._server_tasks):
                task.cancel()
            stdin = process.stdin
            assert stdin is not None
            if stdin is not None and not stdin.is_closing():
                stdin.close()
            await self._wait_exit(limits.close_grace)
            if _live_group_members(pgid):
                escalated_term = True
                self._signal_group(pgid, signal.SIGTERM)
                group_gone = await self._wait_group_gone(pgid, limits.term_wait)
                if not group_gone:
                    escalated_kill = True
                    self._signal_group(pgid, signal.SIGKILL)
                    group_gone = await self._wait_group_gone(pgid, limits.kill_wait)
            else:
                group_gone = True
            await self._wait_exit(limits.kill_wait)
            with contextlib.suppress(TimeoutError):
                # Lets asyncio close the pipe transports once every holder is gone.
                async with asyncio.timeout(limits.exit_drain):
                    await process.wait()
            if stdin is not None:
                with contextlib.suppress(Exception):
                    stdin.transport.abort()
            pending_tasks = [t for t in (*self._tasks, *self._server_tasks) if not t.done()]
            for task in pending_tasks:
                task.cancel()
            if pending_tasks:
                await asyncio.wait(pending_tasks, timeout=limits.kill_wait)
        finally:
            spec = self._spec
            assert spec is not None
            scope = spec.scope
            scope_unit = None
            if scope is not None:
                # The scope cgroup, not the process group, is the owned boundary: stop the
                # unit and report only what its cgroup shows. A failed observation is False.
                scope_unit = scope.unit_full
                group_gone = False
                with contextlib.suppress(Exception):
                    group_gone = await stop_unit_and_prove_empty(scope.settings, scope_unit)
            self._termination = TerminationReport(
                process.returncode, escalated_term, escalated_kill, group_gone, scope_unit
            )
        return self._termination

    # ---- background tasks ---------------------------------------------------------------

    async def _stderr_loop(self, stream: _ReadEndpoint) -> None:
        cap = self._limits.stderr_ring_bytes
        try:
            while chunk := await stream.read(4096):
                self._stderr += chunk
                if len(self._stderr) > cap:
                    del self._stderr[: len(self._stderr) - cap]
        except Exception:
            return

    async def _watch_process(
        self, reader: asyncio.Task[None], stderr_task: asyncio.Task[None]
    ) -> None:
        assert self._process is not None
        await self._wait_exit(float("inf"))
        # Let the reader consume output the child wrote before exiting.
        await asyncio.wait({reader}, timeout=self._limits.exit_drain)
        await self._fail_process_gone(stderr_task)

    async def _fail_process_gone(self, stderr_task: asyncio.Task[None]) -> None:
        exit_code = await self._wait_exit(self._limits.exit_drain)
        await asyncio.wait({stderr_task}, timeout=self._limits.exit_drain)
        self._fail(ProcessExitedError(exit_code, self.stderr_tail()))

    async def _read_loop(self, stream: _ReadEndpoint, stderr_task: asyncio.Task[None]) -> None:
        while True:
            try:
                line = await stream.readline()
            except (ValueError, asyncio.LimitOverrunError):
                self._fail(ProtocolViolationError("line exceeds the maximum size"))
                return
            if not line or not line.endswith(b"\n"):
                # EOF (a trailing fragment without newline is a truncated write at exit).
                if self._process is None:
                    self._fail(TransportError("app-server stdout closed"))
                else:
                    await self._fail_process_gone(stderr_task)
                return
            try:
                message = decode_line(line)
            except JsonRpcProtocolError as exc:
                self._fail(ProtocolViolationError(f"invalid frame: {exc}"))
                return
            if self._failure is not None:
                continue
            self._dispatch(message)
            if self._failure is not None:
                return

    def _dispatch(self, message: JsonRpcMessage) -> None:
        if isinstance(message, JsonRpcNotification):
            if len(self._notifications) >= self._limits.max_buffered_notifications:
                self._fail(NotificationOverflowError("notification buffer overflow"))
                return
            self._notifications.append(message)
            self._notification_event.set()
        elif isinstance(message, JsonRpcRequest):
            if len(self._server_tasks) >= self._limits.max_concurrent_server_requests:
                self._fail(ResourceLimitError("too many concurrent server requests"))
                return
            task = asyncio.get_running_loop().create_task(self._answer_server_request(message))
            self._server_tasks.add(task)
            task.add_done_callback(self._server_tasks.discard)
        else:
            self._dispatch_response(message)

    def _dispatch_response(self, message: JsonRpcResponse | JsonRpcErrorResponse) -> None:
        response_id = message.id
        if isinstance(response_id, int) and response_id in self._abandoned:
            self._abandoned.discard(response_id)
            return
        future = self._pending.get(response_id) if isinstance(response_id, int) else None
        if future is None:
            self._fail(ProtocolViolationError("response with an unknown id"))
            return
        if future.done():
            return
        if isinstance(message, JsonRpcResponse):
            future.set_result(message.result)
        else:
            future.set_exception(JsonRpcError(message.code, message.message))

    # ---- server-to-client requests ------------------------------------------------------

    async def _answer_server_request(self, request: JsonRpcRequest) -> None:
        method = request.method
        try:
            if method not in SERVER_REQUEST_METHODS:
                await self._send_error(request.id, _METHOD_NOT_FOUND, "method not found")
                return
            handler = self._handler
            if handler is None:
                await self._send_fallback(request)
                return
            try:
                async with asyncio.timeout(self._limits.server_request_timeout):
                    result = await handler(request)
                if result is None:
                    raise ValueError("handler returned no result")
                data = encode_result(request.id, result, max_line_bytes=self._limits.max_line_bytes)
            except asyncio.CancelledError:
                # Cancelled by its own owner (for example an approval future): decline so the
                # turn does not hang. When this task itself is being cancelled the client is
                # tearing down, which closes stdin and kills the child deterministically.
                task = asyncio.current_task()
                if task is not None and task.cancelling() > 0:
                    raise
                logger.warning("server request %s handler was cancelled", method)
                await self._send_fallback(request)
                return
            except Exception as exc:
                logger.warning(
                    "server request %s not answered by handler (%s)", method, type(exc).__name__
                )
                await self._send_fallback(request)
                return
            await self._send_raw(data)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("could not answer server request %s (%s)", method, type(exc).__name__)

    async def _send_fallback(self, request: JsonRpcRequest) -> None:
        decline = DECLINE_RESULTS.get(request.method)
        if decline is not None:
            await self._send_raw(
                encode_result(request.id, dict(decline), max_line_bytes=self._limits.max_line_bytes)
            )
        else:
            await self._send_error(request.id, _INTERNAL_ERROR, "request not handled")

    async def _send_error(self, request_id: JsonRpcId, code: int, message: str) -> None:
        await self._send_raw(encode_error(request_id, code, message))

    async def _send_raw(self, data: bytes) -> None:
        if self._failure is not None:
            return
        async with asyncio.timeout(self._limits.server_request_timeout):
            await self._write(data)


class ExternalAppServerClient(AppServerClient[ExternalAppServerJoinReceipt | None]):
    """JSON-RPC session whose process and containment are owned by its caller."""

    def __init__(
        self,
        streams: AppServerStreams,
        *,
        check_outgoing: OutgoingCheck,
        server_request_handler: ServerRequestHandler | None = None,
        limits: ClientLimits | None = None,
        client_version: str | None = None,
        experimental_api: bool = False,
    ) -> None:
        self._join_receipt: ExternalAppServerJoinReceipt | None = None
        super().__init__(
            None,
            check_outgoing=check_outgoing,
            streams=streams,
            server_request_handler=server_request_handler,
            limits=limits,
            client_version=client_version,
            experimental_api=experimental_api,
        )

    @property
    def join_receipt(self) -> ExternalAppServerJoinReceipt | None:
        """Receipt becomes available after close has joined all external session tasks."""
        return self._join_receipt

    def _issue_join_receipt(self) -> ExternalAppServerJoinReceipt:
        if self._join_receipt is None:
            assert self._session_authority is not None and self._stream_identity is not None
            self._join_receipt = ExternalAppServerJoinReceipt(
                self._session_authority,
                self._stream_identity,
                _seal=_EXTERNAL_JOIN_RECEIPT_SEAL,
            )
        return self._join_receipt

    async def close(self) -> ExternalAppServerJoinReceipt | None:
        """Drain session tasks without closing parent endpoints or claiming containment.

        A close initiated by a session handler starts teardown and returns `None` to avoid
        self-join. A later close from outside that session joins the handler and returns a
        receipt bound to the exact supplied AppServerStreams.
        """
        task = asyncio.current_task()
        initiator = (
            task
            if task is not None and (task in self._tasks or task in self._server_tasks)
            else None
        )
        if self._failure is None:
            self._closed_by_caller = True
        self._finish(ClientClosedError("client closed"))
        if initiator is not None:
            self._ensure_external_teardown(initiator=initiator)
            return None
        cancelled = False
        try:
            await self._shutdown()
        except asyncio.CancelledError:
            cancelled = True
        try:
            await self._await_external_cleanup_initiator()
        except asyncio.CancelledError:
            cancelled = True
        receipt = self._issue_join_receipt()
        if cancelled:
            raise asyncio.CancelledError
        return receipt
