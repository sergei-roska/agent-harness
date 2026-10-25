# Agent Harness - Master Plan

Status: M0-01 through M0-03 are complete after independent acceptance. M0-05 has an accepted test-only recovery experiment and M0-06 has an accepted local lifecycle design; M0-04 and M0-07 remain open. M1-01 interfaces and M1-02 standalone SQLite configuration persistence passed acceptance; M1-03 offline fake execution passed acceptance; M1-04a standalone per-Run execution persistence is independently accepted; M1-04b provider invocation persistence is independently accepted; M1-04c offline graph reconciliation/checkpoint projection is independently accepted; M1-04d standalone artifact-byte persistence and verification is independently accepted; M1-04e deterministic fixture evaluation, M1-04f bounded Task journal, M1-04g scoped history, M1-04h artifact/report publication, M1-04i terminal Run projection and M1-04j journal closure evidence, the M1-04k closure coordinator and the M1-04l fixture Task graph are independently accepted; the M1-04 offline milestone passed independent acceptance; product acceptance remains open. The local Control Plane bootstrap exists; M1-05 and product UI/Runtime workflows remain incomplete. Development resumed with fresh quota evidence.

The [specification](../Agent-Harness.md) defines the full product target. This plan defines delivery order and evidence. [Architecture Decisions](ARCHITECTURE_DECISIONS.md) distinguishes accepted constraints from proposed mechanisms. [UI Design Brief](UI_DESIGN_BRIEF.md) defines the required visual direction. [AGENTS.md](../AGENTS.md) governs contributor behavior.

## 1. Delivery boundaries

Preparation on `main` is complete. Implementation proceeds in topic-branch worktrees based on `develop`, integrates into `develop`, and reaches `main` only through user-selected promotion. Remote pushes require explicit user authorization.

Every batch has one outcome, explicit dependencies, an owner, affected interfaces, and evidence. Independent batches can run in parallel with disjoint ownership. A dependency is not satisfied by a stub presented as production behavior. Keep a milestone open until its acceptance evidence exists.

Each product Role has its own collaborative development cycle with the user. Role names in the specification are examples. No bulk Role implementation is scheduled.

## 2. First-release candidate

The proposed first-release cut is the safe one-provider milestone, M2. Exact feature selection remains the user's decision. The rest of the platform roadmap does not automatically enter the first release or `main`.

The candidate includes:

- One configured project using the first individually developed and accepted product Role and one verified provider/profile.
- A considered neumorphic interface, light/dark themes, convenient navigation, project configuration, and an effective-context preview.
- Separate Control Plane and Runtime lifecycle; task submission, status, validated results, cancellation, and a visible reason for waiting or failure.
- SQLite configuration/task persistence, restart reconciliation, bounded execution, provider isolation, action authorization, secret handling, and Spending Guard.
- Honest handling of unsupported capability, unknown billing, stale quota data, and ambiguous external outcomes.

Advanced profile allocation, a second provider, delegated agents, integration catalogs, dynamic skills, extension factories, and distributed workers are subsequent increments. They must not be bundled into a release promotion merely because they are present on `develop`. Safety and recovery are part of the baseline.

## 3. Work-item contract

Before starting an implementation item, record its ID, objective, dependencies, owned files/worktree, acceptance criteria, and relevant failure scenarios. At completion, record the commit, actual checks/results, limitations, and review outcome. Update [README.md](../README.md) in the same change when the result affects its current status, essential constraints, setup, operation, or verification information. Keep evidence beside the relevant work item or in a linked report; do not create an undocumented alternative requirements source.

The tables below are a backlog, not a record of completed implementation. M0 experiments are separately scoped activities. Product-role design and visual review require the user's participation; safe infrastructure work may continue while their decisions are pending.

## 4. M0 - Contracts and feasibility

| ID | Outcome | Dependency | Required evidence |
| --- | --- | --- | --- |
| M0-01 | Select supported Python/library versions, package/lock tooling, formatter, lint and type checks | None | Compatible pinned toolchain, reproducible setup/check commands; do not inherit the host interpreter by accident |
| M0-02 | Define Project, Role, Agent, Profile, Task, Run, Step, Attempt, Action, Approval, Artifact and snapshot schemas | None | Versioned schemas, IDs, ownership and lifecycle invariants, invalid-input examples |
| M0-03 | Define provider capability, result, event and error contracts | M0-02 | Distinct auth/quota/transient/timeout/cancel/unknown-outcome cases and unsupported-capability handling |
| M0-04 | Independently verify the first provider's execution/auth/isolation/billing controls | M0-03; scoped experiment authorization | Versioned capability matrix, sanitized fixtures, exact supported invocation, poisoned-native-config and billing evidence |
| M0-05 | Prototype TaskStore/checkpointer ordering and action receipts using fake execution | M0-02 | Crash matrix demonstrating reconciliation at every write boundary |
| M0-06 | Define deployment/start-stop, process ownership, limits and workspace policy | M0-02 | Initial local-development baseline, single-owner design, stop/restart/cancel contract; remote exposure remains gated |
| M0-07 | Agree the first UI visual direction and navigation with the user | Design brief | Representative light/dark screens, semantic tokens, navigation flow and interaction states |

M0-01 is complete in `chore/m0-01-toolchain`: Python 3.13.12 is pinned in `.python-version`, and uv 0.11.3 was tested and documented; the lock resolves FastAPI 0.161.1, Pydantic 2.14.1, LangGraph 1.2.16 and SQLite checkpoint support 3.1.2. `uv sync --locked`, Ruff lint/format checks, strict mypy, two compatibility tests, wheel/sdist build, and an isolated wheel import passed. Full versions and exact commands are in [Architecture Decisions](ARCHITECTURE_DECISIONS.md) and [README.md](../README.md). This does not complete M0 or claim product behavior.

M0-02a is complete in `feat/m0-02-config-contracts`: immutable versioned Pydantic configuration definitions and an effective snapshot, including explicitly embedded Harness-owned global instructions, are implemented and tested. The companion M0-02b slice also passed acceptance. See [Configuration and Execution Contracts](CONTRACTS.md). These contracts do not implement persistence, runtime authorization, or a product Role.

M0-02b adds the pure execution-record models and one-run reference validation. Independent review passed all 72 tests and tooling/build checks; a separate challenger passed 50 targeted probes. M0-02 is complete. The implementation records data and claimed evidence only; it does not provide persistence, history lookup, dispatch, state-transition authority, or runtime enforcement.

M0-03 is complete in `feat/m0-03-provider-contracts`, source commit `ea4fcab`: immutable provider/adapter identity, capability/evidence, bounded request, typed event/result/error and independent quota/billing observation data contracts. Pure validators check request lineage and required support. Independent acceptance passed after regression checks for unresolved timeout/cancellation causes, delayed terminal events, and missing terminal receipts. Verification: 43 provider tests, 115 full-suite tests, locked sync, Ruff lint/format, strict typing, wheel/sdist, and isolated installed-wheel import with all 37 public model schemas. No live adapter, model execution, authorization, scheduler or recovery behavior is implemented.

M0-05 is complete as a bounded test-only experiment in `test/m0-05-recovery-prototype`, source commit `e4c142f`. Separate SQLite journal, real LangGraph checkpointer and fake-effect stores demonstrate 12 before/after protocol commit faults plus a committed pending-node-output crash. Receipt reuse, explicit ambiguity waiting, current fake permission checks and cross-store validation before projection passed independent acceptance. Seven focused tests and the full 122-test suite passed with locked sync, Ruff lint/format, strict typing and distribution build. Production TaskStore, migrations, Runtime ownership, live enforcement and real-provider recovery remain unimplemented. See [Recovery Prototype](research/RECOVERY_PROTOTYPE.md).

M0-06 is complete as a reviewed local-development lifecycle design, source commit `9cc5335`: separate Control Plane/Runtime authority, durable command idempotency and generation fencing, one owner/serialized execution, bounded stop/restart/cancel semantics, orphan/containment and workspace policy, and failure-path implementation gates. Structural checks and independent design acceptance passed; no new application behavior/test or provider containment support is claimed. See [Local Runtime Lifecycle](LOCAL_RUNTIME_LIFECYCLE.md).

M1-01a/M1-02 is complete in `feat/sqlite-configuration-store`, source commit `1af7b4f`: a synchronous ConfigurationStore boundary and owned schema-v1 SQLite adapter preserve immutable Project revisions and scoped snapshots. Atomic expected-head writes, idempotent replay, rollback-as-new-revision, payload/reference validation, concurrent initialization and transaction crash gaps passed independent acceptance. Fifteen focused tests, 137 full-suite tests, locked sync, Ruff lint/format, strict typing, build and a source-external installed-wheel save/reopen check passed. TaskStore/history remains M1-01b; this store is not wired to HTTP/UI or Runtime. See [Configuration Storage](STORAGE.md).

M1-01b is complete as an interface/validation slice, source commit `3aaf7d3`: immutable per-Run storage request/record/receipt contracts, complete write-receipt matching and exact scoped artifact resolution through a history port. Prior-Run artifacts of the same Task are supported without reading locators or asserting byte truth. Eleven focused tests, 148 full tests and tooling/build/installed-wheel checks passed independent acceptance. CAS/idempotency/atomicity remain future backend obligations; no TaskStore/history persistence or global current-Task authority is implemented. See [Execution Storage Boundary](EXECUTION_STORAGE.md).

M1-04a is complete as a standalone per-Run SQLite execution journal/history backend, source commit `e76f4db`. Twenty-one focused tests and the combined 194-test suite, tooling/build/installed-wheel checks and independent persistence-risk acceptance passed. Graph integration/reconciliation, global current-Task authority and artifact-byte validation remain open. See [Execution Storage](EXECUTION_STORAGE.md).

M1-04b is complete as a standalone typed provider invocation journal, source commit `935a24f`. Twenty-four focused tests and the combined 218-test suite, tooling/build/installed-wheel checks and independent persistence-risk acceptance passed. Complete requests/responses are retained before graph integration; a response receipt is not Task acceptance or retry authority. See [Provider Invocations](PROVIDER_INVOCATIONS.md).

M1-04c is complete as a bounded one-Attempt offline graph bridge, source commit `a008070`. Forty-three focused tests and the combined 267-test suite, tooling/build/installed-wheel checks and independent recovery/concurrency acceptance passed. It binds retained responses and pending/final checkpoints under one local owner and projects only the Run checkpoint reference. Task lifecycle/evaluation, artifact-byte verification and product Runtime remain open. See [Offline Run Graph](OFFLINE_RUN_GRAPH.md).

M1-04d is complete as a standalone artifact-content store, source commit `ed2978c`. Twenty-two focused tests and the combined 289-test suite, tooling/build/installed-wheel checks and independent persistence-risk acceptance passed. It stores complete scoped ArtifactRecord metadata and bounded bytes in one immutable SQLite row and independently verifies size/SHA-256 through exact execution history. Automatic metadata publication, graph integration with content, Task lifecycle/evaluation and product Runtime remain open. See [Artifact Content Storage](ARTIFACT_CONTENT.md).

M1-04e is complete as a deterministic fixture artifact evaluator, source commit `207952e`. Fourteen focused tests and 308 full-suite tests, tooling/build/installed-wheel checks and independent acceptance passed. It compares verified historical bytes to explicitly pinned test-only expectations and computes an immutable report. It does not publish reports or transition/accept Tasks. See [Task Evaluation](TASK_EVALUATION.md).

M1-03 is complete as an explicitly opted-in offline fixture boundary, source commit `62b19ed`. The async adapter validates request/action identity and capabilities, produces typed scenarios/events/results, handles cooperative timeout/cancellation and caller cleanup, and applies a default-deny live policy before each simulated action. Twenty-five focused tests, the combined 173-test suite, tooling/build/installed-wheel checks and independent review passed. There is no native CLI/model/network access, real enforcement proof or Task completion claim. See [Offline Fake Provider](FAKE_PROVIDER.md).

A separately requested local launcher slice provides `./launcher.sh`, loopback health, and FastAPI technical docs. It is bootstrap functionality only and does not complete M1-05 or M1-06; it creates no tasks, Runtime owner, product Role, provider connection, or UI workflow.

Do not block safe schemas or fake-provider experiments on provider availability. Do not treat read-only protocol inspection as permission to run a model. An actual model probe requires explicit authorization and billing classification. The prior prototype is reference evidence only; see [quota research](research/QUOTA_REFERENCE.md).

M0 exit: contracts needed by M1 are reviewable and coherent. A live-provider capability may remain unsupported without preventing M1.

## 5. M1 - Fake-provider end-to-end slice

Build the smallest useful task path across storage, Runtime and UI. Use a test-only Role fixture; do not manufacture a production Role to complete this milestone.

| ID | Outcome | Dependency | Required evidence |
| --- | --- | --- | --- |
| M1-01 | Configuration and per-Run execution-store/history interfaces complete; actual execution persistence remains M1-04 | M0-02 | Import/setup checks and focused validation tests |
| M1-02 | Owned SQLite schema, versioned project configuration and snapshots | M1-01a configuration storage boundary | Isolated project fixtures; rollback creates a new effective version without mutating running snapshots |
| M1-03 | Fake provider, typed outcomes and safe action-policy boundary | M0-03, M1-01 | Success, quota, auth error, timeout, cancellation and unknown-outcome fixtures; unsafe fake action denied |
| M1-04 | LangGraph task path and TaskStore/checkpointer reconciliation | M0-05, M1-02/03 | Create -> validate -> execute -> persist -> evaluate -> finish; restart and crash-gap cases |
| M1-05 | Product Control Plane and separately controlled Runtime; local bootstrap alone is partial | M0-06, M1-04 | Configuration remains usable while execution is stopped; duplicate starts do not create duplicate owners |
| M1-06 | Themed application shell, project/instruction forms, preview and task/result flow | M0-07, M1-02/05 | Light/dark screenshots, working navigation, keyboard states, actual fake-task result and clear empty/error states |

M1 exit: a fake task can be submitted, inspected, cancelled and recovered. Project settings do not leak, unsafe simulated actions are denied, and the UI reflects actual state. This is an offline development milestone, not a live first release.

## 6. R0 - Develop the first product Role with the user

This is a per-Role lane, not a bulk catalog milestone. Start with the user's selected Role and use the same lifecycle for every later Role.

1. Discuss purpose, intended projects, boundaries, and what the Role must ask the user.
2. Draft one Role specification, including inputs/outputs, base instructions, tools/permissions, skill requirements, delegation rules if any, and resource limits.
3. Agree representative tasks, evaluation criteria, failure cases and prohibited behavior with the user.
4. Implement only that Role on its own topic branch/worktree using existing contracts.
5. Review behavior and evidence with the user, revise, and record acceptance before activation.

Suggested artifact: `docs/roles/<role-id>.md` linked to its source-defined version. The Role implementation, examples, and acceptance evidence must remain independently reviewable. Development-session worker/critic instructions are not a starting product Role definition.

The first accepted Role gates the first real user task in M2. Future Roles do not gate unrelated infrastructure work.

## 7. M2 - One real provider and the basic release candidate

| ID | Outcome | Dependency | Required evidence |
| --- | --- | --- | --- |
| M2-01 | First adapter with explicit Harness-owned profile/config and structured execution | M0-04, M1-03 | No ambient CLI-home/repository instructions, hooks, MCP, skills, sessions, credentials or billing configuration are loaded |
| M2-02 | Enforceable action authorization, Spending Guard and scoped approvals | M2-01, approved boundary contract | Denied tools/writes cannot bypass the boundary; unknown billing is blocked; revocation and changed action arguments invalidate permission |
| M2-03 | Real task path, bounded process execution, cancellation and diagnostics | M1-04/05, M2-01/02, R0 | Accepted Role completes one representative task with independently validated artifacts; process-tree cancellation and timeout work |
| M2-04 | Crash/quota/auth/partial-effect handling with real adapter fixtures and scoped integration evidence | M0-05, M2-03 | No blind replay after an ambiguous effect; process identity checked before cleanup; observed quota exhaustion records a safe wait |
| M2-05 | Finish first-release UI workflows and operating documentation | M1-06, M2-03/04 | Both themes, readable states, working navigation, known limitations, startup/stop/recovery instructions |
| M2-06 | User review of the minimal release candidate | M2-01 through M2-05 | Explicit component list, baseline commit, acceptance evidence and remaining limitations |

M2 exit: a working one-provider Harness can be demonstrated without unverified isolation or spending claims. Quota waiting at this point does not require automatic switching or automatic resume. A provider that cannot satisfy isolation is unsupported; do not silently substitute a paid API or import native CLI configuration to pass the milestone.

No milestone exit automatically merges or pushes into `main`. Keep the selected candidate commit identifiable on `develop`; prepare a promotion only when the user requests it.

## 8. Later increments on develop

| Milestone | Ordered work | Exit evidence |
| --- | --- | --- |
| M3 | Independently verify second adapter/profile isolation; add shared-profile/bucket accounting; then agent assignment/delegation and bounded quota switch/wait/resume | Atomic capacity claims, stale/unknown observation behavior, cancelled descendants, portable handoff, no session/config inheritance |
| M4 | Freeze extension manifests; implement validated Plugin/MCP registration and activation; apply project/tool allowlists and connection preflight | Disabled tool unreachable; required connection failure blocks affected configuration; optional failure is visible; immutable artifact identities pinned from activation |
| M5 | Implement skill metadata/matrix, compatibility, required/forbidden rules, dependency/conflict resolution and context-budgeted selection | Deterministic boundary cases, explained inclusion/exclusion, visible overflow, accounted selection cost |
| M6 | Use normal Projects for skill/MCP/plugin factories; extend tested activation, artifact history and rollback | Generated code is not auto-activated; rollback preserves existing run artifacts and live revocation |
| M7 | Reassess PostgreSQL and distributed workers only when measured operation requires them | Migration/rollback plan, ownership and crash evidence across the changed deployment boundary |

Each additional product Role goes through R0 independently. Full catalogs, remote multi-user deployment and automatic top-up are not implied first-release requirements.

## 9. Verification strategy

- Pure contracts and policy: focused tests of invalid configuration, permissions, instruction assembly and status transitions.
- Durable execution: disposable SQLite stores, restart at each journal/checkpoint gap, duplicate submission, stale ownership and ambiguous effect handling.
- Providers: recorded sanitized event fixtures and fake-process tests first; independently scoped live checks only after authorization and safety gates.
- Isolation: poisoned native homes/repository files, ambient credentials, hooks and MCP/skill discovery must not affect Harness execution. Test both launch and resumed runs.
- Concurrency: shared-profile slots, two simultaneous task claims, workspace ownership, lease expiry and cancellation before increasing throughput.
- UI: representative browser flows and visual review in both themes, keyboard navigation, responsive layout, real empty/stale/wait/error/approval states.
- Role behavior: user-agreed evaluation tasks for each Role, with separate acceptance evidence and no automatic approval of the next Role.

Risky contracts need independent review. Add adversarial probes when a concrete failure hypothesis remains. Do not add a broad test suite for a reversible text edit or repeat passing checks without a changed risk.

## 10. Current delivery status

- M0-01 package/toolchain, both M0-02 contract slices, M0-03 provider exchange contracts the M0-05 test-only recovery experiment and M0-06 local lifecycle design passed acceptance. M0-04 and M0-07 remain open.
- The local launcher/bootstrap is not a product application, Runtime, provider adapter, accepted Role, or UI; M1-05 remains partial.
- `develop` is the active integration branch; implementation stays in dedicated topic worktrees and `main` remains a user-promoted release branch.
- M1-01a/M1-02 SQLite configuration persistence passed acceptance. M1-03 offline fake execution is accepted; the M1-04a per-Run backend is independently accepted; M1-04b provider invocation persistence is independently accepted; M1-04c offline graph reconciliation/checkpoint projection is independently accepted; M1-04d standalone artifact-byte persistence and verification is independently accepted. M1-04e deterministic fixture evaluation, M1-04f bounded Task journal, M1-04g scoped history, M1-04h artifact/report publication, M1-04i terminal Run projection and M1-04j journal closure evidence, the M1-04k closure coordinator and the M1-04l fixture Task graph are independently accepted; the [M1-04 offline milestone passed independent acceptance](M1_04_ACCEPTANCE.md). F03 fixture-graph follow-ups are complete; the M1-05 implementation sequence and pure contract design are independently accepted; the next work is M1-05a data contracts; scoped M0-04 feasibility and M0-07 visual review remain gated. M0 remains open until that evidence exists.

External evidence behind the small-batch policy: [DORA: Working in small batches](https://dora.dev/capabilities/working-in-small-batches/). The user explicitly accepted small cohesive batches, parallel independent work, and separate collaborative Role development.

## 11. Development handoff

- Session 2026-10-25 (Codex lead): resumed from clean `develop` at `53098a6`. Supported read-only Codex CLI 0.164.0 `account/rateLimits/read` at `2026-10-25T03:12:14Z` reported 87 percent five-hour and 68 percent weekly remaining; no thread or model turn was started. The earlier pause is lifted. Independent M1-04 milestone acceptance passed on `docs/m1-04-acceptance`; all 735 tests and required checks passed. F03 fixture-graph follow-ups also passed independent review, with 749 tests and required checks. The M1-05 implementation sequence passed independent decision review; the next work is M1-05a pure lifecycle data contracts. A supported read-only observation at `2026-10-25T03:33:31Z` reported 50 percent five-hour and 62 percent weekly remaining, without a model turn; development is not quota-paused. Current critic routing follows the developer delegation policy.
- Session 2026-10-23/24 (Claude Code lead): five-hour usage readings from the Claude Code status line stayed at or below 52 percent used, including after a window reset; M1-04h through M1-04l were designed, reviewed, implemented and accepted. The last acceptance ended at 79 percent five-hour used (`2026-10-23T23:27Z`); per the lead pacing rule no new slice was started, and the owner asked to shut the machine down after M1-04l.
- Earlier resume: Codex CLI 0.164.0 `account/rateLimits/read` at `2026-10-23T19:27:33Z` reported 99 percent five-hour and 100 percent weekly remaining. No thread or model turn was started. The previous pause is lifted; M1-04d standalone artifact-byte persistence is now complete.
- Previous pause: after finishing M1-04c, the same supported read-only method at `2026-10-23T19:20:05Z` reported 9 percent five-hour and 86 percent weekly remaining. The active slice was complete and new batches were paused until the current resume observation.
- Earlier pause source: the user reported 5 percent remaining in the five-hour window on 2026-10-23. This is a development-session policy, not a product Runtime quota setting.
- Earlier resume evidence: Codex CLI 0.164.0 `account/rateLimits/read` at `2026-10-23T14:17:50Z` returned 98 percent remaining for the 300-minute window and 84 percent for the 10080-minute window. No thread or model turn was started. These readings and pauses are historical; the latest session observation above governs resumed development.
- Accepted work: M0-01 toolchain, M0-02 configuration/execution data contracts, M0-03 provider exchange contracts (`ea4fcab`), M0-05 recovery research (`e4c142f`), M0-06 local lifecycle design (`9cc5335`), M1-01a/M1-02 configuration storage (`1af7b4f`), M1-01b execution interfaces (`3aaf7d3`), M1-03 offline fake provider (`62b19ed`), M1-04a per-Run execution persistence (`e76f4db`), M1-04b provider invocation journal (`935a24f`), F01 SQLite capacity classification (`872fc3a`), M1-04c offline graph bridge (`a008070`), M1-04d artifact content (`ed2978c`), F02 distinct artifact identity (`a616e32`), M1-04e fixture evaluation (`207952e`), M1-04f bounded Task journal (`281098b`), M1-04g scoped history (`78cd6b0`), M1-04h artifact/report publication (`ba1f466`), M1-04i terminal Run projection (`a07a547`, `bbbe916`), M1-04j journal closure evidence (`ea86c26`, `1210133`, `ee4a0df`), M1-04k closure coordinator (`af78ae5`), M1-04l fixture Task graph (`d880e19`), independent M1-04 milestone acceptance (`8db5c44`), F03 fixture-graph follow-ups (`ede1416`), and the separately requested local launcher/bootstrap. Current validation: 749 tests, lint/format, strict typing, lock/build/isolated wheel checks. M0-02 also passed 50 targeted adversarial probes; that count applies only to M0-02.
- Developer tooling: the user authorized task-needed MCP and project skills setup, including repository `.codex` configuration. No additional developer MCP or skill installation was needed through M1-04c. Developer tooling remains separate from Harness-owned product Runtime configuration.
- Local start: `./launcher.sh`, with API docs at `http://127.0.0.1:8000/docs`; it does not start product Runtime or execute tasks. Ctrl-C stops the server.
- Next work, subject to the AGENTS.md fresh-quota policy: implement M1-05a pure Runtime lifecycle contracts from the accepted [M1-05 implementation sequence](RUNTIME_CONTROL_DESIGN.md), then independently review the M1-05b control-journal protocol before backend implementation. The M1-04 offline milestone (section 32) and F03 fixture-graph follow-ups N1-N5 (section 33) are complete. M1 exit remains open: product submission/cancellation, Runtime ownership and UI are not implemented. M0-04 live-provider feasibility requires scoped experiment authorization; M0-07 visual review and individually developed product Roles require user collaboration. No live-provider or product-acceptance claim follows from the fake path.
- Resume work from `develop` using a new topic branch/worktree. Preserve `main` as the user-promoted release branch and keep README status current.

## 12. M0-03 delivery record

- Objective: versioned provider-neutral capability, execution request, event, result and error data contracts for the offline fake-provider lane.
- Dependency and baseline: completed M0-02; `develop` at `73d8ed0`.
- Ownership: lead owns Git, README, plan, architecture status and AGENTS status; one implementation worker owns the new provider contract module, its exports, focused tests and CONTRACTS documentation. Worktree: `../agent-harness-worktrees/m0-03-provider-contracts`, branch `feat/m0-03-provider-contracts`.
- Acceptance: immutable strict JSON-round-trippable models; pinned provider/adapter identities and execution lineage; explicit unsupported/unknown capability behavior; distinct auth, quota, transient, timeout, cancellation and unknown-outcome cases; typed correlated events/results; no provider success implies Task acceptance, retry permission, isolation or billing authority.
- Failure evidence: malformed versions/scalars, mismatched identities/scope, unsupported required capabilities, contradictory terminal outcomes, chronology/event ordering, duplicate identities and mutable input. All fixtures are offline and test-only.
- Verification: locked sync, focused and full pytest, Ruff lint/format, strict mypy, wheel/sdist and isolated import; independent acceptance of the shared contracts.
- Exclusions: live adapters or model calls, process execution, preflight authorization, Spending Guard, quota scheduler, persistence/recovery, product Roles and UI.
- Status: complete after independent acceptance. Source commit: `ea4fcab`. Checks: locked sync, Ruff lint/format, strict mypy, 43 focused provider tests, 115 full-suite tests, wheel/sdist and isolated installed-wheel import/schema checks passed. Review confirmed uncertain timeout/cancellation causes, delayed terminal events and result-only/progress-prefix streams without weakening identity, ordering or outcome validation. Provider feasibility remains unverified.

## 13. M0-05 delivery record

- Objective: demonstrate journal-first recovery across separate business records, a real LangGraph SQLite checkpointer, and a disposable fake external-effect ledger.
- Baseline/dependency: `develop` at `d261a3e`; accepted M0-02 ActionIntent/fingerprints and M0-03 exchange semantics. No live provider prerequisite.
- Ownership/worktree: lead owns Git, README, AGENTS, MASTER_PLAN, ARCHITECTURE_DECISIONS and CONTRACTS status; one worker owns `tests/test_recovery_prototype.py` and `docs/research/RECOVERY_PROTOTYPE.md`. Branch `test/m0-05-recovery-prototype`, worktree `../agent-harness-worktrees/m0-05-recovery-prototype`.
- Acceptance: real close/reopen and abrupt child-process exit evidence at each logical intent/dispatch/fake-effect/receipt/checkpoint/projection commit boundary; stable action identity; replay of a receipt without another effect invocation; lookup-based reconciliation or explicit wait for dispatched/ambiguous actions; inconsistent graph/journal state blocked; current fake restrictions checked before resumed dispatch.
- Verification: focused crash matrix, appropriate negative cases, full existing suite, locked sync, Ruff, strict typing, build, independent risk review. SQLite databases and fake effects stay in pytest temporary directories.
- Exclusions: production TaskStore/schema migrations, Runtime, scheduling/concurrency ownership, live providers, real external effects, product Roles, UI, hardware/power-loss durability and exactly-once claims.
- Status: complete after independent acceptance; source commit `e4c142f`. Seven focused tests and 122 full-suite tests passed, with locked sync, Ruff lint/format, strict typing, wheel/sdist and diff checks. The installed wheel excludes the prototype, while the sdist includes its source and research document.
- Additional failure evidence: a real `aput_writes` success commit can survive while the raw checkpoint still contains only input. Recovery validates pending success against the journal before resume and rechecks the effective result, final durable checkpoint and current journal receipt before projection. The missing/conflicting-receipt reproductions now block without another fake invocation.
- Development quota at batch start: fresh supported observation at `2026-10-23T15:39:35Z` showed 84 percent remaining for five hours and 82 percent weekly; no model probe. This is historical development evidence, not a current quota or product Runtime setting.

## 14. M0-06 delivery record

- Objective: define the local-development deployment, durable command/state, single-owner fencing, bounded start/stop/cancel, orphan recovery and serialized workspace contract.
- Baseline: `develop` at `f0b57ce`; accepted M0-02/03 data and M0-05 fake recovery evidence.
- Ownership: lead owns all changes in `../agent-harness-worktrees/m0-06-local-lifecycle`, branch `docs/m0-06-local-lifecycle`; independent critic checks the design.
- Acceptance: explicit local Linux development assumptions, Control Plane/Runtime separation, command idempotency/generation, kernel owner lock plus durable ownership facts, verified child containment/identity before signaling, conservative unknown outcomes, one execution/workspace writer, failure/restart matrix, and implementation acceptance gates. No unsupported capability is described as working.
- Verification: documentation links/consistency/ASCII/diff checks and independent design review. No application implementation or new application test run is claimed.
- Status: complete after independent design acceptance; source commit `9cc5335`. ASCII, documentation links and diff consistency checks passed. No new application test run or Runtime implementation is claimed.

## 15. Configuration persistence delivery record

- Objective: M1-01a configuration storage interfaces and M1-02 immutable Project revision/snapshot persistence with one SQLite adapter. TaskStore/history interfaces remain M1-01b and must not be marked complete.
- Dependency/sequence refinement: M1-02 depends on the M1-01a configuration boundary, not the still-open execution/history boundary. This split keeps the configuration slice independent from Runtime ownership design.
- Baseline: `develop` at `f0b57ce`. Worktree `../agent-harness-worktrees/sqlite-configuration-store`, branch `feat/sqlite-configuration-store`.
- Ownership: worker owns the new state package, focused storage tests and STORAGE documentation; lead owns Git and README/plan/architecture/AGENTS/CONTRACTS status. Other batches have separate worktrees.
- Acceptance: versioned owned SQLite schema; immutable project revisions and snapshots; atomic expected-revision writes and idempotent replay; project-scoped reads; rollback creates a new revision; JSON/key/reference validation on reopen; unknown formats/corruption fail closed; real concurrent-write and process-crash transaction evidence.
- Verification: focused persistence/failure cases, full suite, locked sync, Ruff, strict mypy, distributions, isolated wheel import, independent risk acceptance. Disposable local databases only; no live provider or credentials.
- Exclusions: TaskStore, graph integration, Runtime, HTTP endpoints/UI, live grants, secret backend, provider/scheduler/process ownership, product Roles and remote exposure.
- Status: complete after independent risk acceptance; source commit `1af7b4f`. Fifteen focused tests, 137 full tests, locked sync, Ruff lint/format, strict typing, wheel/sdist and installed-wheel save/reopen checks passed. Initialization now takes its write transaction before all format/schema reads, preventing mixed-state observations between first constructors.

Session direction: the user requested continuous authorized work while development quota remains available. Continue between reviewed batches without a new prompt, checking fresh supported quota before new assignments. At 10 percent five-hour remaining or less, finish active work, preserve evidence/handoff and pause new batches. This does not authorize live model probes, paid use, remote writes, product Role activation or release promotion.

## 16. M1-03 offline provider delivery record

- Objective: a typed async provider interface, explicitly test-only fake execution, bounded cancellation/timeout and default-deny simulated-action authorization.
- Baseline: `develop` at `f08b652`; accepted M0-03 request/event/result contracts and M0-06 design.
- Dependency refinement: the offline adapter needs the shared model/provider boundary, not TaskStore persistence. M1-01b TaskStore/history remains open; M1-04 integration still needs it.
- Ownership: worker owns the new providers package, focused fake-provider tests and FAKE_PROVIDER documentation in `../agent-harness-worktrees/fake-provider-boundary`, branch `feat/fake-provider-boundary`; lead owns Git and status docs. SQLite storage is a separate worktree/batch.
- Acceptance: explicit fixture-only construction, no native config/files/process/network/model access; request lineage/capability and action identity checks; distinct typed success/quota/auth/transient/timeout/cancel/unknown outcomes; default-deny live callback at every simulated action boundary; bounded async wait/cancellation cleanup; no provider success becomes Task completion.
- Verification: focused offline failure/cancellation/policy cases, full suite, locked sync, Ruff, strict typing, build and independent risk review.
- Exclusions: real providers, persistent journal/checkpointer integration, general sandbox/Spending Guard, product Roles, HTTP/UI and automatic activation.
- Status: complete after independent risk acceptance; source commit `62b19ed`. Twenty-five focused tests and 173 combined full-suite tests passed with lock/style/typing/build/diff and installed-wheel fixture checks. Cancellation during policy waits and immediately before effects, unset cancellation tokens, and immutable scenario selection have regression evidence.

## 17. M1-01b execution storage delivery record

- Objective: versioned per-Run bundle write/read/history interfaces and exact scoped artifact-reference resolution, without a TaskStore backend or lifecycle engine.
- Baseline: `develop` at `8ca07ea`; M0-02/03 models and M1-01a configuration boundary are accepted.
- Ownership: worker owns new `state/execution.py`, its state exports, focused tests and EXECUTION_STORAGE documentation in `../agent-harness-worktrees/execution-store-contracts`, branch `feat/execution-store-contracts`; lead owns Git and existing status docs.
- Acceptance: strict immutable request/record/receipt schemas, complete receipt matching, documented atomic CAS/idempotency backend obligations, and actual artifact lookup validation that preserves Project/Task/Run identity while permitting prior-Run references. Metadata lookup must not claim artifact-byte truth or Task acceptance.
- Verification: focused schema/reference failure cases, full suite, locked sync, Ruff, strict typing, build/installed-wheel and independent shared-contract review.
- Exclusions: actual TaskStore/history persistence, graph reconciliation, current-Task indexing/transition authority, authorization, provider execution and artifact filesystem/network access.
- Status: complete after independent shared-contract acceptance; source commit `3aaf7d3`. Eleven focused tests, 148 full tests, lock/style/typing/build/diff checks and source-external wheel import/schema/prior-Run lookup passed. Real execution-store implementation remains M1-04.

## 18. M1-04a durable per-Run execution records

- Objective: implement the accepted ExecutionStore interface as a scoped SQLite Run-bundle journal/history backend with atomic CAS and immutable write receipts.
- Initial baseline: `develop` at `411d01d`; configuration persistence and M1-01b interfaces are accepted. The candidate includes `develop` at `068f259`, including the accepted offline fake provider, for final combined checks.
- Ownership: worker owns new sqlite_execution.py, state exports, focused backend tests and EXECUTION_STORAGE implementation documentation in `../agent-harness-worktrees/sqlite-execution-store`, branch `feat/sqlite-execution-store`; lead owns Git/status docs.
- Acceptance: owned versioned database, scoped immutable write IDs/receipts, original-receipt replay after later writes, atomic version/head/receipt transaction, exact pinned configuration, preservation of action intent/terminal outcome facts and artifact identities, exact artifact history, corruption/reference failure, concurrent writers and real commit-crash evidence.
- Verification: focused durable/concurrency/failure cases, full suite, locked sync, Ruff, strict typing, distributions/installed-wheel and independent persistence-risk review.
- Exclusions: global current-Task index/transition authority, graph integration/reconciliation, Runtime owner/process enforcement, authorization, live providers and artifact-byte validation. M1-04 remains incomplete after this backend slice.
- Status: complete after independent persistence-risk acceptance; source commit `e76f4db`. Twenty-one focused backend tests and 194 full-suite tests passed with locked sync, Ruff lint/format, strict mypy, wheel/sdist, diff/ASCII checks and installed-wheel save/reopen/original-receipt replay/scoped artifact lookup. Recorded dispatch/finish facts, terminal outcomes and persisted snapshot identity now have explicit regression checks. UNKNOWN actions may resolve without rewriting known facts.
- Resume observation: supported read-only Codex CLI 0.164.0 `account/rateLimits/read` at `2026-10-23T17:39:12Z` reported 98 percent five-hour and 68 percent weekly remaining. No thread or model turn was started for the observation; these are historical development facts.

## 19. M1-04b provider invocation journal

- Objective: retain complete pinned provider requests, planned action intents, dispatch markers and full normalized adapter responses independently of LangGraph checkpoints.
- Baseline: `develop` at `4bf05ca`; M1-04a per-Run SQLite storage is accepted. The existing bundle has no complete provider-result slot; artifact records claim metadata only.
- Sequencing: a typed provider invocation journal precedes the execution-bearing graph driver. A generic artifact-byte store is a later independent capability; it does not by itself bind provider responses to an Attempt. No accepted execution schema or database format is silently extended.
- Ownership: worker owns new `state/invocations.py`, `state/sqlite_invocations.py`, their state exports, focused tests and `docs/PROVIDER_INVOCATIONS.md` in `../agent-harness-worktrees/provider-invocation-journal`, branch `feat/provider-invocation-journal`; lead owns Git and status documents.
- Acceptance: one immutable invocation plan per scoped Attempt; exact request/action lineage to a stored Run bundle; monotonic registration/dispatch/response records; complete adapter-response retention, including incomplete or unknown exchange facts; original response receipt replay; changed plan/result conflicts; atomic transitions; corruption/reference rejection; concurrent-writer and real commit-crash evidence. Persisting a response never makes a missing/unknown result successful or replayable.
- Verification: focused offline persistence/failure/concurrency cases, full suite, locked sync, Ruff, strict typing, distributions/installed-wheel and independent persistence-risk review.
- Exclusions: provider execution, graph/checkpoint reconciliation, global current-Task authority, Task acceptance, artifact-byte storage, Runtime owner/process enforcement, live authorization, product Roles and UI. Full M1-04 remains open.
- Status: complete after independent persistence-risk acceptance; source commit `935a24f`. Twenty-four focused tests and 218 full-suite tests, locked sync, Ruff lint/format, strict typing, wheel/sdist, diff/ASCII checks and a source-external installed-wheel registration/dispatch/UNKNOWN-response/reopen/original-receipt replay passed. Clock rollback now rejects invalid transitions without mutation; full-disk capacity is unavailable rather than corruption. The permanent child-process matrix intercepts the actual commit for registration, dispatch and response writes.
- Development observation: supported read-only quota at `2026-10-23T17:54:35Z` reported 86 percent five-hour and 98 percent weekly remaining; no model turn was started for the observation.


## 20. F01 SQLite capacity errors

- Objective: classify SQLite FULL capacity failures as StorageUnavailable in all three SQLite stores, preserving sanitized diagnostics and genuine corruption/foreign-format behavior.
- Baseline/ownership: initial develop at `4bf05ca`, then accepted invocation-journal baseline `727ce47` integrated. Worker owns the three SQLite modules and a focused capacity-error test file in `../agent-harness-worktrees/sqlite-capacity-errors`, branch `fix/sqlite-capacity-errors`. Lead owns Git/status docs; invocation-backend ownership transferred only after its acceptance.
- Acceptance: actual SQLite FULL error-code evidence and message-only fallback in all three stores, bounded sanitized errors, no real disk filling or user-data mutation; required focused/full/tooling checks and independent review. No persistence format or execution behavior changes.
- Status: complete after independent review; source commit `872fc3a`. Six focused capacity-error tests, 66 combined store tests and 224 full-suite tests passed with Ruff lint/format, strict typing, wheel/sdist, diff/ASCII and installed-wheel save/reopen/response-replay checks. No schema or data migration was needed.
- Development observation: supported read-only development quota at `2026-10-23T18:08:02Z` reported 70 percent five-hour and 95 percent weekly remaining; no model probe.

## 21. M1-04c offline Run graph bridge

- Objective: connect one explicitly opted-in fake invocation to durable invocation receipts, real LangGraph checkpoints and the Run checkpoint-reference projection, without claiming Task acceptance or product Runtime.
- Baseline: develop at `110a7b5`; M1-04a/b and F01 are accepted. Worktree `../agent-harness-worktrees/offline-run-graph`, branch `feat/offline-run-graph`.
- Ownership: worker owns the new provider-neutral core package, focused graph/recovery tests and OFFLINE_RUN_GRAPH implementation documentation under a self-contained brief. Lead owns Git/status docs; independent critic reviews recovery/concurrency semantics.
- Acceptance: explicit fixture gate and state root, one local kernel-lock owner, complete plan/receipt/checkpoint identity, journal-before-checkpoint ordering, actual pending-write recovery, no replay without a retained response, bounded cancellation/cleanup, idempotent CAS checkpoint-only projection, real crash/concurrency/format evidence.
- Exclusions: Task/Run/Step/Attempt lifecycle changes, artifact-byte or result validation, full M1-04 exit, product Runtime/commands, real providers, Roles, HTTP/UI and cross-store atomicity.
- Status: design in [Offline Run Graph](OFFLINE_RUN_GRAPH.md) passed independent decision review after clarifying optional recovery adapters and durable test-only call measurements. Implementation passed 43 focused graph tests and the 267-test full suite, locked sync, Ruff lint/format, strict typing, wheel/sdist, diff/ASCII and source-external installed-wheel fake action/checkpoint/reopen/no-adapter replay with guarded tracing. Independent recovery/concurrency implementation acceptance passed; source commit `a008070`. The final pre-dispatch boundary reloads the current Run, fences its pinned revision and revalidates full dispatchability before an adapter call. Dispatch observation at `2026-10-23T18:27:08Z` reported 48 percent five-hour and 92 percent weekly remaining via supported read-only account/rateLimits/read, without a model turn.

## 22. M1-04d standalone artifact content

- Objective: persist immutable, scope-qualified artifact bytes and verify their exact recorded metadata, size and SHA-256 without interpreting a locator as a file path or URL.
- Dependencies/baseline: accepted M0-02 ArtifactRecord and M1-01b/M1-04a exact execution history; develop at `d216061`. Worktree `../agent-harness-worktrees/artifact-content-store`, branch `feat/artifact-content-store`.
- Ownership: worker owns new artifact-content boundary/backend modules, state exports, focused tests and `docs/ARTIFACT_CONTENT.md`. Lead owns Git and status/architecture/contract documentation. Critic independently reviews persistence, bounded input and recovery semantics.
- Boundary: explicit caller-owned separate SQLite database; immutable record and bytes committed in one row/transaction; scoped identity and exact retry; default 1 MiB content bound, hard ceiling 16 MiB. A history-backed read verifies the complete recorded identity before returning verified bytes. No locator is dereferenced.
- Acceptance: binary/empty/reopen and prior-Run history reads; colliding labels across scopes; exact retry and changed metadata/content conflicts; size/hash/locator rejection; malformed/foreign/newer formats, bounded reads and sanitized busy/FULL errors; concurrent first open/write and abrupt exits around the actual commit. Locked sync, focused/full tests, lint/format, strict typing, distributions, installed-wheel smoke and independent acceptance are required.
- Exclusions: Task lifecycle or acceptance, provider/graph integration, automatic ArtifactRecord publication, URL/workspace file import, secrets, deletion/GC, Runtime/HTTP/UI and live execution. Cross-store writes remain separate; a byte digest proves byte identity only.
- Status: complete after independent persistence-risk acceptance; source commit `ed2978c`. Twenty-two focused tests, 289 full-suite tests, locked sync, Ruff lint/format, strict typing, wheel/sdist, diff/ASCII/local-link checks and a source-external installed-wheel save/reopen/replay/prior-Run verified read passed. Independent review reran required checks and found no blocking or non-blocking findings. Resume observation at `2026-10-23T19:27:33Z` reported 99 percent five-hour and 100 percent weekly remaining via supported read-only account/rateLimits/read; review dispatch observation at `2026-10-23T19:37:44Z` reported 91 percent five-hour and 99 percent weekly remaining. Neither observation started a model turn.

## 23. F02 distinct artifact database identity

- Objective: correct the artifact store application ID collision with the offline graph before dependent lifecycle work. Both initially used `1096111175`; constructor schema/format checks already reject cross-opening, but the identity must also be distinct.
- Baseline/ownership: develop `607b71d`; worktree `../agent-harness-worktrees/artifact-format-identity`, branch `fix/artifact-format-identity`. Worker owns only the artifact backend ID and focused cross-format tests; lead owns Git/status/format documentation. Independent critic reviews the durable identity correction.
- Acceptance: artifact application ID `1096111176`; actual headers of all five owned databases are distinct; graph/artifact cross-opening is rejected without mutation; the previous pre-release artifact identity is rejected without migration or repair. Existing non-artifact formats remain unchanged. Required locked tooling/focused/full/build checks and independent review.
- Status: complete after independent review; source commit `a616e32`. Five new identity tests, 70 combined identity/artifact/graph tests and 294 full-suite tests passed with locked sync, Ruff lint/format, strict typing, wheel/sdist and source-external installed-wheel save/reopen/replay/prior-Run verification. The artifact schema remains v1 with the corrected application identity; former pre-release artifact files are unsupported, without migration/repair. Supported read-only quota at `2026-10-23T19:44:33Z` reported 83 percent five-hour and 97 percent weekly remaining; no model turn.

## 24. M1-04e deterministic fixture evaluation

- Objective: evaluate explicitly pinned fixture acceptance checks against exact historical artifact bytes and produce an immutable comparison report, establishing a completion-policy foundation before Task lifecycle integration.
- Dependencies/baseline: accepted M1-04a history, M1-04d content and F02 format identity; develop `aa6ec8f`. Worktree `../agent-harness-worktrees/fixture-task-evaluation`, branch `feat/fixture-task-evaluation`.
- Ownership: worker owns new core evaluation module/exports, focused tests and `docs/TASK_EVALUATION.md`. Lead owns Git/status/architecture/contract docs; critic independently reviews pinning, evidence, coverage and read bounds.
- Contract: explicit fixture opt-in, immutable versioned plan/check/report models, deterministic Task-input and complete-plan digests, exactly one expected digest/count check per acceptance criterion and coverage of every result artifact. Pure core uses history/content ports; actual bytes are read once per distinct artifact and independently verified. Prior Runs of the same Task are supported.
- Acceptance: computed criterion/overall outcomes, correct Unicode/JSON and immutable models, pin/coverage/scope/chronology validation, fail-closed missing/corrupt/dishonest data, fixture gate before I/O, 64-check and 16 MiB total actual-byte bounds before content reads, complete metadata pinning, real SQLite history/content integration and no Task mutation. Required locked focused/full/tooling/build/installed-wheel checks and independent review.
- Exclusions: natural-language acceptance inference, product evaluator policy/Role, Task transition or persistence, global current-Task authority, report publication, provider/graph/Runtime/HTTP/UI integration or live calls. A serialized report is data, not authenticated authority or Task acceptance.
- Status: complete after independent acceptance; source commit `207952e`. Fourteen focused tests and 308 full-suite tests, locked sync, Ruff lint/format, strict typing, wheel/sdist, diff/ASCII/local-link checks and a source-external installed-wheel success/mismatch/JSON/prior-Run evaluation check passed without Task mutation. Independent review found no blocking or non-blocking findings. Dispatch quota at `2026-10-23T19:51:20Z` was 76 percent five-hour and 96 percent weekly; review dispatch at `2026-10-23T20:01:31Z` was 64 percent five-hour and 94 percent weekly, using supported read-only observations without model turns. User authorized continuous reviewed steps while development quota allows.


## 25. M1-04f bounded Task lifecycle journal

- Objective: independently persist authoritative current Task records and immutable CAS revision receipts, supporting nonterminal transitions and pre-Run failure/cancellation before a separate completion protocol.
- Dependencies/baseline: accepted M0-02 Task records, configuration store, M1-04a execution history and F02 actual-header registry; develop `aa6ec8f`. Worktree `../agent-harness-worktrees/task-lifecycle-journal`, branch `feat/task-lifecycle-journal`. M1-04e evaluation is independently active and not a source dependency.
- Ownership: a separate worker owns new Task boundary/backend modules, state exports, focused Task tests, the actual-header registry extension and `docs/TASK_STORAGE.md`. Lead owns Git/status/docs and the accepted design in [Task Storage Design](TASK_STORAGE_DESIGN.md). A critic reviews the persistence/lifecycle implementation.
- Accepted boundary: immutable Task definition and optional evaluation-plan digest; one attached/prepared Run, exact metadata history, append-only artifact refs, full scoped receipt-chain validation, bounded owned SQLite format, atomic expected-head/receipt writes and original replay. Task completion and every terminal state after Run attachment are unsupported. No Runtime or global projection reconciliation is claimed.
- Acceptance: strict schemas/receipts, complete lifecycle/identity/chronology/ref rules, independent Task scopes, original replay after later states, full history corruption/gaps, bounded reads, concurrent first-open/CAS, foreign formats/FULL/busy, actual initial/later commit crash boundaries, six unique owned database headers, required locked checks/build/installed-wheel and independent review.
- Design decision: first review identified mutable terminal Run facts, unresolved invocation divergence and insufficient older history checks. Revised design passed independent decision acceptance by deferring all post-Run terminalization and requiring full scoped chain validation. Implementation then passed separate independent acceptance.
- Status: complete after independent persistence/lifecycle acceptance; source commit `281098b`. Thirty-three new Task tests and five format-identity tests passed together (38 focused); the combined full suite passed 351 tests. Locked sync, Ruff lint/format, strict typing, wheel/sdist, diff/ASCII/local-link and installed-wheel create/reopen/full-history/original-replay/post-Run-terminal-rejection checks passed. Independent implementation review found no blocking or non-blocking findings. Dispatch quota at `2026-10-23T20:01:05Z` was 65 percent five-hour and 95 percent weekly; acceptance dispatch at `2026-10-23T20:16:18Z` was 42 percent five-hour and 91 percent weekly, using supported read-only observations without model turns.

## 26. M1-04g scoped durable history lookups

- Objective: expose exact historical Run receipts and the one invocation record per scoped Attempt, so later closure checks can bind durable facts without trusting only mutable Run heads or caller-known request IDs.
- Dependencies/baseline: accepted M1-04a/b SQLite history and provider journal; develop `2dad5c5`. Worktree `../agent-harness-worktrees/scoped-history-lookups`, branch `feat/scoped-history-lookups`. M1-04f was independently active in another checkout and later accepted; it is not a source dependency of these lookups.
- Ownership: a separate worker owns optional read-only history ports in state execution/invocations modules, SQLite method implementations, focused tests and `docs/HISTORY_LOOKUPS.md`. Lead owns Git/status/docs. No shared state package export edits; no schema or existing protocol changes. Independent critic reviews identity and retained-fact behavior.
- Acceptance: exact original historical receipt after newer Run revisions and reopen, scope-isolated Attempt lookup without a caller-supplied request ID, retained incomplete/UNKNOWN/dispatched facts, strict inputs, corrupt key/payload/history/reference rejection, missing reads without fallback, no writes or provider calls, required locked checks/build/installed-wheel and independent review.
- Exclusions: terminal Task authority, closure or current cross-store snapshot, retries/reconciliation, schema changes, Runtime/HTTP/UI and live execution.
- Status: complete after independent acceptance; source commit `78cd6b0`. Ten focused tests, 318 full-suite tests, locked sync, Ruff lint/format, strict typing, wheel/sdist, diff/ASCII/local-link checks and installed-wheel exact Run revision/dispatched/UNKNOWN Attempt reads passed. Independent review found no blocking or non-blocking findings. Supported read-only quota at `2026-10-23T20:06:41Z` reported 55 percent five-hour and 93 percent weekly remaining; review dispatch at `2026-10-23T20:12:22Z` reported 50 percent five-hour and 92 percent weekly. No observation started a model turn.

## 27. M1-04h artifact and evaluation-report publication

- Objective: publish caller-supplied bytes as an immutable artifact of the Task's selected Run and declare it as a Task reference, in a fixed recoverable order across the existing content, execution and Task stores; serialize and publish a recomputed fixture evaluation report as the Task's validation artifact. This supplies durable evidence for the later post-Run closure protocol.
- Dependencies/baseline: accepted M1-04a-g; develop `30093f4`. Worktree `../agent-harness-worktrees/artifact-publication`, branch `feat/artifact-publication`.
- Ownership: worker owns the new core publication module, core exports, focused tests, an optional crash-worker test helper and `docs/ARTIFACT_PUBLICATION.md`. Lead owns Git for docs, the design and README/plan/architecture/contract status. A critic reviews the implementation.
- Design: [Artifact Publication Design](ARTIFACT_PUBLICATION_DESIGN.md). Initial decision review (Opus critic) found a revision-fence gap between eligibility and the CAS base and a zero-Attempt contradiction; both are resolved, together with five non-blocking amendments (future timestamps, cross-category duplicates, report recomputation, a pinned report byte format and exact-input recovery).
- Exclusions: Task completion or any post-Run terminal state, Run/Step/Attempt/Action terminal projection, report authentication, product evaluator policy, file/workspace import, locator dereferencing, deletion/GC, Runtime, HTTP/UI and live providers. Cross-store atomicity is not claimed.
- Status: complete after independent acceptance; source commit `ba1f466`. Seventy-seven focused tests and 428 full-suite tests, locked sync, Ruff lint/format, strict typing, wheel/sdist, diff/ASCII checks and a source-external installed-wheel publication smoke with exact locked dependency versions passed. Independent Opus acceptance reran the suites and found no blocking findings. Non-blocking notes: the step-2 re-check also runs when the record is already present, so recovery is refused if the Run later becomes terminal or unsettled (conservative, per design); the checkpoint-reference settlement proxy relies on the one-Attempt bridge. Dispatch quota: Claude Code status reading at `2026-10-23T20:52Z` reported 15 percent five-hour and 2 percent weekly used; acceptance at `2026-10-23T21:13Z` reported 31 percent five-hour used.

## 28. M1-04i terminal Run projection

- Objective: project the complete retained invocation receipt of a settled one-Attempt Run into Attempt, Action, Step and Run business records with one CAS write, so Task closure (M1-04j) can pin an exact terminal Run revision. No Task journal write, Task completion or provider call.
- Dependencies/baseline: accepted M1-04a-h; develop `cc1a0cc`. Worktree `../agent-harness-worktrees/run-terminal-projection`, branch `feat/run-terminal-projection`.
- Ownership: worker owns the new core projection module, core exports, focused tests, an optional crash-worker helper and `docs/RUN_TERMINAL_PROJECTION.md`. Lead owns Git for docs, the design and README/plan/architecture/contract status. A critic reviews the implementation.
- Design: [Terminal Run Projection Design](RUN_TERMINAL_PROJECTION_DESIGN.md). Round 1 decision review (Opus critic) rejected two gaps: projection could strand a half-finished M1-04h publication by closing the Run, and FAILED/CANCELLED results with unknown effects or an unterminated process would have frozen absent actions as never dispatched. Round 2 approved the fixes (Task-head declaration fence; settled-effects and effects-consistency rules) plus check-order notes.
- Closure-path order: bridge receipt and checkpoint projection, result publication, evaluation, report publication, terminal Run projection, then Task terminalization in M1-04j.
- Exclusions: Task journal changes or terminal Task states, UNKNOWN reconciliation, retries/new Attempts, multi-Step Runs, quota waiting (VERIFIED_QUOTA maps to Run FAILED by explicit decision), approvals, Runtime, HTTP/UI and live providers.
- Status: complete after independent acceptance; source commits `a07a547` and follow-up `bbbe916`. Seventy-five focused tests and 503 full-suite tests, locked sync, Ruff lint/format, strict typing, wheel/sdist, diff/ASCII checks and a source-external installed-wheel projection smoke with exact locked dependency versions passed. Independent Opus acceptance found one blocking defect: response action times were bounded only by `result.observed_at`, so an action could finish after its Attempt and Run; a probe projected such a receipt. The one-line fix bounds action dispatch/finish times by `result.finished_at`, with two inconsistent-evidence tests and a mutation check; the lead accepted the one-screen delta without another review round. Race tests use a 1 s process barrier and fail rather than pass falsely if ordering flips. Dispatch quota: Claude Code status reading at `2026-10-23T21:20Z` reported 37 percent five-hour used; acceptance at `2026-10-23T21:39Z` reported 52 percent.

## 29. M1-04j Task journal closure evidence

- Objective: let the Task journal record COMPLETED, FAILED or CANCELLED after Run attachment only with pinned closure evidence that the journal itself verifies on write and on every read: an exact terminal Run revision consistent with the retained invocation receipt, and, where required, a bound, byte-verified, decoded evaluation report whose outcome matches the claim. First, move the pure evaluation report contracts into the contracts layer without behavior change.
- Dependencies/baseline: accepted M1-04f-i; develop `ed06050`. Worktree `../agent-harness-worktrees/task-closure`, branch `feat/task-closure`.
- Ownership: worker owns the new `contracts/evaluation.py`, the re-export edits in `core/evaluation.py`, `core/publication.py` and package `__init__` files, `state/tasks.py`, `state/sqlite_tasks.py`, focused tests, an optional crash helper and `docs/TASK_CLOSURE.md` plus the M1-04j sections of `docs/TASK_STORAGE.md`. Lead owns Git for docs, the design and status documents. A critic reviews the implementation.
- Design: [Task Closure Design](TASK_CLOSURE_DESIGN.md), Part A. Round-1 decision review (Opus critic) rejected unbound receipt/Run divergence, a caller-asserted evaluation outcome and an unreachable ALREADY_CLOSED path; round 2 approved the revision (receipt-consistency binding, journal-side report decoding with a stated trust boundary, evaluator-free fixed point) and recommended splitting the coordinator into M1-04k.
- Exclusions: the closure coordinator (M1-04k), UNKNOWN reconciliation, user cancellation of attached Tasks, WAITING-state closure, multi-Run Tasks, report authentication beyond the stated boundary, Runtime, HTTP/UI and live providers.
- Status: complete after independent acceptance; source commits `ea86c26` (behavior-neutral contracts move), `1210133` (closure evidence) and `ee4a0df` (review polish). 108 focused tests and 611 full-suite tests, locked sync, Ruff lint/format, strict typing, wheel/sdist, diff/ASCII checks and a source-external installed-wheel smoke with exact locked dependency versions passed. Independent Opus acceptance reran the refactor commit alone (503 passed) and found no blocking issues; follow-ups added a decoded-plan mismatch test pair, an accurate report-bound message and a read-only outcome mapping. No new commit-boundary crash test was added: the closing write uses the existing single-transaction journal path already covered by M1-04f crash tests. Dispatch quota: Claude Code status reading at `2026-10-23T21:47Z` reported 6 percent five-hour used after the window reset; acceptance at `2026-10-23T22:26Z` reported 36 percent.

## 30. M1-04k Task closure coordinator

- Objective: a fixture-gated coordinator that derives closure evidence from settled immutable facts, requires the M1-04i projection fixed point, selects and recomputes the matching published report, and writes the terminal Task through the M1-04j journal with an evaluator-free idempotent ALREADY_CLOSED path.
- Dependencies/baseline: accepted M1-04h-j; develop `0e85752`. Worktree `../agent-harness-worktrees/task-closure-coordinator`, branch `feat/task-closure-coordinator`.
- Ownership: worker owns the new core closure module, an additive read-only fixed-point helper in `core/run_projection.py`, core exports, focused tests, an optional crash helper and `docs/TASK_CLOSURE_COORDINATOR.md`. Lead owns Git for docs and status documents. A critic reviews the implementation.
- Design: Part B of the approved [Task Closure Design](TASK_CLOSURE_DESIGN.md).
- Exclusions: UNKNOWN reconciliation, abandonment or user cancellation of attached Tasks (a COMPLETED Run without a usable report stays open), WAITING-state closure, multi-Run Tasks, Runtime, HTTP/UI and live providers.
- Status: complete after independent acceptance; source commit `af78ae5`. Fifty-two focused tests and 663 full-suite tests, locked sync, Ruff lint/format, strict typing, wheel/sdist, diff/ASCII checks and a source-external installed-wheel smoke (full fake path closed COMPLETED, then ALREADY_CLOSED) passed. Independent Opus acceptance also ran the focused suite against an installed wheel and found no blocking issues. Accepted behavior notes: the evaluator runs on both passes of a closing call; ALREADY_CLOSED is unavailable (ineligible) if any execution writer later moves the terminal Run head, while journal reads stay pinned to the recorded revision. Dispatch quota: Claude Code status reading at `2026-10-23T22:26Z` reported 36 percent five-hour used; acceptance at `2026-10-23T22:42Z` reported 45 percent.

## 31. M1-04l offline fixture Task graph

- Objective: compose the accepted offline steps into one fixture-gated, re-entrant LangGraph task graph (validate, configure, create, prepare, attach, execute, publish, evaluate and report, project, close) over authoritative stores, with a whole-path crash matrix, so the M1-04 exit evidence exists as one checkable flow.
- Dependencies/baseline: accepted M1-04a-k; develop `58ebe23`. Worktree `../agent-harness-worktrees/fixture-task-runner`, branch `feat/fixture-task-runner`.
- Ownership: worker owns the new core runner module, additive pure predicates/exports and format-helper parameterization in accepted core modules (no behavior change), the actual-header registry test extension for the new task-graph format, focused tests, crash helpers and `docs/FIXTURE_TASK_RUNNER.md`. Lead owns Git for docs, the design and status documents. A critic reviews the implementation; a separate milestone acceptance follows.
- Design: [Fixture Task Runner Design](FIXTURE_TASK_RUNNER_DESIGN.md). Round 1 (Opus critic) found the adapter-call crash window, wall-clock comparison and pre-conflict configuration write issues and raised that the specification requires a LangGraph task path; round 2 confirmed those fixes and added a runner lock and scoped tracing suppression, now folded in.
- Exclusions: product Runtime commands/ownership, scheduling, planning/authorization/Agent selection nodes, UNKNOWN reconciliation, user cancellation of attached Tasks, live providers, product Roles, HTTP/UI and multi-Attempt or multi-Run Tasks.
- Status: complete after independent acceptance; source commit `d880e19`. 67 runner tests, 10 format-identity tests and 735 full-suite tests, locked sync, Ruff lint/format, strict typing, wheel/sdist, diff/ASCII checks and a source-external installed-wheel smoke passed. The 106-point whole-path crash matrix found and fixed a resume defect at the outer input checkpoint. Independent Opus acceptance found no blocking issues; five non-blocking follow-ups were subsequently resolved by F03 (section 33). Dispatch quota: Claude Code status reading at `2026-10-23T22:58Z` reported 61 percent five-hour used; acceptance at `2026-10-23T23:27Z` reported 79 percent.

## 32. M1-04 milestone acceptance

- Objective: independently accept the offline LangGraph create/validate/execute/persist/evaluate/finish path and cross-store reconciliation as one work item, using the accepted M1-04a-l components. This does not close M1, whose Runtime, cancellation and UI exit criteria remain open.
- Baseline/worktree: `develop` at `53098a6`; branch `docs/m1-04-acceptance`, worktree `../agent-harness-worktrees/m1-04-acceptance`.
- Ownership: lead owns Git and repository status/evidence documentation; an independent critic has read-only source ownership and disposable check/report outputs. No implementation change is part of this batch.
- Acceptance: pinned fixture inputs and scoped identities; complete retained result and verified artifact/report evidence before Task closure; failed evaluation and settled failure/cancellation; fail-closed unknown or dispatched-without-receipt outcomes; crash/reopen/checkpoint recovery without blind replay; current fake authorization, local runner ownership and truthful limits. Required check evidence must exist.
- Verification: inspect actual composed behavior and accepted component evidence; independently run decisive locked checks, crash-path tests, distributions and source-external installed-wheel flow. Documentation changes require ASCII, local-link and diff consistency checks.
- Exclusions: M1-05/06, product Runtime or Roles, live provider support, UNKNOWN resolution, user cancellation of an attached Task and release promotion. The known M1-04l nonblocking follow-ups remain a separate implementation batch.
- Status: complete after independent acceptance of unchanged source at `53098a6`; all five criteria passed. Locked sync, Ruff lint/format, mypy, 735 tests (211.84 s), wheel/sdist and a source-external installed-wheel import passed. The new import used resolver-current runtime dependencies; the accepted unchanged M1-04l exact-lock full wheel flow is reused within its original limits. See [M1-04 Acceptance](M1_04_ACCEPTANCE.md). A follow-up supported read-only observation at `2026-10-25T03:17:36Z` reported 74 percent five-hour and 66 percent weekly remaining; neither observation started a model turn.

## 33. F03 fixture Task graph recovery and error boundaries

- Objective: close the known M1-04l nonblocking follow-ups N1-N5: preserve the documented post-closure saver-error caveat, identify task-graph SQLite errors at their own boundary, sanitize format-initialization failures, detect missing configuration revision prerequisites before business writes, and extend the real commit-crash matrix to settled CANCELLED and evaluation-FAILED paths.
- Baseline/worktree: accepted M1-04 offline milestone; branch `fix/fixture-task-recovery-boundaries`, worktree `../agent-harness-worktrees/fixture-task-recovery-boundaries`, based on `develop` after `8db5c44`.
- Ownership: worker owns `core/fixture_task.py`, fixture-runner tests/helpers and the runner implementation document. Lead owns Git and repository status documents. An independent critic reviews error provenance, preflight and recovery evidence.
- Acceptance: only actual task-graph failures receive task-graph error labels; provider/node and existing typed errors retain their source; task-graph setup and initialization failures use sanitized mapping with causes; a missing predecessor for revision 2+ is a spec-input error before business writes while seeded revisions/replay remain supported; all four real before/after commit matrices retain scope, phase, settled outcome and no-replay assertions.
- Verification: locked sync, focused failure/preflight and runner/format tests, full suite, Ruff lint/format, mypy, wheel/sdist, source-external exact-lock wheel flow, ASCII/local-link/diff checks and independent review.
- Exclusions: dependency/schema changes, changes to accepted underlying operation semantics, Runtime/UI, live providers, product Roles, UNKNOWN resolution and release promotion.
- Status: complete after independent review; source commit `ede1416`. The final full suite passed 749 tests in 276.54 s, including 81 runner tests and all four whole-path commit matrices; locked sync, Ruff lint/format, full mypy, wheel/sdist, diff/ASCII/local-link checks and a source-external installed-wheel flow with all 47 applicable exact locked runtime dependency versions passed. The wheel flow covered COMPLETED/re-entry, evaluation-FAILED with Run COMPLETED, settled CANCELLED, UNKNOWN non-replay, missing revision prerequisites and seeded revision 2. Round 1 found that the shared format helper wrapped a real SQLite lock as UnsupportedStorageFormat before the classifier could see it; task-graph-only cause classification fixed both preflight and post-setup validation. A real BEGIN EXCLUSIVE/release/recovery regression and an independent post-setup probe passed; round 2 approved. An earlier full-suite run was cancelled after the finding and is not counted as verification. The shared bridge helper, its behavior and all database identities remain unchanged. Fresh supported read-only quota at `2026-10-25T03:33:31Z` reported 50 percent five-hour and 62 percent weekly remaining; no model turn.

## 34. M1-05 Runtime control implementation design

- Objective: turn the accepted M0-06 local lifecycle and M1-04 fixture path into ordered, bounded implementation slices, beginning with Runtime owner/START/STOP data contracts and then an owned control journal and empty owner process.
- Baseline/worktree: `develop` at `0496414`; branch `docs/m1-05-runtime-design`, worktree `../agent-harness-worktrees/m1-05-runtime-design`.
- Ownership: lead owns design, Git and repository status documents; an independent critic reviews concurrency, fencing, recovery and contract boundaries.
- Design: [Runtime Control Implementation Design](RUNTIME_CONTROL_DESIGN.md). Explicit gates include separate journal/lock authority, late command/deadline handling, drain-before-unlock, per-Task queue discovery and attached pre-dispatch cancellation. The current fixture runner must not be treated as a Runtime owner.
- Acceptance: preserve M0-06 constraints; define independently checkable M1-05a-f slices and the first pure contract fields/rules; truthful current versus planned behavior; no implicit provider/Role/UI activation or new supported commands. Independent decision review and ASCII/link/diff checks are required.
- Exclusions: application implementation, live provider/process containment experiments, product Roles, UI decisions and release promotion.
- Status: complete after independent decision review. The M1-05a-f delivery sequence and first pure contract design passed; the reviewer clarified that journal deadline enforcement concerns the eligible operation transition, not the later observation timestamp. The design incorporates that clarification. ASCII, local-link and diff checks passed; no application test was run for this documentation-only change. Supported read-only quota at `2026-10-25T03:44:04Z` reported 39 percent five-hour and 60 percent weekly remaining; no model turn.
