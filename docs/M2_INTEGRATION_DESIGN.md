# M2 integration design: live Codex Tasks, resume and profile switching

Status: accepted lead design, revision 3 (2026-11-04; independent Opus decision review APPROVED revision 3 after rejecting
revision 1 (profile switch broke the Attempt/Agent contract, incomplete live journal, lock lost on
owner crash, systemd scope env and containment over-claimed, pre-launch credit check) and revision 2 (leftover units stopped before the lock, untrusted
workspace `.git` file, adapter.py owned by two slices)). Covers M2-03
(adapter in the Task path), the M2-07 resume and M2-08 switching mechanisms, and the slices that
implement them. Implementation status: scoped profile/process ownership, live action persistence,
Task workspaces, the product catalog/projection/closure and the fake-backed runner core are
independently accepted. Recovery and Codex composition are accepted library slices after
combined offline verification; automatic live Task
resume, owner integration and milestone acceptance remain open. See [MASTER_PLAN](MASTER_PLAN.md)
sections 98-103. Design-baseline evidence: the context map of develop `fcbefb8` (file
references below), [Codex adapter](CODEX_ADAPTER.md), [Codex quota](CODEX_QUOTA.md),
[Codex profile home](CODEX_PROFILE_HOME.md) and the live login and quota reads in
[MASTER_PLAN](MASTER_PLAN.md) section 96.

Current delivery order and remaining gates are in the [M2 execution map](M2_DELIVERY_PLAN.md). The dated slice/reviewer table below preserves the original design sequence; use the current delegation policy for new assignments.

## Principle

The user's target (MASTER_PLAN section 6): an agent does real work, the Harness resumes it and
switches accounts automatically; behavior is refined through use. Build from known components: the
provider's own sandbox, approvals and thread resume; git worktrees for Task workspaces; kernel file
locks; a systemd user scope (cgroup) for process ownership; LangGraph for the workflow. Do not build
Harness replacements for what these already do.

## Design baseline (gaps before implementation)

- The only Task path is the fixture owner -> lane -> visit -> `run_fixture_task` ->
  `OfflineRunDriver` (`runtime/fixture_visit.py:503-507` hard-wires the fake adapter). It is
  test-only, assumes a single Attempt (`core/offline_run.py:730-743`) and TEST evidence
  (`core/offline_run.py:702-728`).
- The invocation plan is frozen at registration; `ProviderInvocationReceipt.validate_response`
  (`state/invocations.py:68-72`) rejects a response action that is not a planned intent, and the
  Run-bundle check (`core/run_projection.py:378-388`) requires every response action in the
  execution-store bundle. Codex mints approval intents during the turn
  (`providers/codex/adapter.py:1049-1112`), including intents it declines without asking the
  authorizer (oversized, never-approvable, after stop). A real Codex receipt with any approval
  cannot be recorded today.
- An Attempt's Agent must equal its Step's Agent and the Agent's single profile
  (`contracts/execution.py:499-511`, `contracts/configuration.py:184-191`).
- No per-Task working directory; `workspace_ref` is an opaque string with no resolver.
- No per-profile lock. Process-group teardown is best effort; a receipt settles only when the group
  is proven gone (`adapter.py:1313`).
- The D9 storage foundation is independently accepted: Product invocation-store format 3 has a
  queryable `provider_session_ref`, and a validated `thread/start` is bound before `turn/start`.
  The adapter still declares `session.resume` UNSUPPORTED (`adapter.py`); no `thread/resume` is
  implemented, including for Developer-mediated calls. Quota observations are consumed nowhere
  in dispatch.

## Decisions

### D1. A product Task runner, separate from the fixture path

A new product runner executes real Tasks. It reuses the generic contracts and stores (Task store,
execution store, invocation store, artifact store, closure) and the journal order proven by the
offline driver: register invocation -> mark dispatched -> execute -> record response. It does not
extend `OfflineRunDriver` or the fixture owner, lane and visit, which stay test-only and unchanged:
they encode fixture-only rules (planned actions only, single Attempt, TEST evidence, fixture
catalogs), and bending them would weaken accepted invariants without giving resume or switching.

Amended 2026-11-04: the single-Step runner (M2-03d) drives explicit calls without a graph, see
[M2 runner design](M2_RUNNER_DESIGN.md) R5; the LangGraph workflow below arrives with M2-09.
The workflow graph uses LangGraph with a SQLite checkpointer; its single writer is the Task's runner
lock. The stores are authoritative and the checkpoint is a projection rebuilt from them after a
restart, the reconciliation approach accepted in M1-04c; restart safety is claimed only with tests
of that reconciliation. Nodes: prepare workspace -> select Agent -> run Developer Step -> (M2-09)
Reviewer/Tester Step -> close.

### D2. Account switching within the existing contract

No contract change. Each account profile used by a Role gets its own Agent (for example
`developer-codex-home`, `developer-codex-work`), all bound to the same accepted Role definition and
listed in a configured priority order. Resume on the same profile is a new Attempt of the same Step.
A switch to another profile is a new Step of the same Role, run by the Agent bound to that profile,
continuing from the workspace (D9). Two Agents whose profiles report the same
`account_id_sha256` are one quota bucket and are never counted as two (M2-08).

### D3. Live action journal

- The adapter gets an action-journal hook (part of the adapter contract for providers that request
  approvals in-turn). It is called for every intent when the adapter creates it, before any
  decision, and again when the decision is made, with the decision source (`AUTHORIZER` or
  `ADAPTER_DECLINED` with its reason) and the answer actually sent. A failed journal write makes the
  adapter decline that request. A journaled ALLOW whose answer the adapter could not build is
  recorded as the decline actually sent.
- The hook writes to an append-only `invocation_live_actions` table in the invocation store
  (invocation_id, sequence, intent JSON, decision source, decision, answer sent, timestamps),
  committed before the answer goes to the provider. A crash between commit and answer leaves a
  decided intent whose effect is UNKNOWN.
- Receipt validation and the Run-bundle check accept a response action that equals a planned intent
  or a journaled live intent of the same invocation (sequence order, exact match) and nothing else.
  The receipt model stays pure: the store's `record_response` reads the invocation's journal rows
  in the same transaction and passes them to the validator as an explicit argument.
- Execution bundle: after `record_response`, the runner writes the live ActionRecords into the Run
  bundle with `write_run_bundle`. Write order is journal, then receipt, then bundle, so a bundle
  action never exists without its journal row. At restart, journal rows missing from the bundle are
  copied into it (the journal wins); a bundle action without a journal row is a CONFLICT that blocks
  the Task. A copied row whose invocation has no receipt gets outcome UNKNOWN with the restart's
  reconciliation time as its update stamp and no completion stamp.
- Format: the product runner uses invocation store version 2, which adds the table; version 1
  stores (fixture runs) are unchanged and still refused by a version-2 opener, and vice versa, with
  no migration: product runs always start fresh stores. The plan field
  `live_actions: "NONE" | "PROVIDER_REQUESTED"` is omitted from serialization when NONE, with a
  pinned cross-version digest test (.claude/pitfalls.md).

### D4. Task workspace = git worktree, commits by the runner

A Project definition names a local git repository and a base branch (configuration, not
discovered). For each Task the runner creates `<state_root>/workspaces/<task_id>` as a worktree on
branch `harness/<task_id>` from the base branch, mode 0700, and resolves `workspace_ref` to it
through one resolver used by the adapter's `workspace_resolver`. A linked worktree keeps its git
metadata in the user's repository, outside the sandbox writable root, so the agent does not commit:
the runner commits the workspace after each Attempt (a checkpoint commit) and at the end of the
Step. The workspace's `.git` file is inside the writable root, so the runner never trusts it: every
Harness git command passes the recorded `--git-dir=<repository worktree metadata>` and
`--work-tree=<workspace>`, runs with an explicit minimal environment and no global or system
config, neutralizes hooks and external programs (`-c core.hooksPath=/dev/null -c
core.fsmonitor=false`, no filter or diff.external from the repository config is honored, and
`--no-ext-diff`, `--no-textconv` where applicable), sets an explicit commit identity, and checks the
`.git` file still names the recorded gitdir before each run (a change blocks the Task). Checkpoint
commits stage with plain `git add -A`, never `-f`, so ignored files stay out. The Task result is
the branch plus the change report; the Harness never pushes, merges or deletes the branch. The
worktree is removed only after closure and only with no uncommitted changes.

### D5. One profile, one execution, across owner crashes

- Lock: a kernel `flock` on `<profiles_root>/<profile_id>/profile.lock` (next to, not inside,
  CODEX_HOME), taken non-blocking. The locked descriptor is passed into the scoped provider process,
  so the lock stays held until the last holder exits, even if the runner dies.
- Only after the lock is acquired, the runner stops every remaining unit of that profile (unit names
  carry the profile id, D6) and confirms their cgroups are empty: a live unit of another Task holds
  the lock through its inherited descriptor, so it is never touched. A busy lock means "not
  eligible now"; the profile view shows which unit holds it (unit name and Attempt or observation
  id), so a profile kept busy by an inherited descriptor is diagnosable.
- Everything that touches the profile home runs under the lock: `prepare_launch` (config
  regeneration), live turns and quota observations. Busy means not eligible now.

### D6. Owned process boundary: systemd user scope

- `systemd-run --user --scope --unit=agent-harness-<profile_id>-<attempt_or_observation_id>` runs
  with its own launcher environment (PATH and XDG_RUNTIME_DIR only). The scoped command is
  `/usr/bin/env -i <exact build_child_environment allowlist> <codex argv>`, so the provider process
  sees exactly the allowlisted keys (no XDG_RUNTIME_DIR, no INVOCATION_ID); a test asserts the
  child's exact environment.
- Teardown keeps the stdin-close / SIGTERM / SIGKILL ladder, then stops the unit. The recorded fact
  is "scope cgroup empty", which sets `process_terminated`; nothing more is claimed.
- Residual risk: a process inside the scope that reaches the user bus can start a new scope outside
  it. The Developer authorizer denies commands that invoke `systemd-run`, `systemctl`, `busctl` or
  `dbus-*`, and live verification checks whether Codex's sandbox blocks the bus socket.
- A scope that cannot be created (no user manager, systemd-run exits before exec) is a distinct
  `LAUNCH_BOUNDARY_UNAVAILABLE` failure, not a provider failure, and live execution is refused.

### D7. Eligibility of a live adapter

The runner accepts a provider adapter only when a recorded live verification exists for its exact
CLI version (MASTER_PLAN section 95 list plus the items added here), run under the user's
authorization. The `OfflineRunDriver` TEST-evidence rule is not changed.

### D8. Quota gate and Agent choice (base for M2-08)

Before each Attempt the runner takes a fresh read-only observation (under the profile lock, in a
scope, no model turn) for each candidate Agent's profile, in priority order, deduplicated by
account. A profile is eligible only when the observation is AVAILABLE with billing
SUBSCRIPTION_INCLUDED. Credit-holding (METERED) profiles stay ineligible, whatever the user's
credit switch says, until both exist: an in-turn guard that interrupts the turn on an
`account/rateLimits/updated` notification showing any window at or above the margin (90 percent)
or `ordinaryUsageAllowed` false, independent of `rateLimitReachedType` (observed null at 100
percent, section 96); and a live verification of whether plan exhaustion with credits present
draws credits. A pre-launch check alone never controls in-turn spending (Agent-Harness.md section
10). No eligible profile: the Task enters a quota wait with the earliest reset hint.

### D9. Resume and switch (mechanism for M2-07 and M2-08)

- Each Attempt records its `provider_session_ref` in a queryable column of the product runner's
  store, not only in receipt JSON. The offline storage and pre-turn binding foundation is
  independently accepted. Same-profile checkpoint continuation uses a fresh thread and is
  independently accepted offline; integrated M2-07/08 remain open, and native `thread/resume` is
  unsupported.
- Usage limit during a turn: the Attempt ends with a quota outcome; the runner checkpoints the
  workspace and selects another eligible Agent at once (new Step), or enters a quota wait.
- Crash or restart: leftover units are stopped and proven empty (D5, D6); the interrupted Attempt is
  closed with UNKNOWN effects; live actions without an outcome stay UNKNOWN; the workspace is
  checkpointed before anything continues.
- Same profile: each later Attempt starts a fresh `thread/start` on its pinned profile. Native
  `thread/resume` remains unsupported because Developer-mediated Codex resume cannot preserve the
  accepted mediation/settings contract. The durable `provider_session_ref` remains audit evidence;
  session files are never copied or linked between profiles.
- Every later Attempt receives the current pinned Task instructions, bounded workspace commits and
  the actual bounded diff against the workspace base, plus the previous Attempt's final message when
  recorded. This applies to same-profile retries and profile switches. Failure to inspect the
  workspace blocks the Attempt before invocation registration or provider dispatch; empty
  continuation context is never substituted.
- Quota wait: one observation at the reported reset time plus a small delay, not a polling timer; a
  reset time alone never proves availability; an unknown result backs off and shows as unknown.
- Effects: with network off and the Developer authorizer denying push, deploy and out-of-workspace
  writes, effects are expected to stay in the workspace, which the next Attempt inspects instead of
  replaying actions. This holds only as far as the authorizer and the provider sandbox hold, which
  live verification checks for approved commands.

## Slices

| Slice | Outcome | Files (owner) | Depends on | Review |
|---|---|---|---|---|
| M2-03b | Profile lock with fd passing (D5) and systemd scope launcher with exact child env and "scope cgroup empty" teardown (D6), used by the app-server client and the quota observer | new `providers/codex/launch.py`, `providers/codex/client.py`, `providers/codex/quota.py` and their tests | - | Opus |
| M2-03a | Live action journal (D3): adapter journal hook, invocation store v2 table, receipt and bundle rules, digest test; plus the adapter's use of the M2-03b lock and launcher | `providers/base.py`, `providers/codex/adapter.py`, `state/invocations.py`, `state/sqlite_invocations.py`, `core/run_projection.py` and their tests | M2-03b (adapter wiring only) | Opus |
| M2-03c | Project repository config, workspace manager, resolver and runner commits with neutralized git (D4) | new `core/workspaces.py`, project config contract addition and tests | - | Sonnet |
| M2-03d | Product runner: one Developer Step, multi-Attempt, Agent per profile, quota gate (D1, D2, D7, D8), first with the fake adapter, then Codex behind the eligibility gate | new runner modules | a, b, c | Opus |
| M2-07 / M2-08 | Fresh-thread checkpoint continuation, quota wait and profile switch; native `thread/resume` is unsupported (D9) | runner, adapter | M2-03d | Opus |
| M2-08b | In-turn credit guard (D8) | adapter | M2-03a | Opus |
| M2-02 | Developer authorizer rules, including the D6 bus-command denial | new authorizer module | user-approved Developer Role | Opus |
| Live | Live verification record for the earlier codex-cli release (D7), including bus reachability from the sandbox and credit draw at exhaustion | - | user authorization of model turns | lead + critic |

M2-03b and M2-03c have disjoint files and run in parallel; M2-03a may start its journal and store
work in parallel but owns `adapter.py` alone and wires in the lock and launcher after M2-03b is
accepted. The adapter's `process_terminated` reads the client's teardown result, whose meaning
M2-03b changes to "scope cgroup empty" without changing the client API. M2-03d starts after all
three are accepted.

## Open points

- The credit switch's limit semantics (amount, period) are defined with the M2-02 Spending Guard.
- Whether the Reviewer/Tester runs in the Developer's worktree or a read-only copy is decided with
  that Role (M2-09).

### D9 checkpoint continuation implementation status (2026-11-07)

The offline ProductRunner continuation now uses fresh Codex threads on the pinned profile, includes
the actual bounded patch against the workspace base, and fails closed when workspace inspection
fails. Focused fake-server coverage checks fresh thread starts, retained session references, and the
absence of `thread/resume`. This does not implement native resume, live execution, or complete M2.

### D10 provider process recovery evidence (accepted design)

The fixed Product child remains fake-only and supplies no ProcessBoundary. The accepted recovery
scan therefore keeps unresolved dispatched Attempts fenced. A profile-only boundary cannot prove
that a matching systemd unit belongs to the exact prior generation, and the active child cannot
reconstruct provider paths/settings from a mutable catalog. The accepted
[provider process-boundary protocol](PRODUCT_RUNTIME_PROCESS_BOUNDARY_PROTOCOL.md) requires a
generation-pinned recovery capsule and an exact durable process-use intent before every scope
launch. At baseline `d5f7785`, capsule retention, launch journaling and the standalone profile
recovery coordinator have accepted offline evidence (MASTER_PLAN sections 132-158). The
`CODEX_PROCESS_BOUND_V1` owner contract exists, but startup still selects `FIXED_FAKE_V1`.
Typed Runtime recovery authority, fixed-child provider composition and installed restart acceptance
remain open in M2-P1 through M2-P3; standalone evidence does not grant Runtime authority.
This adds a recovery-only exception to D5: after fresh proof that the prior Runtime owner is absent,
the recovery child may stop the exact journaled old scope under the Runtime owner lock even while
that scope holds its profile lock, then prove the cgroup empty and acquire the profile lock. Normal
launch and quota-observation cleanup still follows D5. No profile-wide wildcard cleanup is recovery
authority.
