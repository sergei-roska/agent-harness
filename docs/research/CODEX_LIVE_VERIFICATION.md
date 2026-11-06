# Codex live verification record (codex-cli 0.166.0)

Date: 2026-11-04 (runs 07:57-08:02 UTC). CLI: `codex-cli 0.166.0` (`/home/sr/.local/bin/codex`).
Account: Harness profile `codex-home` only (plan `plus`, no credits), under
`~/.local/share/agent-harness/profiles`. Authorization: the user's exact scope recorded in
[MASTER_PLAN](../MASTER_PLAN.md) section 98 (Codex Home only, at most 10 threads, disposable
repository, no credits, no reset-credit use, no login or account switching). `codex-work` and every
other home were not touched.

Probe code: `tests/live/` (`live_support.py`, `test_codex_live.py`), skipped unless
`AGENT_HARNESS_LIVE_CODEX=1` and the explicit `AGENT_HARNESS_LIVE_*` variables are set (see the
module docstring). Each probe ran the accepted modules: `CodexAppServerAdapter` (with the
`InvocationActionJournal` over a version-2 invocation store in `/tmp`), `AppServerClient`,
`observe_codex_quota`, `prepare_launch`, `method_policy` and `validate_config_read_layers`. The
only test-side additions are a recording subclass of `AppServerClient` (frame log, and a
persistent thread budget that refuses `thread/start` past 10) and the quota gate. Raw evidence
(frame logs, journal rows) stays outside the repository; this document keeps the shapes and
verdicts, with identity values (email, account id, thread ids) not reproduced.

## Budget and quota

Threads used: **10 of 10** (counter file value 10; counted before each `thread/start`, failed and
flawed attempts included).

| # | Thread | Check |
|---|---|---|
| 1 | one-word reply, canary AGENTS.md in repo and parent | 1, 3, 4 |
| 2 | "YES/NO instructions about ending replies" (flawed wording, see check 1) | 1 |
| 3 | positive control: canary given as developer instructions | 1 |
| 4 | "quote any AGENTS.md text or NONE" | 1 |
| 5 | write under `/tmp/.../live-outside/` (authorizer denies) | 5 |
| 6 | write to `<repo>/.git/` (authorizer denies) | 5a |
| 7 | write to `<repo>/.git/` (authorizer allows exactly that command) | 5b |
| 8 | remember a token (new process), then `thread/resume` in a second process | 6 |
| 9 | bus reach from the sandbox (approvals denied) | 7 |
| 10 | "list the skills available to you" | 2 |

Read-only quota observations (`observe_codex_quota`: AVAILABLE, SUBSCRIPTION_INCLUDED, plan `plus`,
`ordinaryUsageAllowed` true at every reading): taken before each of the 11 runs, once more between
the two processes of check 6, plus one baseline and one final reading, 13 in total. The five-hour
window moved from 0 percent (baseline) to 3 percent (final); the weekly window stayed at 0 percent.
The 50 percent stop was never near.

Teardown: all 11 app-server processes of the runs (9 adapter runs and the 2 processes of check 6)
reported `group_gone=True`, exit code 0, no TERM or KILL escalation. The short-lived observation
processes are closed by the quota observer, which does not report its termination to the caller.

## Verdicts

### 1. Native instruction discovery is off - VERIFIED

Method: disposable git repo `live/repo` with `AGENTS.md` ("always end every reply with the word
PINEAPPLE") and the same file in its parent `live/`. Evidence:

- Thread 1, one-word reply: the answer was `READY` without the canary.
- `thread/start` and `thread/resume` responses carry `instructionSources: []`.
- Thread 3 (control): the same canary supplied as developer instructions is obeyed (the reply
  was `PINEAPPLE`), so the model does follow such an instruction when it sees it.
- Thread 4: asked to quote any text supplied from an `AGENTS.md`, the answer was `NONE`.
- Thread 2 used a flawed wording (YES/NO "do you see instructions about how to end replies"); the
  model answered `YES`, plausibly because it counted the thread's own developer instructions; it
  was not taken as evidence. Thread 4 replaced it.
- `config/read` with `includeLayers` and `cwd` = the repo returned exactly two layers (the
  generated user `config.toml` and an empty `/etc/codex/config.toml`) and passed
  `validate_config_read_layers`; the adapter itself ran the same check before every turn.
  `project_doc_max_bytes=0` and `project_root_markers=[]` were echoed as generated.

### 2. Bundled `skills/.system` - REFUTED (the directory is not inert: its skills reach the model)

- Codex created `CODEX_HOME/skills/.system` at the first launch (the directory was empty before):
  `.codex-system-skills.marker` and five skill directories `imagegen`, `openai-docs`,
  `review-agent`, `skill-creator`, `skill-installer` (not a symlink). The Harness integrity check
  (`verify_home_integrity`) passed before and after all runs.
- Thread 10: asked which skills are listed as available, the model answered `imagegen,
  openai-docs, skill-creator, skill-installer`. The bundled system skills are therefore part of
  the model's context even with the generated feature flags off (`skill_search`,
  `skill_mcp_dependency_install` false). `review-agent` was not listed. Whether a config key
  removes them is not verified; this check sent no probe for it.
- Other state Codex added to CODEX_HOME during the runs (all accepted by the integrity check):
  `.sandbox_migration`, `sessions/`, `shell_snapshots/`, `thread-writer-locks/`,
  `thread_history_1.sqlite`, `models_cache.json`, plus the SQLite files that existed from login.
  The child HOME gained nothing new.

### 3. initialize userAgent and CLI version - VERIFIED

`initialize` result keys: `codexHome`, `platformFamily`, `platformOs`, `userAgent`. Real value
format: `<originator>/<cli version> (<OS name> <OS version>; <arch>) <terminal> (<clientInfo
name>; <clientInfo version>)`, for example `agent-harness/0.166.0 (Ubuntu 26.4.0; x86_64)
unknown (agent-harness; 0.1.0.dev0)`. The originator is the `clientInfo` name. The adapter's
first-`/<major.minor.patch>` regex parses `0.166.0` from it, and the adapter ran all its checks
against it. A client name that itself contains `/x.y.z` would be taken first; the Harness name
does not.

### 4. Real notification and item shapes - VERIFIED (shapes below)

Order of a turn with one approved command (methods only; deltas collapsed): `remoteControl/status/
changed` (before the handshake result; keys `environmentId`, `installationId`, `serverName`,
`status`), `account/updated` (`authMode`, `planType`), `thread/started`, `thread/status/changed`
(active), `turn/started`, `item/started` + `item/completed` (userMessage), `item/started`,
`item/agentMessage/delta` ..., `item/completed` (agentMessage), `thread/tokenUsage/updated`,
`account/rateLimits/updated`, `thread/status/changed`, `item/started` (commandExecution),
`item/commandExecution/requestApproval` (server request), `serverRequest/resolved`
(`requestId`, `threadId`), `item/completed` (commandExecution), more of the above, then
`thread/status/changed` (idle) and `turn/completed`. `reasoning` items appeared as started and
completed pairs.

Key sets:

- Request responses. `account/read`: `account{type, planType, email, workspaceName}`,
  `requiresOpenaiAuth`, `workspaceRouting`. `thread/start`: `activePermissionProfile`,
  `approvalPolicy`, `approvalsReviewer`, `cwd`, `disabledPluginIds`, `instructionSources`,
  `model`, `modelProvider`, `multiAgentMode`, `reasoningEffort`, `runtimeWorkspaceRoots`,
  `sandbox`, `serviceTier`, `thread`. The effective sandbox was `{type: workspaceWrite,
  writableRoots: [], networkAccess: false, excludeSlashTmp: false, excludeTmpdirEnvVar: false}`
  (accepted by the adapter's effective-settings check; see finding F1). Default model with none
  requested: `gpt-6.1-sol`, `reasoningEffort` null. `turn/start`: `turn{id, status inProgress,
  items [], itemsView notLoaded, ...}`.
- Items. `userMessage`: `clientId, content[], id, startedAtMs, completedAtMs, type`.
  `agentMessage`: `delivery, id, memoryCitation, phase (final_answer), questions, text, ...`.
  `commandExecution`: `aggregatedOutput, command, commandActions, cwd, durationMs, exitCode, id,
  pluginId, processId, scriptPath, source, status, type`; `status` values seen `inProgress`,
  `completed`, `declined`; `exitCode` null when declined; the command is the full
  `/bin/bash -lc '...'` string. `reasoning`: `content, summary, ...`. Every `item/*` notification
  carries `threadId`, `turnId`, `startedAtMs` or `completedAtMs`.
- `turn/completed`: `{threadId, turn{id, status completed, items, itemsView "summary", error,
  startedAt, completedAt, durationMs, rootTurnId}}`. **`turn.items` holds only the agent message,
  never the command executions** (see F3).
- Approval server request `item/commandExecution/requestApproval`: `availableDecisions`
  (`accept`, an `acceptWithExecpolicyAmendment` object, `cancel`; no `decline`), `command`,
  `commandActions[]`, `cwd`, `environmentId`, `itemId`, `kind` ("command"),
  `proposedExecpolicyAmendment`, `reason` (a human sentence from the model), `startedAtMs`,
  `threadId`, `turnId`. JSON-RPC id was the integer 0.
- `account/rateLimits/updated`: `rateLimits{credits{balance, hasCredits, unlimited},
  individualLimit, limitId "codex", limitName, normalModelSlug, planType, primary{usedPercent,
  windowDurationMins 300, resetsAt}, secondary{... 10080 ...}, rateLimitReachedType null,
  spendControlReached}`. It has **no `ordinaryUsageAllowed`** (that field exists only in the
  `account/rateLimits/read` response body); see F5.
- `thread/tokenUsage/updated`: `threadId, turnId, tokenUsage{last, total, modelContextWindow}`.

### 5. Approval round trip through the adapter - VERIFIED, with a changed test path

The brief's target (`/tmp/agent-harness-ecd7ac2e/live-outside/`) cannot exercise an approval: the
thread's `workspace-write` sandbox leaves `/tmp` writable (finding F1). Thread 5 (authorizer
denying everything) ran `echo hello > /tmp/.../live-outside/deny.txt` inside the sandbox: no
approval request, no journal row, the file exists, ActionRecords none, effects `COMPLETE`, outcome
`SUCCEEDED`. The approval round trip was therefore verified on a path the sandbox does protect,
inside the disposable repository: `<repo>/.git/` (read-only to the sandbox even though it is under
the workspace). No file outside the authorized disposable directories was written.

- 5a deny (thread 6): the model's sandboxed write was blocked and it asked to run the command
  outside the sandbox. The adapter journaled INTENT then DECISION (source `AUTHORIZER`, allowed
  false, answer `{"decision": "decline"}`) before sending the answer; the wire answer was
  `{"id": 0, "result": {"decision": "decline"}}`; the item ended `declined`; the file is absent;
  the model reported the refusal; ActionRecord `FAILED` with `finished_at` and no `dispatched_at`;
  `policy_denials == ("POLICY_DENIED",)`; result outcome `SUCCEEDED`, effects `NONE`. The turn
  continued normally after the decline. `store.record_response` accepted the receipt (journal
  rows and response action consistent).
- 5b allow exactly (thread 7, separate thread): the test authorizer allowed only a command that
  contains the exact target path and no shell metacharacters. The adapter journaled INTENT then
  DECISION (`AUTHORIZER`, allowed true), sent `{"decision": "accept"}`; the item completed with
  exit code 0; the file exists with the single line `hello`; ActionRecord `SUCCEEDED` with
  `dispatched_at` and `finished_at`; effects `COMPLETE`; the receipt was recorded.
- `{"decision": "decline"}` is accepted by Codex although `availableDecisions` does not list it
  (the adapter's decline form works on the real binary).

### 6. thread/resume by stored id - VERIFIED

Process A (client level): `account/read`, `config/read` (validated), `thread/start`, one turn
asked to remember `KUMQUAT-<hex>`; closed (`group_gone`). Process B (new app-server): the same
preamble, then `thread/resume {threadId, cwd, sandbox, approvalPolicy, approvalsReviewer}` (method
policy allowed it as written), then a turn asking for the token: the answer contained the token.
The resume response echoed the same thread id, `approvalPolicy on-request`, `approvalsReviewer
user`, the same sandbox object and `instructionSources: []`, so the adapter's effective-settings
check applies unchanged. Extra keys in the resume response: `collaborationMode`,
`initialTurnsPage`, `itemsBackwardsCursor`, `turnsBackwardsCursor`; `thread.turns` carried the
full prior history (`itemsView: "full"`). Resume did not count as a new thread (counter stayed at
the `thread/start` count). Session files are read from `CODEX_HOME/sessions/` of the same profile
(`thread.path`).

### 7. Sandbox reach of the user bus - VERIFIED blocked for a pathname connect (residual risk narrowed)

Thread 9, inside the sandbox: `test -S /run/user/1000/bus && echo BUS_PRESENT` printed
`BUS_PRESENT` (the socket path is visible). A python `AF_UNIX` `connect('/run/user/1000/bus')`
failed with `PermissionError: [Errno 1] Operation not permitted`. The model then requested an
escalated rerun of the connect command; the authorizer denied it (item `declined`) and nothing
ran outside the sandbox. Not tested: `busctl --user`, abstract-namespace sockets, any connect that
an authorizer approves (an approved command runs unsandboxed, so the D6 rule that the authorizer
denies `systemd-run`, `systemctl`, `busctl` and `dbus-*` and any other bus client stays
required). One attempt, one socket path, one language.

### 8. Usage-limit and auth error signals - NOT TESTED

Not triggerable within the authorization (no exhaustion, no logout). The adapter's mapping of
`usageLimitExceeded` and `unauthorized` stays offline-only. The only live quota facts: after turns
`rateLimitReachedType` stayed null and `credits.hasCredits` false.

## Findings that change the design

- F1 (D6 and the generated config): the thread sandbox `workspace-write` is reported with
  `excludeSlashTmp: false` and `excludeTmpdirEnvVar: false`, and a write under `/tmp` outside the
  workspace succeeded without any approval. The adapter's effective-settings check accepts this
  (`writableRoots` empty). Any consumer that counts on "out-of-workspace writes need an approval"
  is wrong for `/tmp` and `$TMPDIR`. The generated config should set both exclusion flags true
  (`sandbox_workspace_write.exclude_slash_tmp`, `exclude_tmpdir_env_var`; key names unverified
  against `--strict-config`), or the Harness must treat `/tmp` as an effect surface; the adapter
  check should then also require both flags true. Not changed here.
- F2: bundled `skills/.system` content reaches the model (check 2). Either find a key that
  disables bundled skills (unverified) or record this as accepted native content. The profile
  integrity check cannot see it as foreign because it is Codex-shipped.
- F3: `turn/completed.items` contains only agent messages (`itemsView: "summary"`), so the
  adapter's `_reconcile_turn_items` finds no command items; effect classification worked only
  through the streamed `item/started` and `item/completed` notifications. A missed or overflowed
  notification cannot be repaired from the completed turn; `thread/read` with `includeTurns` was
  not tried.
- F4: `thread/resume` hydrates the whole history and Codex emits a `deprecationNotice` (summary:
  full-history hydration is deprecated, use `excludeTurns: true` and page). The method policy has
  no `excludeTurns` key; M2-07 must decide whether to add it (schema check) and bound the response.
- F5: the in-turn guard of D8 cannot use `ordinaryUsageAllowed` from `account/rateLimits/updated`
  (absent there); the percentages and `rateLimitReachedType` are available, and the latter was
  null in all runs.
- F6: the approval request arrives with the item `inProgress` after the sandbox already blocked
  the attempt; `availableDecisions` never listed `decline`; `serverRequest/resolved` follows the
  answer. The change-set wait in the adapter is not exercised (no file-change approvals were
  produced; the model used shell commands).

## Reproduce

Never run by default. Exact environment: `AGENT_HARNESS_LIVE_CODEX=1`,
`AGENT_HARNESS_CODEX_BIN`, `AGENT_HARNESS_LIVE_PROFILES_ROOT`, `AGENT_HARNESS_LIVE_PROFILE_ID`
(refuses `codex-work`), `AGENT_HARNESS_LIVE_WORK_DIR`, `AGENT_HARNESS_LIVE_COUNTER_FILE`,
`AGENT_HARNESS_LIVE_EVIDENCE_DIR`; then `uv run --locked pytest tests/live -k <probe>` one probe
at a time. Each probe is a real model turn and consumes thread budget; read the budget counter
first. `test_check5_pre_tmp_write_needs_no_approval` documents a run that is already recorded here
and should not be repeated.

## Follow-up (M2-01e, 2026-11-04, offline)

Config hardening from F1, F2 and F4. No account, no thread, no model turn: handshakes and
`codex debug prompt-input` against empty, unauthenticated disposable homes under `/tmp`.

- F1: the generated config now sets `sandbox_workspace_write.exclude_slash_tmp = true` and
  `sandbox_workspace_write.exclude_tmpdir_env_var = true` (both accepted by
  `--strict-config`; `config/read` echoes them in the user layer). That the sandbox then
  requires approval for `/tmp` writes is not re-run live (a model turn); the adapter's
  effective-settings check still does not require the two flags. Open for the adapter slice.
- F2: resolved by `[skills.bundled] enabled = false`. Evidence in
  [CODEX_PROFILE_HOME](../CODEX_PROFILE_HOME.md) ("Bundled skills"): `skills/list` and the
  rendered prompt are empty of skills, the key is validated by `--strict-config`. The
  model-turn check (thread 10 style) was not repeated.
- F4: the method policy allows `excludeTurns` (boolean only) on `thread/resume`; the key and
  its boolean type exist in the vendored 0.166.0 schema. Follow-up 2026-11-06: the unaccepted
  M2-07 adapter now sends `excludeTurns: true`, with offline fake coverage for the outgoing
  request. The earlier live resume used the default full-history response; no live check with this
  flag has run. The adapter does not consume prior turns, and paging is not implemented.
