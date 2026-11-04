# Codex app-server provider adapter (M2-01c)

Status: implemented and covered only by tests against the scriptable fake app-server
(`tests/codex_fake_app_server.py`). It has never been run against the real `codex` binary,
performs no login, no model turn and no quota probe, and is not wired into Runtime, the
fixture Task path or any UI. It is the first real `ProviderAdapter`
(`agent_harness.providers.base`), built on the M2-01a profile home and method policy
([CODEX_PROFILE_HOME.md](CODEX_PROFILE_HOME.md)) and the M2-01b stdio client
([CODEX_APP_SERVER_CLIENT.md](CODEX_APP_SERVER_CLIENT.md)). Schema reference: codex-cli
0.166.0 generated protocol schema.

Code: `src/agent_harness/providers/codex/adapter.py`. Tests: `tests/unit/test_codex_adapter.py`.

## Construction

`CodexAppServerAdapter(CodexAdapterSettings(...))`. Settings are immutable and carry exactly:
absolute `codex_binary`, `profiles_root` (Harness-owned), the explicit child `path` value, a
`workspace_resolver(workspace_ref) -> absolute Path` (the adapter never derives a workspace
path), `client_limits`, `interrupt_grace_seconds` (10), `approval_timeout_seconds` (60) and
progress/argument bounds. Nothing is read from the environment. The adapter identity is
`provider.codex` / `adapter.codex-app-server` / adapter `0.1.0-offline.1` / provider version
`0.166.0` (the schema version), declared in `src/agent_harness/providers/codex/identity.py`
(constants only, shared with other Codex modules).

## execute() sequence

One private app-server process per call, never shared. Pre-checks run before any process:
request lineage, provider identity, required capabilities, no pre-planned `actions` (approvals
are routed live), non-blank instructions, cancellation not already set, workspace resolves to
an existing absolute directory. Then:

1. `prepare_launch(profile_id)`; start the client with the real `method_policy.check_outgoing`
   (every message of every phase passes it) and an approval handler.
2. After `initialize`, the version is read from the result's `userAgent` (the first
   `/<major.minor.patch[-suffix]>` token) and must equal `0.166.0` exactly. A different,
   unparseable or missing version is refused with `UNSUPPORTED_CAPABILITY`
   (`codex.cli_version_unsupported`) before any other call. The real `userAgent` format is not
   yet observed; the parser accepts `<name>/<version> ...` and fails closed otherwise.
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
   `workspaceWrite` sandbox without network, same workspace after `realpath`, and `writableRoots` empty or exactly that workspace); otherwise the
   run stops before any turn (`codex.effective_settings_mismatch`). The thread id becomes
   `provider_session_ref` from this point on.
6. `turn/start` with one fixed text item (`TURN_PROMPT`). The request contract has no separate
   prompt field, so the task text travels only as developer instructions.
7. Consume notifications until `turn/completed`; close the client; build the result after
   teardown so `process_terminated` reflects it.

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
  stay with M2-03b.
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
  process group) before `CancelledError` propagates; no result is returned.

## Process and failure mapping

`process_terminated` is True only when the client observed the process group gone (or no
process was ever started); otherwise it is `None`, never False. Failures before `turn/start`
(launch, handshake, process exit, protocol violation, JSON-RPC error responses, a refused
message) are `FAILED`/`PROVIDER_FAILURE` with effects `NONE`. After `turn/start` was sent, the
same failures are `UNKNOWN`/`UNKNOWN_OUTCOME`, effects `UNKNOWN`, with
`provider_session_ref` kept. A JSON-RPC error answering `turn/start` or a policy refusal of it
counts as not started.

## Capabilities

`SUPPORTED` with `DOCUMENTATION` evidence ("verified offline against the fake only"):
`execution.codex_app_server_turn`, `actions.approval_routing`, `execution.cancellation`.
`UNSUPPORTED`: `session.resume`. `UNKNOWN`: `isolation.native_config`,
`execution.process_containment`, `billing.metered_controls`, `actions.external_write_control`.

## Contract addition

`ProviderExecutionResult.provider_session_ref` (optional, `ProviderText`, default `None`): the
Codex thread id once `thread/start` succeeded. See [CONTRACTS.md](CONTRACTS.md).

## Limits and open items

- Real-binary behavior is unverified: field shapes were taken from the 0.166.0 schema and the
  fake; the real approval flow, `turn/completed` item lists, auth-required signalling (a
  JSON-RPC auth error is currently a plain `PROVIDER_FAILURE`) and `usageLimitExceeded`
  delivery need a live, user-authorized probe.
- The kick-off turn text is fixed; a separate prompt field would need a request-contract change.
- Two concurrent executes for one profile would share one `CODEX_HOME`; callers must serialize
  per profile. Process-group containment is best effort (see the client document).
- Without an `action_journal` the adapter records no durable intent before dispatch; with one,
  every minted intent and decision is journaled before the answer is sent. Persistence of the
  exchange stays with the provider invocation journal.

## Checks

`uv run --locked pytest tests/unit/test_codex_adapter.py -q`, plus the standard ruff and mypy
commands in README. Wire answers are validated against the response schemas by the default tests
in `tests/unit/test_codex_app_server_client.py`, which use the vendored 0.166.0 bundle in
`tests/fixtures/codex_schema_0_166_0/` (`AGENT_HARNESS_CODEX_SCHEMA_DIR` overrides it).
