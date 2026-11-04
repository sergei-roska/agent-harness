# M2 integration design: live Codex Tasks, resume and profile switching

Status: lead design draft, 2026-11-04, pending independent decision review. Covers M2-03 (adapter in
the Task path), the M2-07 resume and M2-08 switching mechanisms it must leave room for, and the
slices that implement them. Nothing here is implemented. Evidence: the context map of develop
`fcbefb8` (file references below), [Codex adapter](CODEX_ADAPTER.md),
[Codex quota](CODEX_QUOTA.md), [Codex profile home](CODEX_PROFILE_HOME.md) and the live login and
quota reads in [MASTER_PLAN](MASTER_PLAN.md) section 96.

## Principle

The user's target (MASTER_PLAN section 6): an agent does real work, the Harness resumes it and
switches accounts automatically; behavior is refined through use. Build from known components:
the provider's own sandbox, approvals and thread resume; git worktrees for Task workspaces; kernel
file locks; a systemd user scope (cgroup) for process ownership; LangGraph for the workflow. Do not
build Harness replacements for what these already do.

## Current state (gaps that matter)

- The only Task path is the fixture owner -> lane -> visit -> `run_fixture_task` ->
  `OfflineRunDriver` (`runtime/fixture_visit.py:503-507` hard-wires the fake adapter). It is
  test-only by design and assumes a single Attempt (`core/offline_run.py:730-743`) and adapters with
  TEST evidence (`core/offline_run.py:702-728`).
- The invocation plan is frozen at registration; `ProviderInvocationReceipt.validate_response`
  (`state/invocations.py:68-72`) rejects any response action that is not a planned intent, and the
  Run bundle checks (`state/sqlite_invocations.py:240-243`, `core/run_projection.py:378-388`) require
  every action to be journaled there. Codex mints approval intents during the turn
  (`providers/codex/adapter.py:1049-1110`), so a real Codex receipt with any approval cannot be
  recorded today.
- No per-Task working directory exists; `workspace_ref` is an opaque string with no resolver.
- No per-profile lock; the adapter doc requires callers to serialize per profile.
- Process-group teardown is best effort; a receipt settles only when the group is proven gone
  (`adapter.py:1313`), otherwise NEEDS_RECONCILIATION.
- `provider_session_ref` is stored only inside receipt JSON; nothing reads it. Quota observations
  are consumed nowhere in dispatch.

## Decisions

### D1. A product Task runner, separate from the fixture path

A new product runner executes real Tasks. It reuses the generic contracts and stores (Task store,
execution store with multiple Attempts per Step, invocation store, artifact store, closure) and the
journal order proven by the offline driver: register invocation -> mark dispatched -> execute ->
record response. It does not extend `OfflineRunDriver` or the fixture owner, lane and visit, which
stay test-only and unchanged. Reason: the fixture path encodes fixture-only rules (planned actions
only, single Attempt, TEST evidence, fixture catalogs); bending it would weaken accepted invariants
and still not give resume or switching.

The workflow graph (LangGraph, SQLite checkpointer, single writer = the Task's runner lock) has the
nodes: prepare workspace -> select profile -> run Developer Attempt -> (later, M2-09) run
Reviewer/Tester Attempt -> close. A Step may have several Attempts; each Attempt is one Codex
thread/turn on one profile.

### D2. Live action journal (additive invocation-store extension)

An invocation plan gains `live_actions: "NONE" | "PROVIDER_REQUESTED"` (default NONE keeps every
existing digest and rule). For PROVIDER_REQUESTED, the runner's authorizer wrapper appends each
approval intent and the Harness decision to an append-only `invocation_live_actions` table
(invocation_id, sequence, intent JSON, decision, reason, decided_at) and commits it BEFORE the
answer is sent to the provider. A crash between commit and answer leaves a decided intent whose
answer may not have reached the provider; reconciliation treats its outcome as UNKNOWN. Receipt
validation and the Run-bundle checks accept a response action that equals a planned intent or a
journaled live intent of the same invocation, in sequence order, and nothing else. Outcomes stay as
observed (UNKNOWN unless verified). Schema change: one new table, no change to existing rows; the
store version and a migration test follow the existing store conventions.

### D3. Task workspace = git worktree

A Project definition names a local git repository and a base branch (configuration, not
discovered). For each Task the runner creates `<state_root>/workspaces/<task_id>` as a worktree on
branch `harness/<task_id>` from the base branch, owned 0700. `workspace_ref` resolves to that path
through a single resolver; the Codex adapter's `workspace_resolver` uses it. The Task result is the
commits on that branch plus the change report; the Harness never pushes, merges or deletes the
branch (the user does). The worktree is removed only after closure and only when it has no
uncommitted changes. The workspace, not the provider session, is the authoritative state of the
work: every new Attempt inspects it (git status, log against base) before continuing.

### D4. One profile, one execution at a time

A kernel `flock` on `<profiles_root>/<profile_id>/profile.lock` (next to, not inside, CODEX_HOME,
so the home integrity check is unaffected) is taken non-blocking before launch and held until
teardown is complete. Busy means the profile is not eligible now; the runner picks another profile
or waits. The quota observer takes the same lock, so a read never runs beside a live turn of the
same account.

### D5. Owned process boundary: systemd user scope

The app-server starts inside a transient systemd user scope (`systemd-run --user --scope
--unit=agent-harness-attempt-<attempt_id> ...`) with the explicit environment from
`build_child_environment`. Teardown keeps the current stdin-close / SIGTERM / SIGKILL ladder and
then stops the unit; containment is proven when the unit is inactive and its cgroup has no
processes. A leftover unit with the Attempt's name found at restart identifies the orphan
precisely (no PID-reuse guessing). If the user systemd manager is unavailable, live execution is
unsupported and refused. This turns `process_terminated` from best effort into a checked fact, so
receipts can settle.

### D6. Eligibility of a live adapter

The runner accepts a provider adapter only when a recorded live verification exists for its exact
CLI version (the checks listed in MASTER_PLAN section 95, run under the user's authorization).
Until then Codex is refused by the product runner, exactly as unknown billing is. The
`OfflineRunDriver` TEST-evidence rule is not changed.

### D7. Quota gate and profile choice (base for M2-08)

Before each Attempt the runner takes a fresh read-only observation (under the profile lock, no
model turn) for each candidate profile of the Agent's provider, in the configured priority order.
A profile is eligible when the observation is AVAILABLE and either billing is
SUBSCRIPTION_INCLUDED, or the account holds credits, the profile's "allow credit use" switch is off
and every window is below 90 percent used (MASTER_PLAN section 96). Credit use with the switch on
waits for the M2-02 Spending Guard limit. `rateLimitReachedType` is not relied on (section 96). No
eligible profile: the Task enters a quota wait recording the earliest reset hint.

### D8. Resume and switch (mechanism for M2-07 and M2-08)

- Each Attempt records `profile_id` (already in `AttemptRecord`) and its `provider_session_ref`
  in a queryable column, not only in receipt JSON.
- Usage limit during a turn (adapter reports VERIFIED_QUOTA exhaustion): the Attempt ends with a
  quota outcome; the runner selects another eligible profile at once, or enters a quota wait.
- Crash or restart: the leftover scope unit is stopped and proven empty (D5); the interrupted
  Attempt is closed with UNKNOWN effects; its live actions without an outcome stay UNKNOWN.
- Continuing work: on the same profile, `thread/resume` with the stored thread id, then a
  continue turn; on another profile, a new thread whose prompt carries the Task text, the current
  workspace state (D3) and the previous Attempt's final agent message when one was recorded. Codex
  threads are per account, so switching never copies session files between homes.
- Quota wait: one observation is scheduled at the reported reset time (plus a small delay), not a
  polling timer; the reset time alone never proves availability. A failed or unknown observation
  backs off and is shown in the UI as unknown.
- Ambiguous effects: network is off and pushes are forbidden by the Role, so effects are limited
  to the workspace, which the next Attempt inspects instead of replaying actions.

## Slices

| Slice | Outcome | Depends on | Risk review |
|---|---|---|---|
| M2-03a | Live action journal (D2): plan field, table, receipt and bundle rules, migration | - | Opus (persistent format) |
| M2-03b | Profile lock (D4) and systemd scope launcher with checked containment (D5) for the Codex client and quota observer | - | Opus (process lifetime) |
| M2-03c | Project repository config, workspace manager and resolver (D3) | - | Sonnet |
| M2-03d | Product Task runner, single Developer Step, multi-Attempt, quota gate and profile choice (D1, D6, D7), first with the fake adapter, then Codex behind the eligibility gate | a, b, c | Opus (integration) |
| M2-07 / M2-08 | Resume, quota wait and switch (D8) on top of M2-03d | M2-03d | Opus |
| M2-02 | Developer authorizer rules | user-approved Developer Role | Opus |
| Live | Live verification record for codex-cli 0.166.0 (D6) | user authorization of model turns | lead + critic |

M2-03a, b and c have disjoint files and run in parallel. M2-03d starts after all three are accepted.

## Open points

- The user's credit-switch limit semantics (amount, period) are defined with M2-02 Spending Guard.
- Whether the Reviewer/Tester runs in the Developer's worktree or a read-only copy is decided with
  that Role (M2-09).
