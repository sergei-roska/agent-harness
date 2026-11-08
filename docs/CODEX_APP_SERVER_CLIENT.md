# Codex app-server stdio client (M2-01b)

Status: implemented transport/session client, covered only by tests against a scriptable fake
child. Owned mode starts and contains the child; external stream mode owns only the protocol
session. Neither mode has been run against the real `codex` binary, performs Codex method policy,
creates threads or is wired into Runtime or an adapter. This is a building block for the Codex
provider adapter (`codex app-server`, codex-cli 0.166.0 schema).

Code: `src/agent_harness/providers/codex/jsonrpc.py` (framing and message model) and
`src/agent_harness/providers/codex/client.py` (owned process mode and protocol session).
Tests: `tests/unit/test_codex_jsonrpc.py`, `tests/unit/test_codex_app_server_client.py`,
fake child `tests/codex_fake_app_server.py`.

## Wire format

Newline-delimited JSON, one object per line, JSON-RPC shaped but without the `jsonrpc`
member (the app-server schema has none; a `"jsonrpc": "2.0"` member on incoming messages is
tolerated). Request ids we send are monotonically increasing integers starting at 1. Server
request ids may be integers or strings and are echoed verbatim in the answer. Outgoing
`None` params are omitted. A line above `ClientLimits.max_line_bytes` (default 8 MiB), invalid
UTF-8/JSON, NaN, a non-object frame, a malformed message shape or a response with an
unknown id is a fatal `ProtocolViolationError`: the protocol session closes; owned mode also
terminates the child tree. A trailing fragment without newline at EOF is treated as part of the
exit.
Violation messages never echo frame content.

## Public API (`agent_harness.providers.codex.client`)

```python
spec = LaunchSpec(argv=(abs_codex, "app-server"), env=exact_env, cwd=abs_cwd)
client = AppServerClient(
    spec,
    check_outgoing=policy,  # required, no default
    server_request_handler=handler,  # optional
    limits=ClientLimits(),  # optional
    client_version=None,  # default: installed package version
)
async with client:  # or: await client.start() ... await client.close()
    result = await client.call("account/read", {}, timeout=10)
    async for note in client.notifications:
        ...
```

- `LaunchSpec(argv, env, cwd, scope=None)`: frozen. `argv[0]` and `cwd` must be absolute; `env` is
  the exact child environment (copied read-only, hidden from `repr`). Nothing is read from
  `os.environ` and no PATH lookup happens. The child starts with stdin/stdout/stderr pipes in
  a new session (`start_new_session=True`), so it leads its own process group. `scope` is an
  explicit opt-in (never environment-derived) to run the child in a systemd user scope that holds
  the profile lock descriptor; see [Codex scope launch](CODEX_SCOPE_LAUNCH.md). A scope that
  cannot be created raises `LaunchBoundaryError` (code `LAUNCH_BOUNDARY_UNAVAILABLE`, not a
  `LaunchError`) from `start()`.
- `await client.start() -> Mapping[str, Any]`: spawn, send `initialize` (clientInfo name
  `agent-harness`, capabilities `{experimentalApi: false}`), validate the result is an
  object, send `initialized`, become READY, return the initialize result (also
  `client.initialize_result`). `initialize` and `initialized` go through `check_outgoing` like
  every other message (the method policy allowlists both). Any
  failure, including cancellation, terminates the child tree before raising
  (`LaunchError`, `HandshakeError`, or the original failure).
- `await client.call(method, params=None, *, timeout=None) -> Any`: READY only
  (`AppServerStateError` before the handshake completes; nothing is written). Order:
  params are serialized once, `check_outgoing` sees a copy decoded from exactly that
  serialization, and the same bytes are written (later caller mutation cannot bypass the
  check). The async check, write and response share one `timeout` deadline (default
  `limits.default_call_timeout`); there is no unbounded call. Errors: `PolicyDeniedError`
  (nothing written), `JsonRpcProtocolError` (unserializable or oversize outgoing message; the
  client stays healthy), `JsonRpcError(code, message)` for a JSON-RPC error response,
  `CallTimeoutError`, `ResourceLimitError` (too many pending calls), or the failure that
  closed the client (`ProcessExitedError`, `ProtocolViolationError`, `ClientClosedError`, ...).
- `await client.notify(method, params=None)`: same gate and state rules, no response.
- `client.notifications`: single-consumer async iterator of `JsonRpcNotification(method,
  params)`. Buffered items are delivered first; then it ends after a caller `close()` or
  raises the failure that closed the client. Cancelling `__anext__` leaves the stream usable.
- `await client.close() -> TerminationReport`; `client.termination`; `client.failure`;
  `await client.wait_closed()`; `client.state` (`NEW/STARTING/READY/CLOSED`); `client.pid`;
  `client.stderr_tail()` (bounded; may hold provider output, never log it). This return contract
  describes owned mode; external mode returns no termination report.

### External stream-only session

The parent supervisor can wrap its already-owned stdio endpoints and create a protocol-only client:

```python
streams = AppServerStreams.from_asyncio_streams(process.stdin, process.stdout, process.stderr)
session = AppServerClient.from_streams(streams, check_outgoing=policy)
await session.start()
await session.close()
```

`AppServerStdin` exposes only `write` and `drain`; `AppServerReader` exposes only `read` and
`readline`. One exact `AppServerStreams` instance can be claimed by only one external session. The
base `AppServerClient` constructor rejects externally managed streams; callers use
`ExternalAppServerClient` or `AppServerClient.from_streams()`. The session receives these wrappers,
not `LaunchSpec`, `ScopeLaunch`, `ProfileLock`, `asyncio.subprocess.Process`, raw transports or file
descriptors. Its `start()` performs the normal initialize handshake over the supplied streams and
does not spawn. An adapter- or supervisor-driven close drains the session's protocol tasks and
releases its wrapper references. It does not close parent-owned physical endpoints, control the
process, stop a scope, or claim termination or containment; `session.termination` remains `None`.
`ExternalAppServerClient.close()` returns an opaque `ExternalAppServerJoinReceipt` only after its
private tasks join. A close initiated by a server-request handler returns `None` to avoid self-join;
a later close from outside the protocol task group joins the recorded handler and returns the
receipt. The receipt matches only the exact `AppServerStreams` instance claimed by that session. If
an outside close is cancelled, cancellation propagates after teardown and handler join, and
`session.join_receipt` remains available. The adapter must await this close and pass its receipt
through the owner resolution port before requesting parent process cleanup.

The receipt proves only that the session-owned protocol tasks joined. It does not prove process
termination, exact-scope emptiness, physical endpoint closure, or profile-lock descriptor ordering;
the parent must establish those facts separately.

This is only a session-boundary primitive. It does not provide the parent process supervisor, the
adapter-side close/join integration before parent cleanup, ProductRunner's request pump, or
Task/quota/STOP/recovery wiring. Product startup remains fixed-fake.

### Outgoing check

```python
class OutgoingCheck(Protocol):
    def __call__(
        self, method: str, params: Any
    ) -> OutgoingDecision | Awaitable[OutgoingDecision]: ...
```

`OutgoingDecision` is any object with `allowed: bool` and `reason: str`;
`OutgoingVerdict(allowed, reason="")` is provided. Sync or async. Only `allowed is True`
permits the write; an exception, a malformed decision or a non-True value denies it
(fail closed, `PolicyDeniedError(method, reason)`). The real method policy is a separate
slice; this client enforces only that every call and notification passes the injected check.

### Server-to-client requests

Handled in their own tasks, so a slow handler blocks neither the reader nor other calls.
`handler(JsonRpcRequest(id, method, params)) -> Awaitable[Any]` returns the JSON result,
bounded by `limits.server_request_timeout`. The client never accepts on its own. Methods
outside `SERVER_REQUEST_METHODS` (the 11 methods of the 0.166.0 `ServerRequest` schema) get
a JSON-RPC error `-32601` and never reach the handler. If there is no handler, or it raises,
times out, returns `None` or returns something not JSON-encodable, the answer is the decline
form of that method's response schema:

| Method | Fallback result |
|---|---|
| `item/commandExecution/requestApproval`, `item/fileChange/requestApproval` | `{"decision": "decline"}` (agent continues the turn; `cancel` would also interrupt it) |
| `applyPatchApproval`, `execCommandApproval` (legacy) | `{"decision": {"denied": {"rejection": "declined by harness"}}}` (ReviewDecision has no plain `"denied"` string) |
| `item/permissions/requestApproval` | `{"permissions": {}}` (grants nothing) |
| `mcpServer/elicitation/request` | `{"action": "decline"}` |
| `item/tool/requestUserInput`, `item/tool/call`, `account/chatgptAuthTokens/refresh`, `attestation/generate`, `currentTime/read` | JSON-RPC error `-32603` (no decline form) |

A handler that raises `CancelledError` on its own (for example an approval future cancelled by
its owner) is declined the same way; when an owned client's task is being cancelled during
teardown, cancellation is propagated after the child is terminated. External session teardown
drains its local protocol tasks without closing parent-owned endpoints or controlling the process.
The fallback payloads are validated against the generated
response schemas by a default test that uses the vendored 0.166.0 bundle in
`tests/fixtures/codex_schema_0_166_0/` (`AGENT_HARNESS_CODEX_SCHEMA_DIR` overrides it).

More than `max_concurrent_server_requests` simultaneous server requests is a fail-closed
`ResourceLimitError`.

## Bounds (`ClientLimits`)

`max_line_bytes` 8 MiB; `stderr_ring_bytes` 64 KiB; `max_buffered_notifications` 1024 (a
slow consumer closes the client with `NotificationOverflowError` after the buffered items
are delivered; nothing is dropped silently); `max_pending_calls` 256;
`max_abandoned_calls` 1024 (ids of timed-out/cancelled calls remembered so their late
responses are ignored; more is fatal); `max_concurrent_server_requests` 32;
`default_call_timeout` 30 s; `handshake_timeout` 30 s; `server_request_timeout` 60 s;
`close_grace` 5 s; `term_wait` 5 s; `kill_wait` 5 s; `exit_drain` 0.5 s. All must be positive.

## Failure and termination

- In owned mode, child exit at any time (detected by return code, not by pipe EOF, because a surviving
  grandchild can keep the pipes open) fails every pending call and every later call with
  `ProcessExitedError(exit_code, stderr_tail)`. Output the child wrote before exiting is
  still delivered (bounded by `exit_drain`). `exit_code` is negative for a signal and None
  when stdout closed but the child kept running. `str(error)` carries no stderr text and no
  environment value.
- Owned-mode teardown (`close()` or any fatal failure): close stdin, wait `close_grace`; if any
  non-zombie member of the process group remains, SIGTERM the group, wait `term_wait`, then
  SIGKILL the group, wait `kill_wait`. Group liveness is observed through `killpg(0)` plus a
  `/proc` scan that ignores zombies. The leader is always reaped. `TerminationReport`
  records `exit_code`, `escalated_term`, `escalated_kill`, `group_gone` and `scope_unit`;
  `group_gone=False` means termination could not be observed and the caller must treat
  containment as UNKNOWN (RECOVERY_REQUIRED territory in `docs/LOCAL_RUNTIME_LIFECYCLE.md`).
  For a scoped launch, after the ladder the unit is stopped and `group_gone` means exactly "the
  scope cgroup is empty" (a `setsid` escapee inside the scope is stopped and counted);
  `scope_unit` names the unit (None without a scope).
- External-mode close and fatal protocol failure drain protocol tasks and release local wrapper
  references only. Physical endpoints remain parent-owned, `termination` remains `None`, and the
  session makes no process-exit or containment claim.
- `start()` cancelled while the process is being spawned leaves `state` CLOSED with
  `failure` set; `termination` reports `group_gone=False` (asyncio kills the leader it was
  spawning but no handle reaches the client, so containment is unverified). A failed launch
  reports `group_gone=True` (nothing started).
- Cancellation: `close()`, `start()` and `async with` exit run teardown to completion even
  when the caller is cancelled; the `CancelledError` is re-raised only afterwards. A
  cancelled or timed-out `call()` abandons only its own id.

## Limits and open items

- Without a scope, a process group is best-effort containment: a descendant that calls
  `setsid`/`setpgid` escapes it. The opt-in systemd user scope (M2-03b) is the owned cgroup
  boundary LOCAL_RUNTIME_LIFECYCLE.md requires before live child execution; the adapter does not
  use it yet. Signals
  go to the group id taken from the leader pid with no persisted identity check, which is
  acceptable inside one client lifetime but is not restart-safe reconciliation.
- Linux only in practice (`/proc` scan, `killpg`); on a host without `/proc` zombies count
  as live and `group_gone` is conservative.
- Nothing here decides which Codex methods are allowed, how a handler maps approvals to
  Harness policy, how threads/turns map to Attempts, or how auth and quota are observed.
- Real-binary behavior is unverified: stdout noise before JSON, very large responses,
  behavior when stdin closes during a turn, and whether `initialize` must precede a
  `remoteControl/status/changed` notification are only as documented in the M0-04
  inventory.
