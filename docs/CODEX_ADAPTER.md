# Codex app-server provider adapter (M2-01c)

Status: implemented and tested against the scriptable fake app-server
(`tests/codex_fake_app_server.py`), run in real systemd user scopes. It is also used by the
explicit Product Runtime Codex path. Owner-authorized live Product Tasks are recorded in
[MASTER_PLAN sections 371-377](MASTER_PLAN.md#371-first-live-developer-task-on-the-product-path-2026-11-25),
and a direct adapter turn is recorded in [section 389](MASTER_PLAN.md#389-authorized-codex-work-turn-on-a-disposable-repo-2026-11-27).
Those runs establish live use, not complete isolation, billing enforcement, process containment,
or M2 acceptance. Default tests perform no login, real model turn or real-account quota probe.
Standalone adapter execution runs inside the M2-03b profile lock and systemd scope
([Codex scope launch](CODEX_SCOPE_LAUNCH.md)); it has no unscoped mode. It is the first real `ProviderAdapter`
(`agent_harness.providers.base`), built on the M2-01a profile home and method policy
([CODEX_PROFILE_HOME.md](CODEX_PROFILE_HOME.md)) and the M2-01b stdio client
([CODEX_APP_SERVER_CLIENT.md](CODEX_APP_SERVER_CLIENT.md)). Schema reference: the vendored generated protocol schema
(`tests/fixtures/codex_schema/`).

Code: `src/agent_harness/providers/codex/adapter.py`. Tests: `tests/unit/test_codex_adapter.py`.

## Construction

`CodexAppServerAdapter(CodexAdapterSettings(...))`. Settings are immutable and carry exactly:
absolute `codex_binary`, `profiles_root` (Harness-owned), the explicit child `path` value, a
`workspace_resolver(workspace_ref) -> absolute Path` (the adapter never derives a workspace
path), `scope` (a `ScopeSettings`, required: omitting it is a `TypeError` and a non-`ScopeSettings`
value a `ValueError`, so the adapter cannot be built to run unscoped), `client_limits`, `interrupt_grace_seconds` (10), `approval_timeout_seconds` (60) and
progress/argument bounds. Nothing is read from the environment. The adapter identity is
`provider.codex` / `adapter.codex-app-server` / adapter `0.1.0-offline.1` and no provider version: the CLI version is observed and recorded,
not pinned (`src/agent_harness/providers/codex/identity.py`, constants only, shared with other
Codex modules).

An offline owner-mediated Task path is implemented and accepted after independent review when an
explicit owner request port, RecoveryCapsuleV2 and process-use journal are supplied together. It
submits exact Task, Attempt and
invocation-plan pins plus the prepared launch argv, environment, cwd and held profile-lock identity
to the owner. The adapter attaches only to the returned restricted streams, joins the external
AppServer session, then requires the matching `RESOLVED` owner reply before returning a normal
provider result. Unresolved owner cleanup fails closed and does not use child process observations
as containment evidence. Both owner-port calls stay in the tracked Product child task. An entered
launch without placement or a matching RESOLVED reply retains the child profile lock; only exact
typed pre-handler refusal/cancellation is treated as proof that no process-use launch occurred.
The request pump delivers the typed pre-handler cancellation to the child for lock cleanup, then
propagates outer cancellation after the child finishes. If the child itself ends with plain
`CancelledError` while the source profile lock remains held, the pump marks the operation unresolved.
Generic cancellation never becomes a no-launch proof. Calls without an owner port retain the
existing standalone behavior.
The process-bound Product Runtime path is selected only through its explicit pinned composition;
ordinary startup remains fixed-fake. Product Runtime Task, recovery, and profile-switch outcomes
remain bounded by the dated evidence in [MASTER_PLAN](MASTER_PLAN.md). Integrated automatic
profile switching has not been observed, and the offline fake-process-stream evidence does not
establish complete live isolation or M2 acceptance.

## execute() sequence

One private app-server process per call, never shared. Pre-checks run before any lock or process:
request lineage, provider identity, required capabilities, no pre-planned `actions` (approvals
are routed live), non-blank instructions, cancellation not already set, workspace resolves to
an existing absolute directory. Then:

1. Take the profile lock and clear leftovers (`acquire_profile`, under the request timeout and
   cancellation like every phase): busy raises `CodexProfileBusyError` and a leftover unit that
   cannot be proven empty raises `CodexLeftoverUnitError`, both before any config is written or
   process started; leftover units of the profile are stopped only after the lock is held. Then,
   under the lock, `prepare_launch(profile_id)` (config regeneration), and start the client in a
   scope named `agent-harness-<profile_id>-<attempt_id>` (the Attempt id, `-` normalized to `_`)
   with the lock descriptor passed to the scoped child, the real `method_policy.check_outgoing`
   (every message of every phase passes it) and an approval handler.
2. After `initialize`, the version is observed from the result's `userAgent` (the first
   `/<version>` token; `unknown` when absent or unparseable) and kept on the session. The same
   version string is copied onto `ProviderExecutionResult.observed_cli_version`, which the
   invocation receipt retains. The field is omitted from serialization when initialize did not
   complete. It is never compared with a constant and never refuses the run.
3. `account/read {refreshToken: false}`: only a `chatgpt` account proceeds. A missing account is
   `AUTHENTICATION`; `apiKey`, `amazonBedrock`, `gcp` or an unrecognized kind is
   `INVALID_REQUEST` with a billing reason. Nothing further is sent.
4. `config/read {includeLayers: true, cwd: <workspace>}` and `validate_config_read_layers`;
   any other layer (for example a project layer found through the workspace cwd) is
   `PROVIDER_FAILURE` (`codex.config_layer_refused`). Nothing further is sent.
5. `thread/start` with `cwd` = workspace, `sandbox` `workspace-write`, `approvalPolicy`
   `on-request`, `approvalsReviewer` `user`, `allowProviderModelFallback` false,
   `developerInstructions` = `request.instructions` and `model` = `request.model_selection`
   when set. The response must echo the same effective settings (approval policy, reviewer,
   `workspaceWrite` sandbox without network, `excludeSlashTmp` and `excludeTmpdirEnvVar` both
   exactly `true`, same workspace after `realpath`, and `writableRoots` empty or exactly that
   workspace); otherwise the run stops before any turn (`codex.effective_settings_mismatch`). The
   real app-server response carries both exclusion flags (live record,
   [CODEX_LIVE_VERIFICATION](research/CODEX_LIVE_VERIFICATION.md) F1; the generated config sets them
   true since M2-01e). The schema default of an absent flag is `false`, so an absent or non-boolean
   flag is refused like a `false` one: `/tmp` and `$TMPDIR` must not be silently writable. The thread id becomes
   `provider_session_ref` from this point on. If `thread/start` reaches the provider but its
   acknowledgement is lost, a provider-side session may exist without a retained ID. Recovery can
   establish that no `turn/start` Task request was submitted, but it cannot infer session absence,
   session cleanup or billing from the missing acknowledgement.
6. `turn/start` with one fixed text item (`TURN_PROMPT`). The request contract has no separate
   prompt field, so the task text travels only as developer instructions.
7. Consume notifications until `turn/completed`; close the client (stdin close, TERM and KILL on
   the process group, then the scope is stopped and its cgroup observed); release the profile
   lock only after that teardown returned; build the result so `process_terminated` reflects it.
   A scope that was not proven empty still holds the inherited lock descriptor through its live
   processes, so the profile stays busy until they exit and the next acquisition clears the unit.

## Events

Only completed items produce progress events, in arrival order with contiguous sequence:
agent message text (bounded to `max_progress_text_bytes`, default 4 KiB), `command <status>
(exit N)` (command text is deliberately not copied), and `file change <status>: <up to 8
paths>`. Deltas and everything else are dropped. A first event `codex turn started` marks the
confirmed turn start. At most `max_progress_events` (64) events are kept; the last slot is the
marker `further progress events omitted`. The terminal event mirrors the result outcome.
Notifications for another thread or turn are ignored.

## Approvals

The client's server-request handler maps the three item approval requests
(`item/commandExecution/requestApproval`, `item/fileChange/requestApproval`,
`item/permissions/requestApproval`) to an `ActionIntent` bound to the request lineage:

- `action_id` = `action.codex-` + first 32 hex of sha256(`request_id` NUL JSON(server request
  id)); operations `codex.command_execution.approve`, `codex.file_change.approve`,
  `codex.permissions.approve`; target = command, grant root or `cwd:<cwd>` (else `item:<id>`);
  `arguments_json` = the bounded relevant request fields (item id, command, cwd, reason,
  additional permissions, network context, grant root, requested permissions). More than
  `max_action_argument_bytes` is recorded as `argumentsOmitted` and declined without asking.
- The injected authorizer decides. The wire answer is `{"decision": "accept"}` (or the exact
  requested `fileSystem`/`network` permission subset for a permissions request) only when the
  decision is an `ActionPolicyDecision` with `allowed` True and, for commands and file
  changes, the server offered `accept`. Never `acceptForSession`, never an amendment, never a
  broader grant.
- Declined without asking the authorizer (recorded `FAILED`, `POLICY_DENIED`): a command
  approval whose `kind` is anything but `command` (absent counts as `command`, the schema
  default; `writeStdin` is input to an existing terminal), and a file-change approval with a
  non-null `grantRoot` (accepting would grant session-wide writes under that root that later
  items would not re-authorize). Command intents carry `kind` and `environmentId`; file-change
  intents carry `changesObserved` and, when the item's change set was seen in
  `item/started`/`item/completed`, `changeCount` plus up to 20 `{path, kind}` entries (no
  diffs). Because the approval request can overtake the item notification, the handler waits
  up to 1 s for the change set before reporting `changesObserved: false`.
- Everything else answers the M2-01b decline form (`DECLINE_RESULTS`): no authorizer
  (`POLICY_ABSENT`), authorizer error or approval timeout (`POLICY_ERROR`), non-decision
  result (`POLICY_MALFORMED`), denial (`POLICY_DENIED`), stop already requested
  (`POLICY_CANCELLED`). A request for another thread or turn, with a bad item id, or a repeated
  server request id is declined without a record. Other server requests (legacy approvals,
  elicitations, tool calls) are left to the client default and never reach the authorizer.
- Action journal (M2-03a): `execute(..., action_journal=...)` takes an optional
  `ActionJournal` (`agent_harness.providers.base`; adapters that never request approvals need not
  accept it, see `JournalingProviderAdapter`). The adapter calls `record_intent` for every intent
  it creates, before any decision, including the oversized, never-approvable and post-stop
  declines that skip the authorizer, and `record_decision` once with the decision source
  (`AUTHORIZER`, or `ADAPTER_DECLINED` with a reason such as the missing or failed authorizer, the
  stop, or an allow whose accept answer could not be built) and the answer it is about to send; the
  row is durable before the answer goes out. A failed `record_intent` declines the request without
  asking the authorizer and leaves the action out of the result (it was never journaled, so the
  receipt stays recordable); a failed `record_decision` sends the decline (an allow becomes
  `FAILED`, `POLICY_ERROR`). With no journal the behavior is unchanged. Durable storage is
  `InvocationActionJournal` over the version-2 invocation store
  ([provider invocation journal](PROVIDER_INVOCATIONS.md)). The profile lock and launcher wiring
  is described above (M2-03a part 2).
- ActionRecords: denied `FAILED`; cancelled `CANCELLED`; approved command or file change
  follows the observed item (`completed` -> `SUCCEEDED`, `failed`/`declined` -> `FAILED`, no
  terminal status -> `UNKNOWN` with a dispatch time); an approved permission grant is
  `SUCCEEDED` (the grant was delivered; its use is visible only through item effects).

## Outcome and effects

- `turn/completed` `completed` -> `SUCCEEDED`; effects `NONE` when no non-declined command,
  file change or other effectful item was observed, `COMPLETE` when all of them reached a
  terminal status, else the outcome is `UNKNOWN` / `UNKNOWN_OUTCOME` (effects UNKNOWN).
- `failed` -> `FAILED`: `unauthorized` is `AUTHENTICATION`; `usageLimitExceeded` is
  `VERIFIED_QUOTA` (also `rateLimitExceeded` when an `account/rateLimits/updated`
  `rateLimitReachedType` was seen in the turn); everything else is `PROVIDER_FAILURE`. The
  error info comes from the turn error, else from a non-retrying `error` notification.
  Messages are fixed text; provider messages, stderr and environment values are never copied.
  `native_code` is the alphanumeric error-info name or a `codex.*` internal code.
- `interrupted` without our request -> `FAILED` / `PROVIDER_FAILURE`.
- Effects for `FAILED` and interrupted turns: `NONE` only when no effectful item was
  observed, otherwise `UNKNOWN`.
- Quota evidence is `DECLARATION` ("codex app-server turn error ..."); billing stays `UNKNOWN`
  and `reset_at` is not filled.

## Timeout and cancellation

`request.timeout_seconds` counts from the start of `execute` and covers every phase. Either it
or the cancellation event stops the run:

- Before `turn/start` is sent: `FAILED`/`TIMEOUT` or `CANCELLED`/`CANCELLATION`, effects
  `NONE`.
- While `turn/start` is unresolved: wait up to `interrupt_grace_seconds` for the answer so the
  turn can be interrupted by id; if it never arrives the result is `UNKNOWN` with a
  `TIMEOUT`/`CANCELLATION` cause, effects `UNKNOWN`, no finish time.
- After the turn id is known: `turn/interrupt` once, then wait up to the grace for
  `turn/completed`. Confirmed: `FAILED`/`TIMEOUT` or `CANCELLED`/`CANCELLATION` with effects
  per the rule above. Not confirmed (or the process died): the process is torn down and the
  result keeps the cause with effects `UNKNOWN`; if teardown was not observed to complete
  (`group_gone` False) the outcome is downgraded to `UNKNOWN` without a finish time.
- A turn that completed first wins over a late stop. New approvals during a stop are declined.
- Caller task cancellation (repeated cancels included): cleanup is shielded and the client is closed to completion (stdin close, TERM, KILL on the
  process group, then the scope stopped and observed) and the profile lock released before `CancelledError`
  propagates; no result is returned.

## Process and failure mapping

`process_terminated` is True only for the client's scoped teardown fact "scope cgroup empty"
(`TerminationReport.group_gone` of a report that names this execution's own scope unit), or when
no process was ever started; otherwise it is `None`, never False. A report without the scope unit
(an unscoped observation) or with another unit's name never counts. Failures before `turn/start`
(handshake, process exit, protocol violation, JSON-RPC error responses, a refused
message) are `FAILED`/`PROVIDER_FAILURE` with effects `NONE` for Task-turn effects. After
`turn/start` was sent, the same failures are `UNKNOWN`/`UNKNOWN_OUTCOME`, effects `UNKNOWN`, with
`provider_session_ref` kept. A JSON-RPC error answering `turn/start` or a policy refusal of it
counts as not started. `effects=NONE` before `turn/start` does not establish absence of a provider-side
session or billing/resource effect from an earlier setup RPC; those semantics remain unverified.

### Non-provider failures (the boundary)

`ProviderErrorKind` has no non-provider kind, so the Harness-owned boundary failures are raised
by `execute()` as typed exceptions (base `CodexNonProviderError`, fields `code`, `profile_id`)
instead of a `ProviderExecutionResult`: no provider exchange took place, nothing is recorded as a
provider failure or as quota exhaustion, and the caller treats the profile as not eligible now.
They are raised after cleanup (client closed, lock released).

| Exception | `code` | Cause |
|---|---|---|
| `CodexProfileBusyError` (`holder`: units and pids) | `PROFILE_BUSY` | another execution holds the profile lock; no process, no config written |
| `CodexLaunchBoundaryError` (`contained`) | `LAUNCH_BOUNDARY_UNAVAILABLE` | no usable user manager or runtime directory, `systemd-run` missing or failing, scope not joined in time; `contained` False when a started launcher was not proven gone |
| `CodexLeftoverUnitError` (`units`) | `LEFTOVER_UNIT_NOT_EMPTY` | a leftover scope unit of the profile could not be proven empty; the lock was released |

Classification of client errors: the client's `LaunchBoundaryError` is both an `AppServerError` and
a `LaunchBoundaryUnavailableError`, so the boundary check runs before the generic `AppServerError`
branch (which would have turned it into `PROVIDER_FAILURE`, `codex.app_server_failure`). Every
other `AppServerError` subclass is still a provider-side exchange failure with that mapping. A
caller task cancellation or the request timeout during lock acquisition is the ordinary
pre-turn timeout or cancellation result, and the lock is released.

## Capabilities

`SUPPORTED` with `DOCUMENTATION` evidence ("fake-server offline coverage; authorized live use is
recorded in MASTER_PLAN sections 371-377 and 389, with recovery observations in 393 and 396;
isolation, billing enforcement, and process containment remain unverified"):
`execution.codex_app_server_turn`, `actions.approval_routing`, `execution.cancellation`.
`UNSUPPORTED`: `session.resume`. `UNKNOWN`: `isolation.native_config`,
`execution.process_containment`, `billing.metered_controls`, `actions.external_write_control`.

## Contract addition

`ProviderExecutionResult.provider_session_ref` (optional, `ProviderText`, default `None`): the
Codex thread id once `thread/start` succeeded. See [CONTRACTS.md](CONTRACTS.md).

`ProviderExecutionResult.observed_cli_version` (optional, `ProviderText`, default `None`): the
version token parsed from `initialize.userAgent` once initialize completed. See
[CONTRACTS.md](CONTRACTS.md).

## Limits and open items

- Current-path live Product use is recorded in MASTER_PLAN sections 371-377 and 389. The live
  records do not cover every exchange or failure signal: live `initialize.userAgent`,
  `skills/list`, auth-required signalling, `usageLimitExceeded`, process-tree cancellation, and
  billing enforcement remain unverified. A JSON-RPC auth error is currently a plain
  `PROVIDER_FAILURE`. The hardened isolation boundary remains UNKNOWN.
- The kick-off turn text is fixed; a separate prompt field would need a request-contract change.
- Two concurrent executes for one profile are now serialized by the profile lock: the second one
  raises `CodexProfileBusyError`. The scope boundary carries the residual risk recorded in
  [Codex scope launch](CODEX_SCOPE_LAUNCH.md) (a process that reaches the user bus can start a
  unit outside it); a host without a user manager cannot run live execution at all. Tests need a
  reachable systemd user manager for the execution paths and skip them otherwise.
- Without an `action_journal` the adapter records no durable intent before dispatch; with one,
  every minted intent and decision is journaled before the answer is sent. Persistence of the
  exchange stays with the provider invocation journal.

## Checks

`uv run --locked pytest tests/unit/test_codex_adapter.py -q` (execution tests use real transient
scopes named after the fixture profile and stop them on teardown; the crash test runs
`tests/codex_adapter_runner_process.py` as a disposable runner that is SIGKILLed mid-turn), plus the standard ruff and mypy
commands in README. Wire answers are validated against the response schemas by the default tests
in `tests/unit/test_codex_app_server_client.py`, which use the vendored generated bundle in
`tests/fixtures/codex_schema/` (`AGENT_HARNESS_CODEX_SCHEMA_DIR` overrides it).
